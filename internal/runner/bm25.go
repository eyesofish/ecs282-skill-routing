package runner

import (
	"bufio"
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

//go:embed bm25_bridge.py
var bm25Bridge string

// QueryAudit records B's tokenizer and ranking measurements and C's round trip.
type QueryAudit struct {
	Window             *WindowAudit `json:"window,omitempty"`
	EffectiveQuery     string       `json:"effective_query"`
	QueryTokensBefore  int          `json:"query_tokens_before"`
	QueryTokensAfter   int          `json:"query_tokens_after"`
	Truncated          bool         `json:"truncated"`
	PoolSize           int          `json:"pool_size"`
	RetrievalLatencyMS float64      `json:"retrieval_latency_ms"`
	CallerLatencyMS    float64      `json:"caller_latency_ms"`
}

// BM25 owns a single sequential Python session, including its loaded index.
// Close it after Run returns, including after a canceled run.
type BM25 struct {
	cmd      *exec.Cmd
	input    io.WriteCloser
	output   *bufio.Reader
	timeout  time.Duration
	sequence uint64
	poolSize int
	audit    *QueryAudit
	closed   bool
}

func (*BM25) Name() string    { return "bm25" }
func (*BM25) Simulated() bool { return false }

func (b *BM25) LastQueryAudit() *QueryAudit { return b.audit }

// NewBM25 waits for the worker to finish indexing. The startup handshake and
// each later request have separate timeouts; the run context owns the process.
func NewBM25(ctx context.Context, pythonExe, retrievalRepo, candidates, modelDir string, timeout time.Duration, stderr io.Writer) (*BM25, error) {
	cmd := exec.CommandContext(ctx, pythonExe, "-u", "-X", "utf8", "-c", bm25Bridge,
		"--retrieval-repo", retrievalRepo, "--candidates", candidates, "--model-dir", modelDir)
	ExcludeDeepSeekKey(cmd)
	cmd.Stderr = stderr
	return startBM25(ctx, cmd, timeout)
}

// ExcludeDeepSeekKey keeps credentials in the Go process that calls the provider.
func ExcludeDeepSeekKey(cmd *exec.Cmd) {
	cmd.Env = slices.DeleteFunc(cmd.Environ(), func(entry string) bool {
		name, _, _ := strings.Cut(entry, "=")
		return strings.EqualFold(name, "DEEPSEEK_API_KEY")
	})
}

func startBM25(ctx context.Context, cmd *exec.Cmd, timeout time.Duration) (*BM25, error) {
	if timeout <= 0 {
		return nil, errors.New("BM25 timeout must be positive")
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	// Bound waits on inherited pipes if a descendant outlives the worker.
	cmd.WaitDelay = min(timeout, 5*time.Second)
	input, err := cmd.StdinPipe()
	if err != nil {
		return nil, err
	}
	output, err := cmd.StdoutPipe()
	if err != nil {
		input.Close()
		return nil, err
	}
	if err := cmd.Start(); err != nil {
		input.Close()
		output.Close()
		return nil, fmt.Errorf("start BM25 worker: %w", err)
	}
	b := &BM25{cmd: cmd, input: input, output: bufio.NewReader(output), timeout: timeout}
	var ready struct {
		Status string `json:"status"`
	}
	if err := b.exchange(ctx, nil, &ready); err != nil {
		return nil, fmt.Errorf("initialize BM25 worker: %w", err)
	}
	if ready.Status != "ready" {
		b.abort()
		return nil, fmt.Errorf("initialize BM25 worker: expected ready, received %q", ready.Status)
	}
	return b, nil
}

type bm25Request struct {
	ID       string     `json:"request_id"`
	Query    string     `json:"query"`
	Method   string     `json:"method"`
	TopK     int        `json:"top_k"`
	Strategy string     `json:"strategy,omitempty"`
	History  *[]Message `json:"history,omitempty"`
}

type bm25Response struct {
	Window    *WindowAudit `json:"window"`
	ID        string       `json:"request_id"`
	Status    string       `json:"status"`
	IDs       []string     `json:"ranked_skill_ids"`
	Error     *Failure     `json:"error"`
	Effective *string      `json:"effective_query"`
	Before    int          `json:"query_tokens_before"`
	After     int          `json:"query_tokens_after"`
	Truncated *bool        `json:"truncated"`
	Pool      int          `json:"pool_size"`
	Latency   *float64     `json:"retrieval_latency_ms"`
}

func (b *BM25) Retrieve(ctx context.Context, query string, topK int) ([]string, error) {
	return b.retrieve(ctx, bm25Request{Query: query, TopK: topK})
}

func (b *BM25) RetrieveWindow(ctx context.Context, query string, history []Message, topK int) ([]string, error) {
	if history == nil {
		history = []Message{}
	}
	return b.retrieve(ctx, bm25Request{Query: query, TopK: topK, Strategy: "fixed_window", History: &history})
}

func (b *BM25) retrieve(ctx context.Context, req bm25Request) ([]string, error) {
	b.audit = nil
	b.sequence++
	req.ID = strconv.FormatUint(b.sequence, 10)
	req.Method = "bm25"
	var response bm25Response
	started := time.Now()
	if err := b.exchange(ctx, &req, &response); err != nil {
		return nil, fmt.Errorf("BM25 request %s: %w", req.ID, err)
	}
	if err := response.validate(req, b.poolSize); err != nil {
		b.abort()
		return nil, fmt.Errorf("invalid BM25 response to %s: %w", req.ID, err)
	}
	if response.Error != nil {
		return nil, response.Error
	}
	b.poolSize = response.Pool
	b.audit = &QueryAudit{
		EffectiveQuery: *response.Effective, QueryTokensBefore: response.Before, QueryTokensAfter: response.After,
		Truncated: *response.Truncated, PoolSize: response.Pool, RetrievalLatencyMS: *response.Latency,
		CallerLatencyMS: time.Since(started).Seconds() * 1000, Window: response.Window,
	}
	return response.IDs, nil
}

func (r bm25Response) validate(req bm25Request, knownPoolSize int) error {
	if r.ID != req.ID {
		return fmt.Errorf("request_id %q does not match %q", r.ID, req.ID)
	}
	if r.Status == "error" {
		if r.Error == nil || strings.TrimSpace(r.Error.Code) == "" || strings.TrimSpace(r.Error.Message) == "" || len(r.IDs) > 0 {
			return errors.New("invalid error response")
		}
		return nil
	}
	if r.Status != "ok" || r.Error != nil {
		return fmt.Errorf("unexpected status or error on successful response: %q", r.Status)
	}
	if err := validateRanking(r.IDs, req.TopK); err != nil {
		return err
	}
	if r.Pool <= 0 || len(r.IDs) != min(r.Pool, req.TopK) {
		return errors.New("ranking length disagrees with top_k and pool_size")
	}
	if knownPoolSize != 0 && r.Pool != knownPoolSize {
		return fmt.Errorf("pool_size changed from %d to %d within one run", knownPoolSize, r.Pool)
	}
	if r.Effective == nil || r.Truncated == nil || r.Latency == nil || *r.Latency < 0 ||
		r.Before <= 0 || r.After != min(r.Before, 256) || *r.Truncated != (r.After < r.Before) {
		return errors.New("missing or inconsistent query audit")
	}
	if req.Strategy == "fixed_window" {
		return r.Window.validate(req, r.Before)
	}
	if r.Window != nil {
		return errors.New("unexpected fixed_window audit for ordinary query")
	}
	return nil
}

// Bound both writes and reads. Once an exchange fails, subsequent queries
// cannot safely share this stream: a late reply could belong to the old query.
func (b *BM25) exchange(ctx context.Context, request *bm25Request, reply any) error {
	if b.closed {
		return errors.New("BM25 worker is closed")
	}
	ctx, cancel := context.WithTimeout(ctx, b.timeout)
	defer cancel()
	result := make(chan error, 1)
	go func() {
		if request != nil {
			if err := json.NewEncoder(b.input).Encode(request); err != nil {
				result <- err
				return
			}
		}
		line, err := b.output.ReadBytes('\n')
		if err == nil {
			if !utf8.Valid(line) {
				err = errors.New("worker response is not UTF-8")
			} else {
				err = json.Unmarshal(line, reply)
			}
		}
		result <- err
	}()
	select {
	case err := <-result:
		if ctx.Err() != nil {
			err = ctx.Err()
		}
		if err != nil {
			b.abort()
		}
		return err
	case <-ctx.Done():
		b.abort()
		<-result
		return ctx.Err()
	}
}

func (b *BM25) abort() {
	b.closed = true
	b.cmd.Process.Kill()
	b.input.Close()
	b.cmd.Wait()
}

// Close sends EOF and waits for a clean worker exit. An unresponsive worker is
// killed and reaped before the caller publishes a completion summary.
func (b *BM25) Close() error {
	if b.closed {
		return nil
	}
	b.closed = true
	b.input.Close()
	waited := make(chan error, 1)
	go func() { waited <- b.cmd.Wait() }()
	t := time.NewTimer(b.timeout)
	defer t.Stop()
	select {
	case err := <-waited:
		return err
	case <-t.C:
		b.cmd.Process.Kill()
		<-waited
		return errors.New("timed out closing BM25 worker")
	}
}

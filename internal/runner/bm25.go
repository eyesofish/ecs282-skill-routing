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

// PythonRetriever owns a single sequential B session, including its loaded index.
// Close it after Run returns, including after a canceled run.
type PythonRetriever struct {
	method   string
	cmd      *exec.Cmd
	input    io.WriteCloser
	output   *bufio.Reader
	timeout  time.Duration
	sequence uint64
	poolSize int
	audit    *QueryAudit
	closed   bool
	closeErr error
}

type BM25 = PythonRetriever

func (b *PythonRetriever) Name() string  { return b.method }
func (*PythonRetriever) Simulated() bool { return false }

// DenseCache identifies the B cache and the runtime that created its vectors.
type DenseCache struct {
	Dir            string `json:"cache_dir"`
	ManifestSHA256 string `json:"cache_manifest_sha256"`
	Device         string `json:"device"`
	Threads        int    `json:"num_threads"`
	BatchSize      int    `json:"batch_size"`
}

func (b *PythonRetriever) LastQueryAudit() *QueryAudit { return b.audit }

// NewBM25 waits for the worker to finish indexing. The startup handshake and
// each later request have separate timeouts; the run context owns the process.
func NewBM25(ctx context.Context, pythonExe, retrievalRepo, candidates, modelDir string, timeout time.Duration, stderr io.Writer) (*BM25, error) {
	return NewPythonRetriever(ctx, "bm25", pythonExe, retrievalRepo, candidates, modelDir, nil, timeout, stderr)
}

func NewPythonRetriever(ctx context.Context, method, pythonExe, retrievalRepo, candidates, modelDir string, cache *DenseCache, timeout time.Duration, stderr io.Writer) (*PythonRetriever, error) {
	args := []string{"-u", "-X", "utf8", "-c", bm25Bridge,
		"--retrieval-repo", retrievalRepo, "--candidates", candidates, "--model-dir", modelDir}
	switch method {
	case "bm25":
		if cache != nil {
			return nil, errors.New("BM25 does not use a vector cache")
		}
	case "e5", "rrf":
		if cache == nil || cache.Dir == "" || cache.Threads <= 0 || cache.BatchSize <= 0 || cache.Device == "" {
			return nil, errors.New("E5 and RRF require a complete dense cache configuration")
		}
		args = append(args, "--cache-dir", cache.Dir, "--device", cache.Device, "--batch-size", strconv.Itoa(cache.BatchSize), "--num-threads", strconv.Itoa(cache.Threads))
	default:
		return nil, fmt.Errorf("unsupported retrieval method %q", method)
	}
	cmd := exec.CommandContext(ctx, pythonExe, args...)
	ExcludeDeepSeekKey(cmd)
	cmd.Stderr = stderr
	return startPythonRetriever(ctx, method, cmd, timeout)
}

// ExcludeDeepSeekKey keeps credentials in the Go process that calls the provider.
func ExcludeDeepSeekKey(cmd *exec.Cmd) {
	cmd.Env = slices.DeleteFunc(cmd.Environ(), func(entry string) bool {
		name, _, _ := strings.Cut(entry, "=")
		return strings.EqualFold(name, "DEEPSEEK_API_KEY")
	})
}

func startBM25(ctx context.Context, cmd *exec.Cmd, timeout time.Duration) (*BM25, error) {
	return startPythonRetriever(ctx, "bm25", cmd, timeout)
}

func startPythonRetriever(ctx context.Context, method string, cmd *exec.Cmd, timeout time.Duration) (*PythonRetriever, error) {
	if timeout <= 0 {
		return nil, errors.New("retrieval timeout must be positive")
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
		return nil, fmt.Errorf("start %s worker: %w", method, err)
	}
	b := &PythonRetriever{method: method, cmd: cmd, input: input, output: bufio.NewReader(output), timeout: timeout}
	var ready struct {
		Status string `json:"status"`
	}
	if err := b.exchange(ctx, nil, &ready); err != nil {
		return nil, fmt.Errorf("initialize %s worker: %w", method, err)
	}
	if ready.Status != "ready" {
		return nil, b.abort(fmt.Errorf("initialize %s worker: expected ready, received %q", method, ready.Status))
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

func (b *PythonRetriever) Retrieve(ctx context.Context, query string, topK int) ([]string, error) {
	return b.retrieve(ctx, bm25Request{Query: query, TopK: topK})
}

func (b *PythonRetriever) RetrieveWindow(ctx context.Context, query string, history []Message, topK int) ([]string, error) {
	if history == nil {
		history = []Message{}
	}
	return b.retrieve(ctx, bm25Request{Query: query, TopK: topK, Strategy: "fixed_window", History: &history})
}

func (b *PythonRetriever) retrieve(ctx context.Context, req bm25Request) ([]string, error) {
	b.audit = nil
	b.sequence++
	req.ID = strconv.FormatUint(b.sequence, 10)
	req.Method = b.method
	var response bm25Response
	started := time.Now()
	if err := b.exchange(ctx, &req, &response); err != nil {
		return nil, fmt.Errorf("%s request %s: %w", b.method, req.ID, err)
	}
	if err := response.validate(req, b.poolSize); err != nil {
		return nil, b.abort(fmt.Errorf("invalid %s response to %s: %w", b.method, req.ID, err))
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
	// B's RRF pool is the union of up to 100 positive BM25 matches and
	// min(100, pool) E5 candidates. It can be smaller than a large top_k.
	lower, upper := min(r.Pool, req.TopK), min(r.Pool, req.TopK)
	if req.Method == "rrf" {
		lower, upper = min(lower, 100), min(upper, 200)
	}
	if r.Pool <= 0 || len(r.IDs) < lower || len(r.IDs) > upper {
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
func (b *PythonRetriever) exchange(ctx context.Context, request *bm25Request, reply any) error {
	if b.closed {
		return errors.Join(errSessionClosed, b.closeErr)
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
			return b.abort(err)
		}
		return nil
	case <-ctx.Done():
		err := b.abort(ctx.Err())
		<-result
		return err
	}
}

func (b *PythonRetriever) abort(cause error) error {
	b.closed = true
	b.cmd.Process.Kill()
	b.input.Close()
	b.closeErr = errors.Join(cause, b.cmd.Wait())
	return fmt.Errorf("%w: %w", errSessionClosed, b.closeErr)
}

// Close reports the session's terminal error, including a prior failed exchange.
// For a live worker it sends EOF, then kills and reaps it if shutdown times out.
func (b *PythonRetriever) Close() error {
	if b.closed {
		return b.closeErr
	}
	b.closed = true
	b.input.Close()
	waited := make(chan error, 1)
	go func() { waited <- b.cmd.Wait() }()
	t := time.NewTimer(b.timeout)
	defer t.Stop()
	select {
	case b.closeErr = <-waited:
	case <-t.C:
		b.cmd.Process.Kill()
		b.closeErr = errors.Join(errors.New("timed out closing retrieval worker"), <-waited)
	}
	return b.closeErr
}

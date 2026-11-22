package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"runtime/debug"
	"strings"
	"time"

	"github.com/eyesofish/ecs282-skill-routing/internal/runner"
)

type runConfig struct {
	SchemaVersion  int            `json:"schema_version"`
	RunID          string         `json:"run_id"`
	Strategy       string         `json:"strategy"`
	Method         string         `json:"method"`
	Simulated      bool           `json:"simulated"`
	MockVersion    string         `json:"mock_version,omitempty"`
	TopK           int            `json:"top_k"`
	MockFailOnCall *int           `json:"mock_fail_on_call,omitempty"`
	BM25           *bm25Config    `json:"bm25,omitempty"`
	Rewrite        *rewriteConfig `json:"rewrite,omitempty"`
	InputFile      string         `json:"input_file"`
	InputSHA256    string         `json:"input_sha256"`
	GoVersion      string         `json:"go_version"`
	CodeRevision   string         `json:"code_revision"`
	CodeDirty      *bool          `json:"code_dirty"`
	StartedAt      time.Time      `json:"started_at"`
	FinishedAt     time.Time      `json:"finished_at"`
	Status         string         `json:"status"`
	Total          int            `json:"total"`
	Succeeded      int            `json:"succeeded"`
	Failed         int            `json:"failed"`
}

type bm25Config struct {
	bm25Identity
	Python           string `json:"python"`
	RetrievalRepo    string `json:"retrieval_repo"`
	Candidates       string `json:"candidates"`
	ModelDir         string `json:"model_dir"`
	RetrievalTimeout string `json:"retrieval_timeout"`
}

type rewriteConfig struct {
	Provider       string  `json:"provider"`
	RequestedModel string  `json:"requested_model"`
	PromptVersion  string  `json:"prompt_version"`
	Thinking       string  `json:"thinking"`
	Temperature    float64 `json:"temperature"`
	MaxTokens      int     `json:"max_tokens"`
	Timeout        string  `json:"timeout"`
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
	code := runCLI(ctx, os.Args[1:], os.Stdout, os.Stderr)
	cancel()
	os.Exit(code)
}

func runCLI(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	return runCLIWithOutput(ctx, args, stdout, stderr, diskOutputOps())
}

func runCLIWithOutput(ctx context.Context, args []string, stdout, stderr io.Writer, outputFiles outputOps) int {
	return runCLIWithRetriever(ctx, args, stdout, stderr, outputFiles, func(failOnCall int) runner.Retriever {
		return &runner.MockRetriever{FailOnCall: failOnCall}
	})
}

// The mock factory lets regression tests verify that rejected inputs never reach retrieval.
func runCLIWithRetriever(ctx context.Context, args []string, stdout, stderr io.Writer, outputFiles outputOps, newMock func(int) runner.Retriever) int {
	flags := flag.NewFlagSet("runner", flag.ContinueOnError)
	flags.SetOutput(stderr)
	input := flags.String("input", "", "input cases JSONL file")
	output := flags.String("output-dir", "", "new output directory (must not already exist)")
	runID := flags.String("run-id", "", "identifier for this experiment run")
	backend := flags.String("retriever", "", "explicitly select mock or bm25")
	strategy := flags.String("strategy", "query_only", "query_only, fixed_window (256 E5 tokens), or query_rewriting (DeepSeek + BM25)")
	rewriteModel := flags.String("rewrite-model", runner.DefaultRewriteModel, "DeepSeek model for query_rewriting")
	rewriteTimeout := flags.Duration("rewrite-timeout", time.Minute, "per-case DeepSeek request timeout")
	topK := flags.Int("top-k", 20, "maximum number of ranked IDs")
	failOnCall := flags.Int("mock-fail-on-call", 0, "inject a failure on this 1-based call; 0 disables")
	var bm25 bm25Config
	flags.StringVar(&bm25.Python, "python", "", "B's Python interpreter for BM25")
	flags.StringVar(&bm25.RetrievalRepo, "retrieval-repo", "", "B checkout containing skill_retrieval")
	flags.StringVar(&bm25.Candidates, "candidates", "", "BM25 candidate JSONL file")
	flags.StringVar(&bm25.ModelDir, "model-dir", "", "local E5 tokenizer directory for BM25")
	const defaultTimeout = 2 * time.Minute
	timeout := flags.Duration("retrieval-timeout", defaultTimeout, "BM25 worker startup and per-request timeout")
	if err := flags.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if flags.NArg() != 0 || strings.TrimSpace(*input) == "" || strings.TrimSpace(*output) == "" || strings.TrimSpace(*runID) == "" {
		fmt.Fprintln(stderr, "Provide --input, --output-dir, --run-id and --retriever. Positional arguments are not supported.")
		return 2
	}
	if (*backend != "mock" && *backend != "bm25") || *topK <= 0 || *failOnCall < 0 {
		fmt.Fprintln(stderr, "Select --retriever mock or bm25, positive --top-k and nonnegative --mock-fail-on-call.")
		return 2
	}
	if *backend == "bm25" {
		if strings.TrimSpace(bm25.Python) == "" || strings.TrimSpace(bm25.RetrievalRepo) == "" ||
			strings.TrimSpace(bm25.Candidates) == "" || strings.TrimSpace(bm25.ModelDir) == "" || *timeout <= 0 || *failOnCall != 0 {
			fmt.Fprintln(stderr, "BM25 requires --python, --retrieval-repo, --candidates, --model-dir and a positive --retrieval-timeout. Failure injection is mock-only.")
			return 2
		}
	} else if bm25.Python != "" || bm25.RetrievalRepo != "" || bm25.Candidates != "" || bm25.ModelDir != "" || *timeout != defaultTimeout {
		fmt.Fprintln(stderr, "Python, candidate, model and retrieval-timeout options require --retriever bm25.")
		return 2
	}
	var rewriter runner.Rewriter
	var rewriteSettings *rewriteConfig
	switch *strategy {
	case "query_only", "fixed_window":
		if *strategy == "fixed_window" && *backend != "bm25" {
			fmt.Fprintln(stderr, "Fixed window requires --retriever bm25.")
			return 2
		}
		var rewriteOption string
		flags.Visit(func(f *flag.Flag) {
			if f.Name == "rewrite-model" || f.Name == "rewrite-timeout" {
				rewriteOption = f.Name
			}
		})
		if rewriteOption != "" {
			fmt.Fprintf(stderr, "--%s requires --strategy query_rewriting.\n", rewriteOption)
			return 2
		}
	case "query_rewriting":
		if *backend != "bm25" {
			fmt.Fprintln(stderr, "Query rewriting requires --retriever bm25.")
			return 2
		}
		client, err := runner.NewDeepSeek(os.Getenv("DEEPSEEK_API_KEY"), *rewriteModel, *rewriteTimeout)
		if err != nil {
			fmt.Fprintln(stderr, err)
			return 2
		}
		rewriter = client
		rewriteSettings = &rewriteConfig{
			Provider: runner.DeepSeekProvider, RequestedModel: strings.TrimSpace(*rewriteModel),
			PromptVersion: runner.RewritePromptVersion, Thinking: runner.RewriteThinking,
			Temperature: runner.RewriteTemperature, MaxTokens: runner.RewriteMaxTokens, Timeout: rewriteTimeout.String(),
		}
	default:
		fmt.Fprintln(stderr, "--strategy must be query_only, fixed_window, or query_rewriting.")
		return 2
	}
	data, err := readInput(*input)
	if err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	cases, err := runner.LoadCases(bytes.NewReader(data))
	if err != nil {
		fmt.Fprintln(stderr, "Invalid input:", err)
		return 1
	}
	if *failOnCall > len(cases) {
		fmt.Fprintln(stderr, "--mock-fail-on-call exceeds the number of cases")
		return 2
	}
	if err := ctx.Err(); err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	outputPath := filepath.Clean(*output)
	if err := os.MkdirAll(filepath.Dir(outputPath), 0755); err != nil {
		fmt.Fprintln(stderr, err)
		return 1
	}
	// Mkdir, rather than a prior existence check, reserves the run directory.
	if err := os.Mkdir(outputPath, 0755); err != nil {
		fmt.Fprintln(stderr, "Cannot create a NEW output directory; choose another path:", err)
		return 1
	}
	started := time.Now().UTC()
	var retriever runner.Retriever
	var worker *runner.BM25
	if *backend == "bm25" {
		bm25.RetrievalTimeout = timeout.String()
		bm25.bm25Identity, err = identifyBM25(ctx, bm25.RetrievalRepo, bm25.Candidates, bm25.ModelDir)
		if err == nil {
			worker, err = runner.NewBM25(ctx, bm25.Python, bm25.RetrievalRepo, bm25.Candidates, bm25.ModelDir, *timeout, stderr)
		}
		if err != nil {
			fmt.Fprintln(stderr, "BM25 initialization failed:", err)
			return 1
		}
		retriever = worker
	} else {
		fmt.Fprintln(stderr, "SIMULATED RUN: fixed demo IDs; no real retrieval or evaluation.")
		retriever = newMock(*failOnCall)
	}
	predictions, err := runner.RunWithStrategy(ctx, cases, runner.Config{RunID: *runID, TopK: *topK}, retriever, *strategy, rewriter)
	if worker != nil {
		if closeErr := worker.Close(); closeErr != nil {
			err = errors.Join(err, fmt.Errorf("BM25 worker shutdown: %w", closeErr))
		}
	}
	if err != nil {
		fmt.Fprintln(stderr, "Run aborted:", err)
		return 1
	}
	if err := outputFiles.writeRows(ctx, filepath.Join(outputPath, "predictions.jsonl"), predictions, predictionRow); err != nil {
		fmt.Fprintln(stderr, "Run incomplete: cannot save predictions:", err)
		return 1
	}
	if worker != nil {
		if err := outputFiles.writeRows(ctx, filepath.Join(outputPath, "query-audit.jsonl"), predictions, auditRow); err != nil {
			fmt.Fprintln(stderr, "Run incomplete: cannot save query audit:", err)
			return 1
		}
	}
	digest := sha256.Sum256(data)
	revision, dirty := buildVersion()
	config := runConfig{
		SchemaVersion: 1, RunID: *runID, Strategy: *strategy, Method: retriever.Name(),
		Simulated: retriever.Simulated(), TopK: *topK, Rewrite: rewriteSettings,
		InputFile: *input, InputSHA256: hex.EncodeToString(digest[:]),
		GoVersion: runtime.Version(), CodeRevision: revision, CodeDirty: dirty,
		StartedAt: started, FinishedAt: time.Now().UTC(), Status: "completed", Total: len(predictions),
	}
	if worker != nil {
		config.BM25 = &bm25
	} else {
		config.MockVersion = runner.MockVersion
		config.MockFailOnCall = failOnCall
	}
	for _, p := range predictions {
		if p.Status == "ok" {
			config.Succeeded++
		} else {
			config.Failed++
		}
	}
	if config.Failed != 0 {
		config.Status = "completed_with_errors"
	}
	if err := outputFiles.writeSummary(ctx, filepath.Join(outputPath, "run_config.json"), config); err != nil {
		fmt.Fprintln(stderr, "Run incomplete: cannot save completion summary:", err)
		return 1
	}
	fmt.Fprintf(stdout, "Processed %d cases: %d succeeded, %d failed.\nResults: %s\n", config.Total, config.Succeeded, config.Failed, outputPath)
	if config.Failed > 0 {
		return 1
	}
	return 0
}

func readInput(path string) ([]byte, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	const maxBytes = 32 * 1024 * 1024
	data, readErr := io.ReadAll(io.LimitReader(file, maxBytes+1))
	closeErr := file.Close()
	if readErr != nil {
		return nil, readErr
	}
	if closeErr != nil {
		return nil, closeErr
	}
	if len(data) > maxBytes {
		return nil, errors.New("input exceeds 32 MiB")
	}
	return data, nil
}

func buildVersion() (string, *bool) {
	revision := "unknown"
	var dirty *bool
	if info, ok := debug.ReadBuildInfo(); ok {
		for _, setting := range info.Settings {
			switch setting.Key {
			case "vcs.revision":
				revision = setting.Value
			case "vcs.modified":
				value := setting.Value == "true"
				dirty = &value
			}
		}
	}
	return revision, dirty
}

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
	SchemaVersion  int              `json:"schema_version"`
	RunID          string           `json:"run_id"`
	Strategy       string           `json:"strategy"`
	Method         string           `json:"method"`
	Simulated      bool             `json:"simulated"`
	MockVersion    string           `json:"mock_version,omitempty"`
	TopK           int              `json:"top_k"`
	MockFailOnCall *int             `json:"mock_fail_on_call,omitempty"`
	BM25           *retrievalConfig `json:"bm25,omitempty"`
	Retrieval      *retrievalConfig `json:"retrieval,omitempty"`
	Rewrite        *rewriteConfig   `json:"rewrite,omitempty"`
	RewriteReplay  *rewriteReplay   `json:"rewrite_replay,omitempty"`
	InputFile      string           `json:"input_file"`
	InputSHA256    string           `json:"input_sha256"`
	GoVersion      string           `json:"go_version"`
	CodeRevision   string           `json:"code_revision"`
	CodeDirty      *bool            `json:"code_dirty"`
	StartedAt      time.Time        `json:"started_at"`
	FinishedAt     time.Time        `json:"finished_at"`
	Status         string           `json:"status"`
	Total          int              `json:"total"`
	Succeeded      int              `json:"succeeded"`
	Failed         int              `json:"failed"`
}

type retrievalConfig struct {
	retrievalIdentity
	*runner.DenseCache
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
	backend := flags.String("retriever", "", "select mock, bm25, e5 or rrf")
	strategy := flags.String("strategy", "query_only", "query_only, fixed_window (256 E5 tokens), or query_rewriting")
	rewriteRun := flags.String("rewrite-run", "", "replay a completed live rewrite run directory without calling DeepSeek")
	rewriteModel := flags.String("rewrite-model", runner.DefaultRewriteModel, "DeepSeek model for query_rewriting")
	rewriteTimeout := flags.Duration("rewrite-timeout", time.Minute, "per-case DeepSeek request timeout")
	topK := flags.Int("top-k", 20, "maximum number of ranked IDs")
	failOnCall := flags.Int("mock-fail-on-call", 0, "inject a failure on this 1-based call; 0 disables")
	var resources retrievalConfig
	flags.StringVar(&resources.Python, "python", "", "B's Python interpreter")
	flags.StringVar(&resources.RetrievalRepo, "retrieval-repo", "", "B checkout containing skill_retrieval")
	flags.StringVar(&resources.Candidates, "candidates", "", "candidate JSONL file")
	flags.StringVar(&resources.ModelDir, "model-dir", "", "local E5 model directory (tokenizer alone suffices for BM25)")
	cacheDir := flags.String("cache-dir", "", "existing full E5 vector cache directory, required for e5 and rrf")
	const defaultTimeout = 2 * time.Minute
	timeout := flags.Duration("retrieval-timeout", defaultTimeout, "Python worker startup and per-request timeout")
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
	dense := *backend == "e5" || *backend == "rrf"
	if (*backend != "mock" && *backend != "bm25" && !dense) || *topK <= 0 || *failOnCall < 0 {
		fmt.Fprintln(stderr, "Select --retriever mock, bm25, e5 or rrf, positive --top-k and nonnegative --mock-fail-on-call.")
		return 2
	}
	if dense != (strings.TrimSpace(*cacheDir) != "") {
		fmt.Fprintln(stderr, "--cache-dir is required for e5 and rrf and applies only to those methods.")
		return 2
	}
	if *backend != "mock" {
		if strings.TrimSpace(resources.Python) == "" || strings.TrimSpace(resources.RetrievalRepo) == "" ||
			strings.TrimSpace(resources.Candidates) == "" || strings.TrimSpace(resources.ModelDir) == "" || *timeout <= 0 || *failOnCall != 0 {
			fmt.Fprintln(stderr, "Real retrieval requires --python, --retrieval-repo, --candidates, --model-dir and a positive --retrieval-timeout. Failure injection is mock-only.")
			return 2
		}
	} else if resources.Python != "" || resources.RetrievalRepo != "" || resources.Candidates != "" || resources.ModelDir != "" || *timeout != defaultTimeout {
		fmt.Fprintln(stderr, "Python, candidate, model and retrieval-timeout options require --retriever bm25, e5 or rrf.")
		return 2
	}
	var rewriter runner.Rewriter
	var rewriteSettings *rewriteConfig
	given := map[string]bool{}
	flags.Visit(func(f *flag.Flag) { given[f.Name] = true })
	switch *strategy {
	case "query_only", "fixed_window":
		if *strategy == "fixed_window" && *backend == "mock" {
			fmt.Fprintln(stderr, "Fixed window requires --retriever bm25, e5 or rrf.")
			return 2
		}
		if given["rewrite-run"] || given["rewrite-model"] || given["rewrite-timeout"] {
			fmt.Fprintln(stderr, "Rewrite options require --strategy query_rewriting.")
			return 2
		}
	case "query_rewriting":
		if *backend == "mock" {
			fmt.Fprintln(stderr, "Query rewriting requires --retriever bm25, e5 or rrf.")
			return 2
		}
		if given["rewrite-run"] {
			if strings.TrimSpace(*rewriteRun) == "" || given["rewrite-timeout"] {
				fmt.Fprintln(stderr, "--rewrite-run needs a directory and cannot use a live API timeout.")
				return 2
			}
			break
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
	digest := sha256.Sum256(data)
	inputSHA := hex.EncodeToString(digest[:])
	var replay *rewriteReplay
	var saved map[string]*runner.RewriteAudit
	if given["rewrite-run"] {
		saved, replay, rewriteSettings, err = readSavedRun(*rewriteRun, inputSHA, *rewriteModel, cases)
		if err != nil {
			fmt.Fprintln(stderr, "Invalid rewrite run:", err)
			return 1
		}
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
	var worker *runner.PythonRetriever
	if *backend != "mock" {
		resources.RetrievalTimeout = timeout.String()
		resources.retrievalIdentity, err = identifyRetrieval(ctx, resources.RetrievalRepo, resources.Candidates, resources.ModelDir)
		if err == nil && dense {
			resources.DenseCache, err = readDenseCache(*cacheDir)
		}
		if err == nil {
			worker, err = runner.NewPythonRetriever(ctx, *backend, resources.Python, resources.RetrievalRepo, resources.Candidates, resources.ModelDir, resources.DenseCache, *timeout, stderr)
		}
		if err != nil {
			fmt.Fprintf(stderr, "%s initialization failed: %v\n", *backend, err)
			return 1
		}
		retriever = worker
	} else {
		fmt.Fprintln(stderr, "SIMULATED RUN: fixed demo IDs; no real retrieval or evaluation.")
		retriever = newMock(*failOnCall)
	}
	cfg := runner.Config{RunID: *runID, TopK: *topK}
	var predictions []runner.Prediction
	if replay != nil {
		predictions, err = runner.RunWithSavedRewrites(ctx, cases, cfg, retriever, saved)
	} else {
		predictions, err = runner.RunWithStrategy(ctx, cases, cfg, retriever, *strategy, rewriter)
	}
	if worker != nil {
		if closeErr := worker.Close(); closeErr != nil && !errors.Is(err, closeErr) {
			err = errors.Join(err, fmt.Errorf("%s worker shutdown: %w", *backend, closeErr))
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
	revision, dirty := buildVersion()
	config := runConfig{
		SchemaVersion: 1, RunID: *runID, Strategy: *strategy, Method: retriever.Name(),
		Simulated: retriever.Simulated(), TopK: *topK, Rewrite: rewriteSettings, RewriteReplay: replay,
		InputFile: *input, InputSHA256: inputSHA,
		GoVersion: runtime.Version(), CodeRevision: revision, CodeDirty: dirty,
		StartedAt: started, FinishedAt: time.Now().UTC(), Status: "completed", Total: len(predictions),
	}
	if dense {
		config.Retrieval = &resources
	} else if worker != nil {
		config.BM25 = &resources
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

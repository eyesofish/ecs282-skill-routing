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
	SchemaVersion  int       `json:"schema_version"`
	RunID          string    `json:"run_id"`
	Strategy       string    `json:"strategy"`
	Method         string    `json:"method"`
	Simulated      bool      `json:"simulated"`
	MockVersion    string    `json:"mock_version"`
	TopK           int       `json:"top_k"`
	MockFailOnCall int       `json:"mock_fail_on_call"`
	InputFile      string    `json:"input_file"`
	InputSHA256    string    `json:"input_sha256"`
	GoVersion      string    `json:"go_version"`
	CodeRevision   string    `json:"code_revision"`
	CodeDirty      *bool     `json:"code_dirty"`
	StartedAt      time.Time `json:"started_at"`
	FinishedAt     time.Time `json:"finished_at"`
	Status         string    `json:"status"`
	Total          int       `json:"total"`
	Succeeded      int       `json:"succeeded"`
	Failed         int       `json:"failed"`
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

// The package-local factory lets integration tests count calls across preflight.
// The public CLI still supports only the explicitly selected mock retriever.
func runCLIWithRetriever(ctx context.Context, args []string, stdout, stderr io.Writer, outputFiles outputOps, newRetriever func(int) runner.Retriever) int {
	flags := flag.NewFlagSet("runner", flag.ContinueOnError)
	flags.SetOutput(stderr)
	input := flags.String("input", "", "input cases JSONL file")
	output := flags.String("output-dir", "", "new output directory (must not already exist)")
	runID := flags.String("run-id", "", "identifier for this experiment run")
	backend := flags.String("retriever", "", "retriever; explicitly select mock for this version")
	strategy := flags.String("strategy", "query_only", "input strategy; only query_only is supported")
	topK := flags.Int("top-k", 20, "maximum number of ranked IDs")
	failOnCall := flags.Int("mock-fail-on-call", 0, "inject a failure on this 1-based call; 0 disables")
	if err := flags.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if flags.NArg() != 0 || strings.TrimSpace(*input) == "" || strings.TrimSpace(*output) == "" || strings.TrimSpace(*runID) == "" {
		fmt.Fprintln(stderr, "Provide --input, --output-dir, --run-id and --retriever mock; positional arguments are not supported.")
		return 2
	}
	if *backend != "mock" || *strategy != "query_only" || *topK <= 0 || *failOnCall < 0 {
		fmt.Fprintln(stderr, "This version requires --retriever mock, --strategy query_only, positive --top-k and nonnegative --mock-fail-on-call.")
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
	fmt.Fprintln(stderr, "SIMULATED RUN: fixed demo IDs; no real retrieval or evaluation.")
	started := time.Now().UTC()
	retriever := newRetriever(*failOnCall)
	predictions, err := runner.Run(ctx, cases, runner.Config{RunID: *runID, TopK: *topK}, retriever)
	if err != nil {
		fmt.Fprintln(stderr, "Run aborted:", err)
		return 1
	}
	if err := outputFiles.writePredictions(ctx, filepath.Join(outputPath, "predictions.jsonl"), predictions); err != nil {
		fmt.Fprintln(stderr, "Run incomplete: cannot save predictions:", err)
		return 1
	}
	digest := sha256.Sum256(data)
	revision, dirty := buildVersion()
	config := runConfig{
		SchemaVersion: 1, RunID: *runID, Strategy: *strategy, Method: retriever.Name(),
		Simulated: retriever.Simulated(), MockVersion: runner.MockVersion, TopK: *topK,
		MockFailOnCall: *failOnCall, InputFile: *input, InputSHA256: hex.EncodeToString(digest[:]),
		GoVersion: runtime.Version(), CodeRevision: revision, CodeDirty: dirty,
		StartedAt: started, FinishedAt: time.Now().UTC(), Status: "completed", Total: len(predictions),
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

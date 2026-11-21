package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/eyesofish/ecs282-skill-routing/internal/runner"
)

const fixture = `{"case_id":"1","task_id":"t1","split":"dev","condition_id":"none","current_request":"hello","history":[]}
{"case_id":"2","task_id":"t2","split":"dev","condition_id":"none","current_request":"world","history":[]}
{"case_id":"3","task_id":"t3","split":"dev","condition_id":"none","current_request":"third","history":[]}
`

func cliPaths(t *testing.T) (string, string) {
	t.Helper()
	dir := t.TempDir()
	input := filepath.Join(dir, "cases.jsonl")
	if err := os.WriteFile(input, []byte(fixture), 0600); err != nil {
		t.Fatal(err)
	}
	return input, filepath.Join(dir, "output")
}

func argsFor(input, output string) []string {
	return []string{"--input", input, "--output-dir", output, "--run-id", "test-run", "--retriever", "mock"}
}

func TestCLIWritesMockRunAndRefusesOverwrite(t *testing.T) {
	input, output := cliPaths(t)
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), argsFor(input, output), &out, &errs); code != 0 {
		t.Fatalf("code=%d: %s", code, errs.String())
	}
	data, err := os.ReadFile(filepath.Join(output, "predictions.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(strings.TrimSpace(string(data)), "\n")
	if len(lines) != 3 {
		t.Fatalf("got %d lines", len(lines))
	}
	for _, line := range lines {
		var p map[string]any
		if err := json.Unmarshal([]byte(line), &p); err != nil {
			t.Fatal(err)
		}
		if p["simulated"] != true || p["method"] != "mock" || p["status"] != "ok" || p["run_id"] != "test-run" {
			t.Fatal(p)
		}
	}
	configBytes, err := os.ReadFile(filepath.Join(output, "run_config.json"))
	if err != nil {
		t.Fatal(err)
	}
	var config map[string]any
	if err := json.Unmarshal(configBytes, &config); err != nil {
		t.Fatal(err)
	}
	if config["status"] != "completed" || config["total"] != float64(3) || config["succeeded"] != float64(3) || len(config["input_sha256"].(string)) != 64 {
		t.Fatal(config)
	}
	if code := runCLI(context.Background(), argsFor(input, output), &out, &errs); code == 0 {
		t.Fatal("overwrote existing run")
	}
	after, _ := os.ReadFile(filepath.Join(output, "predictions.jsonl"))
	if !bytes.Equal(after, data) {
		t.Fatal("existing result changed")
	}
}

func TestCLIFailurePreservesAllCases(t *testing.T) {
	input, output := cliPaths(t)
	var out, errs bytes.Buffer
	args := append(argsFor(input, output), "--mock-fail-on-call", "2")
	if code := runCLI(context.Background(), args, &out, &errs); code != 1 {
		t.Fatalf("got code %d: %s", code, errs.String())
	}
	data, err := os.ReadFile(filepath.Join(output, "predictions.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Count(string(data), `"status":"ok"`) != 2 || strings.Count(string(data), `"status":"error"`) != 1 {
		t.Fatal(string(data))
	}
	configBytes, err := os.ReadFile(filepath.Join(output, "run_config.json"))
	if err != nil {
		t.Fatal(err)
	}
	var config map[string]any
	if err := json.Unmarshal(configBytes, &config); err != nil {
		t.Fatal(err)
	}
	if config["status"] != "completed_with_errors" || config["failed"] != float64(1) {
		t.Fatal(config)
	}
}

func TestCLIRejectsBadInputBeforeCreatingOutput(t *testing.T) {
	input, output := cliPaths(t)
	// 完整合法案例只增加禁止字段，不能靠缺少必需字段碰巧拒绝。
	badInput := strings.Replace(fixture, `"history":[]`, `"history":[],"skill_names":["answer"]`, 1)
	if err := os.WriteFile(input, []byte(badInput), 0600); err != nil {
		t.Fatal(err)
	}
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), argsFor(input, output), &out, &errs); code == 0 {
		t.Fatal("accepted labels")
	}
	if _, err := os.Stat(output); !os.IsNotExist(err) {
		t.Fatal("output created for invalid input")
	}
}

func TestCLIAcceptsExtrasAndPreservesRunMetadata(t *testing.T) {
	input, output := cliPaths(t)
	data := []byte(strings.ReplaceAll(fixture, `"history":[]`, `"history":[],"source_note":{"sequence":9007199254740993}`))
	if err := os.WriteFile(input, data, 0600); err != nil {
		t.Fatal(err)
	}
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), append(argsFor(input, output), "--top-k", "2"), &out, &errs); code != 0 {
		t.Fatalf("code=%d: %s", code, errs.String())
	}
	predictionBytes, err := os.ReadFile(filepath.Join(output, "predictions.jsonl"))
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(strings.TrimSpace(string(predictionBytes)), "\n")
	if len(lines) != 3 {
		t.Fatalf("got %d predictions", len(lines))
	}
	for i, line := range lines {
		var p map[string]json.RawMessage
		if err := json.Unmarshal([]byte(line), &p); err != nil {
			t.Fatal(err)
		}
		for key, want := range map[string]string{"case_id": fmt.Sprint(i + 1), "task_id": fmt.Sprintf("t%d", i+1), "condition_id": "none", "strategy": "query_only", "method": "mock", "run_id": "test-run", "status": "ok"} {
			var got string
			if err := json.Unmarshal(p[key], &got); err != nil || got != want {
				t.Fatalf("%s: got %s want %s", key, p[key], want)
			}
		}
		if string(p["simulated"]) != "true" {
			t.Fatal("missing simulated marker")
		}
		var ids []string
		if err := json.Unmarshal(p["ranked_skill_ids"], &ids); err != nil || len(ids) != 2 || ids[0] != "demo/alpha" || ids[1] != "demo/beta" {
			t.Fatalf("unexpected ranking: %s", p["ranked_skill_ids"])
		}
		for _, key := range []string{"source_note", "history", "current_request"} {
			if _, exists := p[key]; exists {
				t.Fatalf("prediction leaked %s", key)
			}
		}
	}
	configBytes, err := os.ReadFile(filepath.Join(output, "run_config.json"))
	if err != nil {
		t.Fatal(err)
	}
	var config runConfig
	if err := json.Unmarshal(configBytes, &config); err != nil {
		t.Fatal(err)
	}
	if config.Status != "completed" || config.Total != 3 || config.Succeeded != 3 || config.Failed != 0 || config.TopK != 2 || config.InputFile != input || config.InputSHA256 != fmt.Sprintf("%x", sha256.Sum256(data)) {
		t.Fatalf("bad summary: %+v", config)
	}
	if config.CodeRevision == "" || config.GoVersion == "" || config.StartedAt.IsZero() || config.FinishedAt.Before(config.StartedAt) {
		t.Fatalf("missing provenance: %+v", config)
	}
	if config.StartedAt.Location() != time.UTC || config.FinishedAt.Location() != time.UTC {
		t.Fatal("timestamps must be UTC")
	}
	after, err := os.ReadFile(input)
	if err != nil || !bytes.Equal(data, after) {
		t.Fatal("input file changed")
	}
}

func TestCLIRequiresExplicitBackendAndValidFlags(t *testing.T) {
	input, output := cliPaths(t)
	for _, extra := range [][]string{{"--retriever", "bm25"}, {"--top-k", "0"}, {"--strategy", "query_rewriting"}, {"--mock-fail-on-call", "-1"}, {"--mock-fail-on-call", "4"}, {"extra"}} {
		var out, errs bytes.Buffer
		if code := runCLI(context.Background(), append(argsFor(input, output), extra...), &out, &errs); code == 0 {
			t.Fatalf("accepted %v", extra)
		}
		if _, err := os.Stat(output); !os.IsNotExist(err) {
			t.Fatalf("output created for %v", extra)
		}
	}
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), []string{"--input", input, "--output-dir", output, "--run-id", "x"}, &out, &errs); code == 0 {
		t.Fatal("missing retriever accepted")
	}
	if code := runCLI(context.Background(), []string{"--help"}, &out, &errs); code != 0 {
		t.Fatal("help failed")
	}
}

type countedRetriever struct {
	calls int
	fn    func(context.Context, int) ([]string, error)
}

func (r *countedRetriever) Name() string    { return "mock" }
func (r *countedRetriever) Simulated() bool { return true }
func (r *countedRetriever) Retrieve(ctx context.Context, _ string, _ int) ([]string, error) {
	r.calls++
	if r.fn != nil {
		return r.fn(ctx, r.calls)
	}
	return []string{"demo/alpha"}, nil
}

func readTestFile(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func writeTestFile(t *testing.T, path string, data []byte) {
	t.Helper()
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
}

// Snapshot every file and directory, so a failed preflight cannot quietly leave
// an empty output directory or alter an unrelated old result.
func snapshotTree(t *testing.T, root string) map[string]string {
	t.Helper()
	result := make(map[string]string)
	err := filepath.Walk(root, func(path string, info os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		if info.IsDir() {
			result[path] = "directory"
		} else {
			result[path] = fmt.Sprintf("%x", sha256.Sum256(readTestFile(t, path)))
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return result
}

func requirePreflightRejection(t *testing.T, ctx context.Context, input, output string, args []string, wantCode int) {
	t.Helper()
	root := filepath.Dir(input)
	before := snapshotTree(t, root)
	backend := &countedRetriever{}
	created := 0
	var out, errs bytes.Buffer
	code := runCLIWithRetriever(ctx, args, &out, &errs, diskOutputOps(), func(int) runner.Retriever { created++; return backend })
	if code != wantCode || created != 0 || backend.calls != 0 || out.Len() != 0 || errs.Len() == 0 {
		t.Fatalf("exit=%d want=%d created=%d calls=%d stdout=%s stderr=%s", code, wantCode, created, backend.calls, &out, &errs)
	}
	after := snapshotTree(t, root)
	if !reflect.DeepEqual(before, after) {
		t.Fatalf("preflight modified files: before=%v after=%v output=%s", before, after, output)
	}
}

func TestCLIRejectsWholeInputBeforeAnyRetrieval(t *testing.T) {
	lines := strings.Split(strings.TrimSpace(fixture), "\n")
	for name, bad := range map[string]string{
		"empty":                "\n",
		"malformed second row": lines[0] + "\n{",
		"missing request":      strings.Replace(fixture, `"current_request":"world",`, "", 1),
		"wrong type":           strings.Replace(fixture, `"current_request":"world"`, `"current_request":42`, 1),
		"blank request":        strings.Replace(fixture, `"world"`, `"\u3000"`, 1),
		"duplicate case":       fixture + lines[0],
		"cross split":          fixture + strings.ReplaceAll(strings.ReplaceAll(lines[0], `"case_id":"1"`, `"case_id":"4"`), `"dev"`, `"test"`),
		"duplicate key":        lines[0] + "\n" + strings.TrimSuffix(lines[1], "}") + `,"history":[]}`,
		"nested answer":        lines[0] + "\n" + strings.TrimSuffix(lines[1], "}") + `,"note":{"answer":"hidden"}}`,
		"oversized line":       lines[0] + "\n" + strings.Repeat(" ", 1024*1024+1),
		"invalid UTF8":         lines[0] + "\n" + strings.Replace(lines[1], "world", "bad\xff", 1),
	} {
		t.Run(name, func(t *testing.T) {
			input, output := cliPaths(t)
			writeTestFile(t, input, []byte(bad))
			requirePreflightRejection(t, context.Background(), input, output, argsFor(input, output), 1)
		})
	}
}

func TestCLIParameterExitCodesAndZeroCalls(t *testing.T) {
	for name, extra := range map[string][]string{
		"blank run ID":              {"--run-id", "\u3000\t"},
		"zero topK":                 {"--top-k", "0"},
		"negative topK":             {"--top-k", "-1"},
		"noninteger topK":           {"--top-k", "1.5"},
		"missing input value":       {"--input"},
		"blank input":               {"--input", " "},
		"blank output":              {"--output-dir", " "},
		"unknown retriever":         {"--retriever", "other"},
		"missing BM25 resources":    {"--retriever", "bm25"},
		"unknown strategy":          {"--strategy", "query_rewriting"},
		"negative failure call":     {"--mock-fail-on-call", "-1"},
		"failure call beyond cases": {"--mock-fail-on-call", "4"},
		"unknown flag":              {"--not-a-flag"},
		"positional":                {"unexpected"},
	} {
		t.Run(name, func(t *testing.T) {
			input, output := cliPaths(t)
			requirePreflightRejection(t, context.Background(), input, output, append(argsFor(input, output), extra...), 2)
		})
	}
	t.Run("missing backend", func(t *testing.T) {
		input, output := cliPaths(t)
		requirePreflightRejection(t, context.Background(), input, output, []string{"--input", input, "--output-dir", output, "--run-id", "r"}, 2)
	})
}

func TestCLIRejectsExistingOutputAndUnreadableInput(t *testing.T) {
	for _, kind := range []string{"directory", "file", "parent file", "missing input"} {
		t.Run(kind, func(t *testing.T) {
			input, output := cliPaths(t)
			switch kind {
			case "directory":
				if err := os.Mkdir(output, 0700); err != nil {
					t.Fatal(err)
				}
				writeTestFile(t, filepath.Join(output, "predictions.jsonl"), []byte("old predictions"))
				writeTestFile(t, filepath.Join(output, "run_config.json"), []byte("old summary"))
			case "file":
				writeTestFile(t, output, []byte("old file"))
			case "parent file":
				writeTestFile(t, output, []byte("not a directory"))
				output = filepath.Join(output, "child")
			case "missing input":
				input = filepath.Join(filepath.Dir(input), "missing.jsonl")
			}
			requirePreflightRejection(t, context.Background(), input, output, argsFor(input, output), 1)
		})
	}
}

func TestCLIFileSizeBoundary(t *testing.T) {
	const limit = 32 * 1024 * 1024
	for _, size := range []int{limit - 1, limit, limit + 1} {
		t.Run(fmt.Sprint(size), func(t *testing.T) {
			input, output := cliPaths(t)
			// Pad with permitted blank lines below the line limit; the only
			// changed condition is total file size, not JSON or line validity.
			data := make([]byte, size)
			copy(data, fixture)
			for i := len(fixture); i < len(data); i++ {
				data[i] = ' '
				if (i-len(fixture)+1)%(512*1024) == 0 {
					data[i] = '\n'
				}
			}
			writeTestFile(t, input, data)
			if size > limit {
				requirePreflightRejection(t, context.Background(), input, output, argsFor(input, output), 1)
				return
			}
			backend := &countedRetriever{}
			var out, errs bytes.Buffer
			code := runCLIWithRetriever(context.Background(), argsFor(input, output), &out, &errs, diskOutputOps(), func(int) runner.Retriever { return backend })
			if code != 0 || backend.calls != 3 {
				t.Fatalf("exit=%d calls=%d stderr=%s", code, backend.calls, &errs)
			}
			if !bytes.Equal(data, readTestFile(t, input)) {
				t.Fatal("input changed")
			}
		})
	}
}

func TestCLICancellationBeforeAndDuringRetrieval(t *testing.T) {
	t.Run("before run", func(t *testing.T) {
		input, output := cliPaths(t)
		ctx, cancel := context.WithCancel(context.Background())
		cancel()
		requirePreflightRejection(t, ctx, input, output, argsFor(input, output), 1)
	})
	t.Run("during second retrieval", func(t *testing.T) {
		input, output := cliPaths(t)
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		backend := &countedRetriever{fn: func(got context.Context, call int) ([]string, error) {
			if got != ctx {
				t.Fatal("retriever did not receive caller context")
			}
			if call == 2 {
				cancel()
			}
			return []string{"demo/alpha"}, nil
		}}
		var out, errs bytes.Buffer
		code := runCLIWithRetriever(ctx, argsFor(input, output), &out, &errs, diskOutputOps(), func(int) runner.Retriever { return backend })
		if code != 1 || backend.calls != 2 || out.Len() != 0 || !strings.Contains(errs.String(), "context canceled") {
			t.Fatalf("exit=%d calls=%d stdout=%s stderr=%s", code, backend.calls, &out, &errs)
		}
		requireNoCompletion(t, output)
		if string(readTestFile(t, input)) != fixture {
			t.Fatal("input changed")
		}
	})
}

func TestCLIInvalidRankingIsCountedAndProcessingContinues(t *testing.T) {
	input, output := cliPaths(t)
	backend := &countedRetriever{fn: func(_ context.Context, call int) ([]string, error) {
		if call == 2 {
			return []string{"duplicate", "duplicate"}, nil
		}
		return []string{"demo/alpha"}, nil
	}}
	var out, errs bytes.Buffer
	code := runCLIWithRetriever(context.Background(), argsFor(input, output), &out, &errs, diskOutputOps(), func(int) runner.Retriever { return backend })
	if code != 1 || backend.calls != 3 {
		t.Fatalf("exit=%d calls=%d stderr=%s", code, backend.calls, &errs)
	}
	var config runConfig
	if err := json.Unmarshal(readTestFile(t, filepath.Join(output, "run_config.json")), &config); err != nil {
		t.Fatal(err)
	}
	if config.Status != "completed_with_errors" || config.Total != 3 || config.Succeeded != 2 || config.Failed != 1 {
		t.Fatalf("bad summary: %+v", config)
	}
	lines := strings.Split(strings.TrimSpace(string(readTestFile(t, filepath.Join(output, "predictions.jsonl")))), "\n")
	if len(lines) != 3 {
		t.Fatalf("got %d records", len(lines))
	}
	for i, line := range lines {
		var p runner.Prediction
		if err := json.Unmarshal([]byte(line), &p); err != nil {
			t.Fatal(err)
		}
		if p.CaseID != fmt.Sprint(i+1) {
			t.Fatalf("order changed: %+v", p)
		}
		if i == 1 {
			if p.Status != "error" || p.Error == nil || p.Error.Code != "invalid_ranking" || p.Error.Message == "" || len(p.RankedSkillIDs) != 0 {
				t.Fatalf("bad failure: %+v", p)
			}
		} else if p.Status != "ok" {
			t.Fatalf("good case failed: %+v", p)
		}
	}
}

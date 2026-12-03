package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

// Only B's SkillSearch is a fixture. Run the actual CLI, bridge process and JSONL protocol.
func bm25FixtureArgs(t *testing.T) (input, output string, args []string) {
	t.Helper()
	python := os.Getenv("BM25_TEST_PYTHON")
	if python == "" {
		for _, name := range []string{"python3", "python"} {
			if path, err := exec.LookPath(name); err == nil && exec.Command(path, "-c", "import sys; sys.exit(sys.version_info.major != 3)").Run() == nil {
				python = path
				break
			}
		}
	}
	if python == "" {
		t.Skip("Python 3 is required for the real JSONL bridge regression; set BM25_TEST_PYTHON")
	}
	input, output = cliPaths(t)
	root := filepath.Dir(input)
	repo := filepath.Join(root, "B checkout")
	pkg := filepath.Join(repo, "skill_retrieval")
	model := filepath.Join(root, "tokenizer dir")
	for _, path := range []string{pkg, model} {
		if err := os.MkdirAll(path, 0700); err != nil {
			t.Fatal(err)
		}
	}
	candidates := filepath.Join(root, "skill candidates.jsonl")
	writeTestFile(t, candidates, []byte("{\"skill_id\":\"ordinary\"}\n"))
	writeTestFile(t, filepath.Join(pkg, "__init__.py"), nil)
	writeTestFile(t, filepath.Join(pkg, "api.py"), []byte(`
class SkillSearch:
    @classmethod
    def from_paths(cls, candidates, model_dir, **kwargs):
        from pathlib import Path
        assert Path(candidates).name == "skill candidates.jsonl"
        assert Path(model_dir).name == "tokenizer dir" and not kwargs.get("cache_dir")
        return cls()

    def __init__(self):
        self.calls = 0

    def request(self, row):
        self.calls += 1
        assert set(row) == {"request_id","query","method","top_k"}
        assert row["method"] == "bm25" and row["top_k"] == 1
        assert row["query"] == ["hello", "world", "third"][self.calls-1]
        if self.calls == 2:
            return dict(request_id=row["request_id"], status="error", error={"code":"invalid_request","message":"fixture failure"})
        return dict(request_id=row["request_id"], status="ok", ranked_skill_ids=["ordinary"],
                    effective_query=row["query"], query_tokens_before=6, query_tokens_after=6,
                    truncated=False, pool_size=1, retrieval_latency_ms=0.25)
`))
	args = []string{"--input", input, "--output-dir", output, "--run-id", "test-run", "--retriever", "bm25",
		"--python", python, "--retrieval-repo", repo, "--candidates", candidates, "--model-dir", model, "--top-k", "1"}
	return input, output, args
}

func TestBM25CLIWritesScoreableRowsAndAudit(t *testing.T) {
	input, output, args := bm25FixtureArgs(t)
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), args, &out, &errs); code != 1 || !strings.Contains(out.String(), "2 succeeded, 1 failed") {
		t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
	}
	decode := func(name string) []map[string]any {
		t.Helper()
		lines := bytes.Split(bytes.TrimSpace(readTestFile(t, filepath.Join(output, name))), []byte("\n"))
		rows := make([]map[string]any, len(lines))
		for i, line := range lines {
			if err := json.Unmarshal(line, &rows[i]); err != nil {
				t.Fatal(err)
			}
		}
		return rows
	}
	predictions, audit := decode("predictions.jsonl"), decode("query-audit.jsonl")
	if len(predictions) != 3 || len(audit) != 3 {
		t.Fatalf("predictions=%v audit=%v", predictions, audit)
	}
	for i, id := range []string{"1", "2", "3"} {
		want := map[string]any{"schema_version": "1.0", "run_id": "test-run", "case_id": id, "strategy": "query_only", "method": "bm25",
			"status": "success", "ranked_skill_ids": []any{"ordinary"}}
		if i == 1 {
			want["status"], want["error"], want["ranked_skill_ids"] = "error", "fixture failure", []any{}
			if !reflect.DeepEqual(audit[i]["error"], map[string]any{"code": "invalid_request", "message": "fixture failure"}) {
				t.Errorf("bad failure audit: %v", audit[i])
			}
		} else if audit[i]["effective_query"] != []string{"hello", "world", "third"}[i] ||
			audit[i]["query_tokens_after"] != float64(6) || audit[i]["retrieval_latency_ms"] != 0.25 {
			t.Errorf("bad success audit: %v", audit[i])
		}
		if !reflect.DeepEqual(predictions[i], want) || audit[i]["case_id"] != id || audit[i]["status"] != want["status"] {
			t.Errorf("case %s: prediction=%v want=%v audit=%v", id, predictions[i], want, audit[i])
		}
	}
	var summary map[string]any
	if err := json.Unmarshal(readTestFile(t, filepath.Join(output, "run_config.json")), &summary); err != nil {
		t.Fatal(err)
	}
	if summary["method"] != "bm25" || summary["simulated"] != false || summary["succeeded"] != float64(2) ||
		summary["failed"] != float64(1) || summary["status"] != "completed_with_errors" ||
		summary["mock_version"] != nil || summary["mock_fail_on_call"] != nil {
		t.Fatal(summary)
	}
	resources, ok := summary["bm25"].(map[string]any)
	root := filepath.Dir(input)
	if !ok || resources["retrieval_repo"] != filepath.Join(root, "B checkout") || resources["model_dir"] != filepath.Join(root, "tokenizer dir") ||
		resources["candidates"] != filepath.Join(root, "skill candidates.jsonl") {
		t.Fatal(summary)
	}
}

func TestBM25CLICompletionRequiresAudit(t *testing.T) {
	for _, failAudit := range []bool{false, true} {
		input, output, args := bm25FixtureArgs(t)
		first, _, _ := strings.Cut(fixture, "\n")
		writeTestFile(t, input, []byte(first+"\n"))
		ops := diskOutputOps()
		if failAudit {
			create := ops.create
			ops.create = func(path string) (io.WriteCloser, error) {
				if filepath.Base(path) == "query-audit.jsonl" {
					return nil, errors.New("audit write failed")
				}
				return create(path)
			}
		}
		var out, errs bytes.Buffer
		code := runCLIWithOutput(context.Background(), args, &out, &errs, ops)
		if failAudit {
			if code != 1 || out.Len() != 0 || !strings.Contains(errs.String(), "audit write failed") {
				t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
			}
			requireNoCompletion(t, output)
		} else {
			if code != 0 || !strings.Contains(out.String(), "1 succeeded, 0 failed") {
				t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
			}
			var summary runConfig
			if err := json.Unmarshal(readTestFile(t, filepath.Join(output, "run_config.json")), &summary); err != nil ||
				summary.Status != "completed" || summary.Failed != 0 || summary.Succeeded != 1 {
				t.Fatalf("bad summary: %+v, %v", summary, err)
			}
		}
	}
}

func TestBM25CLIStartupFailureHasNoCompletion(t *testing.T) {
	input, output := cliPaths(t)
	args := []string{"--input", input, "--output-dir", output, "--run-id", "r", "--retriever", "bm25",
		"--python", filepath.Join(t.TempDir(), "missing-python"), "--retrieval-repo", ".", "--candidates", input, "--model-dir", "."}
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), args, &out, &errs); code != 1 || out.Len() != 0 || errs.Len() == 0 {
		t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
	}
	requireNoCompletion(t, output)
}

func TestBM25CLIWorkerExitFailureDoesNotExposeScoreableRows(t *testing.T) {
	input, output, args := bm25FixtureArgs(t)
	first, _, _ := strings.Cut(fixture, "\n")
	writeTestFile(t, input, []byte(first+"\n"))
	api := filepath.Join(filepath.Dir(input), "B checkout", "skill_retrieval", "api.py")
	writeTestFile(t, api, append(readTestFile(t, api), []byte("\nimport atexit, os\natexit.register(os._exit, 17)\n")...))
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), args, &out, &errs); code != 1 || out.Len() != 0 || !strings.Contains(errs.String(), "17") {
		t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
	}
	for _, name := range []string{"predictions.jsonl", "query-audit.jsonl", "run_config.json"} {
		if _, err := os.Stat(filepath.Join(output, name)); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("worker exited abnormally but %s was published: %v", name, err)
		}
	}
}

func TestBM25CLISessionFailureAfterSuccessAbortsRun(t *testing.T) {
	for _, tc := range []struct{ name, fault string }{
		{"exit", "os._exit(42)"},
		{"timeout", "time.sleep(60)"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			input, output, args := bm25FixtureArgs(t)
			api := filepath.Join(filepath.Dir(input), "B checkout", "skill_retrieval", "api.py")
			inject := `
import os, sys, time

class SkillSearch(SkillSearch):
    def request(self, row):
        if row["request_id"] == "2":
            print("fault on request 2", file=sys.stderr, flush=True)
            ` + tc.fault + `
        return super().request(row)
`
			writeTestFile(t, api, append(readTestFile(t, api), []byte(inject)...))
			args = append(args, "--retrieval-timeout", "3s")
			var out, errs bytes.Buffer
			code := runCLI(context.Background(), args, &out, &errs)
			if code != 1 || out.Len() != 0 || !strings.Contains(errs.String(), "fault on request 2") ||
				!strings.Contains(errs.String(), `Run aborted: case "2"`) {
				t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
			}
			for _, name := range []string{"predictions.jsonl", "query-audit.jsonl", "run_config.json"} {
				if _, err := os.Stat(filepath.Join(output, name)); !errors.Is(err, os.ErrNotExist) {
					t.Errorf("broken worker session left %s available: %v", name, err)
				}
			}
		})
	}
}

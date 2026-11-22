package main

import (
	"bytes"
	"context"
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"
)

func TestFixedWindowCLIPreservesEmptyQueryAndAuditsHistory(t *testing.T) {
	input, output, args := bm25FixtureArgs(t)
	args = append(args, "--strategy", "fixed_window")
	t.Setenv("DEEPSEEK_API_KEY", "")
	writeTestFile(t, input, []byte(`{"case_id":"a","task_id":"t","split":"dev","condition_id":"none","current_request":"hello ≤","history":[]}
{"case_id":"b","task_id":"t","split":"dev","condition_id":"with","current_request":"hello ≤","history":[{"role":"user","content":"old"},{"role":"assistant","content":"new","other":"not for retrieval"}]}
{"case_id":"c","task_id":"t2","split":"dev","condition_id":"none","current_request":"error fixture","history":[]}
`))
	api := filepath.Join(filepath.Dir(input), "B checkout", "skill_retrieval", "api.py")
	writeTestFile(t, api, []byte(`
class SkillSearch:
    @classmethod
    def from_paths(cls, **kwargs):
        return cls()

    def prepare_query(self, q):
        return {"query_tokens_before": len(q.split()) + 4}

    def request(self, row):
        assert set(row) == {"request_id", "query", "method", "top_k"}
        q = row["query"]
        if q == "error fixture":
            return dict(request_id=row["request_id"], status="error", error=dict(code="invalid_request", message="fixture rejection"))
        assert q in ("hello ≤", "hello ≤\nuser: old\nassistant: new")
        n = self.prepare_query(q)["query_tokens_before"]
        return dict(request_id=row["request_id"], status="ok", ranked_skill_ids=["ordinary"],
                    effective_query=q, query_tokens_before=n, query_tokens_after=n,
                    truncated=False, pool_size=1, retrieval_latency_ms=0.1)
`))
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), args, &out, &errs); code != 1 || !strings.Contains(out.String(), "2 succeeded, 1 failed") {
		t.Fatalf("code=%d stdout=%s stderr=%s", code, &out, &errs)
	}
	var cfg runConfig
	if err := json.Unmarshal(readTestFile(t, filepath.Join(output, "run_config.json")), &cfg); err != nil ||
		cfg.Strategy != "fixed_window" || cfg.Succeeded != 2 || cfg.Failed != 1 || cfg.Rewrite != nil {
		t.Fatalf("config=%+v err=%v", cfg, err)
	}
	for _, name := range []string{"predictions.jsonl", "query-audit.jsonl"} {
		lines := bytes.Split(bytes.TrimSpace(readTestFile(t, filepath.Join(output, name))), []byte("\n"))
		if len(lines) != 3 {
			t.Fatalf("%s rows=%d", name, len(lines))
		}
		for i, line := range lines {
			var row map[string]any
			if err := json.Unmarshal(line, &row); err != nil {
				t.Fatal(err)
			}
			if i == 2 {
				if row["status"] != "error" || row["error"] == nil || row["window"] != nil {
					t.Fatal(row)
				}
				continue
			}
			if name == "predictions.jsonl" {
				ids, ok := row["ranked_skill_ids"].([]any)
				if row["strategy"] != "fixed_window" || row["window"] != nil || !ok || len(ids) != 1 || ids[0] != "ordinary" {
					t.Fatal(row)
				}
				continue
			}
			q := []string{"hello ≤", "hello ≤\nuser: old\nassistant: new"}[i]
			win, ok := row["window"].(map[string]any)
			if !ok || row["effective_query"] != q || win["assembled_query"] != q || win["current_tokens_before"] != 6.0 ||
				win["history_messages_total"] != float64(2*i) || win["history_messages_kept"] != float64(2*i) ||
				win["history_clipped"] != false || win["partial_oldest"] != false || row["rewrite"] != nil {
				t.Fatal(row)
			}
		}
	}
}

func TestFixedWindowCLIRejectsMock(t *testing.T) {
	input, output := cliPaths(t)
	var out, errs bytes.Buffer
	args := append(argsFor(input, output), "--strategy", "fixed_window")
	if code := runCLI(context.Background(), args, &out, &errs); code != 2 || !strings.Contains(errs.String(), "bm25") {
		t.Fatalf("code=%d stderr=%s", code, &errs)
	}
}

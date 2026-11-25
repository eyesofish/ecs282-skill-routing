package main

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/eyesofish/ecs282-skill-routing/internal/runner"
)

func makeSavedFixture(t *testing.T, input string) string {
	t.Helper()
	dir := t.TempDir()
	raw := readTestFile(t, input)
	cases, err := runner.LoadCases(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	cfg := runConfig{
		SchemaVersion: 1, RunID: "original", Strategy: "query_rewriting", Method: "bm25",
		InputSHA256: digestOf(raw), Status: "completed", Total: len(cases), Succeeded: len(cases),
		Rewrite: &rewriteConfig{Provider: "deepseek", RequestedModel: "deepseek-flash", PromptVersion: "standalone-en-v1",
			Thinking: "disabled", MaxTokens: 128, Timeout: "1m0s"},
	}
	body, err := json.Marshal(cfg)
	if err != nil {
		t.Fatal(err)
	}
	writeTestFile(t, filepath.Join(dir, "run_config.json"), body)
	var rows bytes.Buffer
	in, out, total := 2, 1, 3
	for i := len(cases) - 1; i >= 0; i-- {
		c := cases[i]
		historical := runner.RewriteAudit{Query: "frozen ≤ " + c.CaseID(), RequestedModel: "deepseek-flash", ReturnedModel: "served",
			Provider: "deepseek", PromptVersion: "standalone-en-v1", Thinking: "disabled", MaxTokens: 128,
			RequestedAt: time.Now().UTC(), HTTPStatus: 200, Usage: &runner.RewriteUsage{PromptTokens: &in, CompletionTokens: &out, TotalTokens: &total}}
		if err := json.NewEncoder(&rows).Encode(map[string]any{"case_id": c.CaseID(), "status": "success",
			"effective_query": "B normalized the original query", "rewrite": historical}); err != nil {
			t.Fatal(err)
		}
	}
	writeTestFile(t, filepath.Join(dir, "query-audit.jsonl"), rows.Bytes())
	return dir
}

func TestDenseMethodsUseBAndFrozenRewritesByID(t *testing.T) {
	t.Setenv("DEEPSEEK_API_KEY", "")
	transport := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = transport })
	http.DefaultTransport = stubDeepSeekTransport(func(*http.Request) (*http.Response, error) {
		t.Fatal("frozen evaluation reached the network")
		return nil, nil
	})
	for _, method := range []string{"e5", "rrf"} {
		t.Run(method, func(t *testing.T) {
			input, output, args := bm25FixtureArgs(t)
			source := makeSavedFixture(t, input)
			cache := t.TempDir()
			manifest := []byte(`{"schema":2,"encoder":{"device":"cpu","torch_num_threads":3,"batch_size":8}}`)
			writeTestFile(t, filepath.Join(cache, "manifest.json"), manifest)
			api := filepath.Join(filepath.Dir(input), "B checkout", "skill_retrieval", "api.py")
			writeTestFile(t, api, []byte(`
class SkillSearch:
    @classmethod
    def from_paths(cls, **kwargs):
        from pathlib import Path
        assert (Path(kwargs["cache_dir"]) / "manifest.json").is_file()
        assert (kwargs["device"], kwargs["num_threads"], kwargs["batch_size"]) == ("cpu", 3, 8)
        return cls()
    def request(self, r):
        assert set(r) == {"request_id","query","method","top_k"}
        assert r["method"] == "`+method+`" and r["query"] == "frozen ≤ " + r["request_id"]
        return dict(request_id=r["request_id"],status="ok",ranked_skill_ids=[r["method"]+"-original"],
                    effective_query="normalized",query_tokens_before=7,query_tokens_after=7,
                    truncated=False,pool_size=1,retrieval_latency_ms=0.05)
`))
			args = append(args, "--retriever", method, "--cache-dir", cache, "--strategy", "query_rewriting", "--rewrite-run", source)
			var stdout, stderr bytes.Buffer
			if code := runCLI(context.Background(), args, &stdout, &stderr); code != 0 {
				t.Fatalf("%d %s", code, &stderr)
			}
			var cfg runConfig
			if err := json.Unmarshal(readTestFile(t, filepath.Join(output, "run_config.json")), &cfg); err != nil {
				t.Fatal(err)
			}
			if cfg.Method != method || cfg.Succeeded != 3 || cfg.BM25 != nil || cfg.Retrieval == nil || cfg.Retrieval.DenseCache == nil ||
				cfg.Retrieval.ManifestSHA256 != digestOf(manifest) || cfg.Retrieval.Dir != cache ||
				cfg.RewriteReplay == nil || cfg.RewriteReplay.APICalls != 0 || cfg.RewriteReplay.SourceRunID != "original" ||
				cfg.RewriteReplay.SourceAuditSHA256 != digestOf(readTestFile(t, filepath.Join(source, "query-audit.jsonl"))) {
				t.Fatal(cfg)
			}
			for _, line := range bytes.Split(bytes.TrimSpace(readTestFile(t, filepath.Join(output, "query-audit.jsonl"))), []byte("\n")) {
				var row struct {
					ID      string               `json:"case_id"`
					Rewrite *runner.RewriteAudit `json:"rewrite"`
				}
				if err := json.Unmarshal(line, &row); err != nil {
					t.Fatal(err)
				}
				if row.Rewrite == nil || row.Rewrite.SourceRunID != "original" || row.Rewrite.Query != "frozen ≤ "+row.ID {
					t.Fatal(string(line))
				}
			}
		})
	}
}

func TestSavedRunRejectsWrongInputInvalidSourceAndDuplicateIDs(t *testing.T) {
	input, _ := cliPaths(t)
	data := readTestFile(t, input)
	cases, err := runner.LoadCases(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	dir := makeSavedFixture(t, input)
	verify := func(sha string) error {
		_, _, _, err := readSavedRun(dir, sha, runner.DefaultRewriteModel, cases)
		return err
	}
	if verify("another cohort") == nil {
		t.Fatal("accepted changed input digest")
	}
	path := filepath.Join(dir, "query-audit.jsonl")
	original := string(readTestFile(t, path))
	for _, bad := range []string{
		strings.Replace(original, `"case_id":"3"`, `"case_id":"1"`, 1),
		strings.Replace(original, `"frozen ≤ 3"`, `"  "`, 1),
		strings.Replace(original, `"http_status":200`, `"http_status":503`, 1),
		strings.Join(strings.Split(original, "\n")[1:], "\n"),
	} {
		writeTestFile(t, path, []byte(bad))
		if verify(digestOf(data)) == nil {
			t.Fatal("accepted invalid audit", bad)
		}
	}
	writeTestFile(t, path, []byte(original))
	if err := verify(digestOf(data)); err != nil {
		t.Fatal(err)
	}
}

func TestInvalidCacheOrReplayFlagsCannotStartARun(t *testing.T) {
	_, out, args := bm25FixtureArgs(t)
	for _, flags := range [][]string{
		{"--retriever", "rrf"},
		{"--retriever", "bm25", "--cache-dir", "wrong"},
		{"--retriever", "e5", "--cache-dir", "x", "--strategy", "query_only", "--rewrite-run", "wrong"},
		{"--strategy", "query_rewriting", "--rewrite-run", ""},
	} {
		var stdout, stderr bytes.Buffer
		if code := runCLI(context.Background(), append(args, flags...), &stdout, &stderr); code != 2 {
			t.Fatal(code, stderr.String())
		}
		if _, err := os.Stat(out); !os.IsNotExist(err) {
			t.Fatalf("output created: %v", err)
		}
	}
}

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type stubDeepSeekTransport func(*http.Request) (*http.Response, error)

func (f stubDeepSeekTransport) RoundTrip(req *http.Request) (*http.Response, error) { return f(req) }

// Exercise the public CLI and Python worker. Only the remote API and the
// retrieval index are replaced; the test never sends a network request.
func TestDeepSeekCLIProducesScoreableRowsAndSeparateRewriteAudit(t *testing.T) {
	input, outDir, args := bm25FixtureArgs(t)
	args = append(args, "--strategy", "query_rewriting", "--rewrite-model", "test-model", "--rewrite-timeout", "9s")
	cases := strings.ReplaceAll(fixture, "hello", "resolve that table reference")
	writeTestFile(t, input, []byte(cases))
	const fakeKey = "OFFLINE_TEST_FIXTURE_KEY"
	t.Setenv("DEEPSEEK_API_KEY", fakeKey)
	api := filepath.Join(filepath.Dir(input), "B checkout", "skill_retrieval", "api.py")
	writeTestFile(t, api, append(readTestFile(t, api), []byte("\nimport os\nassert 'DEEPSEEK_API_KEY' not in os.environ\n")...))
	calls := 0
	transport := http.DefaultTransport
	t.Cleanup(func() { http.DefaultTransport = transport })
	http.DefaultTransport = stubDeepSeekTransport(func(req *http.Request) (*http.Response, error) {
		if req.URL.String() != "https://api.deepseek.com/chat/completions" || req.Header.Get("Authorization") != "Bearer "+fakeKey {
			t.Fatal("incorrect destination or authentication")
		}
		queries := []string{"hello", "world", "third"}
		q := queries[calls]
		calls++
		raw := fmt.Sprintf(`{"model":"served-test","choices":[{"finish_reason":"stop","message":{"role":"assistant","content":%q}}],"usage":{"prompt_tokens":10,"completion_tokens":2,"total_tokens":12}}`, q)
		return &http.Response{StatusCode: 200, Header: make(http.Header), Body: io.NopCloser(strings.NewReader(raw)), Request: req}, nil
	})
	var out, errs bytes.Buffer
	if code := runCLI(context.Background(), args, &out, &errs); code != 1 || calls != 3 || !strings.Contains(out.String(), "2 succeeded, 1 failed") {
		t.Fatalf("code=%d, calls=%d, stdout=%s stderr=%s", code, calls, &out, &errs)
	}
	expectedStatus := []string{"success", "error", "success"}
	for _, name := range []string{"predictions.jsonl", "query-audit.jsonl", "run_config.json"} {
		raw := readTestFile(t, filepath.Join(outDir, name))
		if bytes.Contains(raw, []byte(fakeKey)) || strings.Contains(out.String()+errs.String(), fakeKey) {
			t.Fatal("credential leaked")
		}
		if name == "run_config.json" {
			var config runConfig
			if err := json.Unmarshal(raw, &config); err != nil {
				t.Fatal(err)
			}
			settings := config.Rewrite
			if config.Strategy != "query_rewriting" || config.Simulated || config.Failed != 1 || settings == nil ||
				settings.Provider != "deepseek" || settings.RequestedModel != "test-model" || settings.PromptVersion == "" ||
				settings.Timeout != "9s" || settings.MaxTokens != 128 || settings.Thinking != "disabled" || settings.Temperature != 0 {
				t.Fatal(config)
			}
			continue
		}
		lines := strings.Split(strings.TrimSpace(string(raw)), "\n")
		if len(lines) != 3 {
			t.Fatalf("%s: %d lines", name, len(lines))
		}
		for i, line := range lines {
			var row map[string]any
			if err := json.Unmarshal([]byte(line), &row); err != nil {
				t.Fatal(err)
			}
			if row["status"] != expectedStatus[i] {
				t.Fatal(row)
			}
			if name == "predictions.jsonl" {
				if row["strategy"] != "query_rewriting" || row["rewrite"] != nil || row["effective_query"] != nil {
					t.Fatal(row)
				}
				continue
			}
			rewrite, ok := row["rewrite"].(map[string]any)
			q := []string{"hello", "world", "third"}[i]
			if !ok || rewrite["query"] != q || rewrite["returned_model"] != "served-test" || rewrite["usage"] == nil {
				t.Fatal(row)
			}
			if i != 1 && row["effective_query"] != q {
				t.Fatal(row)
			}
		}
	}
}

func TestDeepSeekCLIRejectsMissingKeyAndInvalidRewriteFlagsBeforeCreatingOutput(t *testing.T) {
	input, outDir := cliPaths(t)
	bm25Args := []string{"--input", input, "--output-dir", outDir, "--run-id", "r", "--retriever", "bm25", "--python", "unused", "--model-dir", ".", "--candidates", input, "--retrieval-repo", "."}
	for _, tc := range []struct {
		name, key string
		args      []string
	}{
		{"missing key", "", []string{"--strategy", "query_rewriting"}},
		{"blank model", "offline", []string{"--strategy", "query_rewriting", "--rewrite-model", "  "}},
		{"zero timeout", "offline", []string{"--strategy", "query_rewriting", "--rewrite-timeout", "0s"}},
		{"rewrite flag in query only", "", []string{"--strategy", "query_only", "--rewrite-model", "deepseek-flash"}},
		{"rewrite flag in fixed window", "", []string{"--strategy", "fixed_window", "--rewrite-timeout", "1m"}},
		{"unknown strategy", "", []string{"--strategy", "other"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("DEEPSEEK_API_KEY", tc.key)
			var out, errs bytes.Buffer
			code := runCLI(context.Background(), append(bm25Args, tc.args...), &out, &errs)
			if code != 2 || errs.Len() == 0 {
				t.Fatalf("code=%d stderr=%s", code, &errs)
			}
			if _, err := os.Stat(outDir); !os.IsNotExist(err) {
				t.Fatalf("invalid CLI created run directory: %v", err)
			}
		})
	}
}

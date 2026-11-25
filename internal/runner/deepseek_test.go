package runner

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const testRewriteKey = "placeholder-for-rewrite-tests"
const rewriteResponse = `{"model":"model-returned","system_fingerprint":"fp1","choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"  stand-alone query ≤ 1  "}}],"usage":{"prompt_tokens":8,"completion_tokens":3,"total_tokens":11,"prompt_cache_hit_tokens":0,"prompt_cache_miss_tokens":8}}`

func localDeepSeek(t *testing.T, handler http.HandlerFunc) *DeepSeek {
	t.Helper()
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	d, err := NewDeepSeek(testRewriteKey, DefaultRewriteModel, 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	if d.endpoint != "https://api.deepseek.com/chat/completions" {
		t.Fatal("unexpected production endpoint")
	}
	d.endpoint = server.URL + "/chat/completions"
	return d
}

func TestDeepSeekRequestAndAudit(t *testing.T) {
	history := []Message{{Role: "user", Content: "Keep ≤ 1 s."}, {Role: "assistant", Content: "I will use metric A.\nThen compare B."}}
	const current = "  Now apply it to B!  "
	d := localDeepSeek(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.URL.Path != "/chat/completions" || r.Header.Get("Authorization") != "Bearer "+testRewriteKey || r.Header.Get("Content-Type") != "application/json" {
			t.Error("incorrect API request method, endpoint or headers")
		}
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
			return
		}
		if strings.Contains(string(body), testRewriteKey) {
			t.Error("credential in request body")
		}
		var request struct {
			Model       string
			Messages    []Message
			MaxTokens   int `json:"max_tokens"`
			Thinking    struct{ Type string }
			Temperature *float64
			Stream      *bool
		}
		if err := json.Unmarshal(body, &request); err != nil {
			t.Error(err)
			return
		}
		if request.Model != DefaultRewriteModel || request.MaxTokens != 128 || request.Thinking.Type != "disabled" || request.Temperature == nil || *request.Temperature != 0 || request.Stream == nil || *request.Stream {
			t.Error("wrong generation settings")
		}
		if len(request.Messages) != 2 || request.Messages[0] != (Message{Role: "system", Content: rewriteInstruction}) || request.Messages[1].Role != "user" {
			t.Error("wrong message envelope")
			return
		}
		var fields map[string]json.RawMessage
		if err := json.Unmarshal([]byte(request.Messages[1].Content), &fields); err != nil {
			t.Error(err)
			return
		}
		var gotHistory []Message
		var gotCurrent string
		if len(fields) != 2 || json.Unmarshal(fields["history"], &gotHistory) != nil ||
			json.Unmarshal(fields["current_request"], &gotCurrent) != nil || gotCurrent != current || !reflect.DeepEqual(history, gotHistory) {
			t.Error("expected exactly the original ordered history and request")
		}
		// A local round trip can be shorter than one Windows clock tick.
		// Make the positive-duration assertion below exercise a measurable call.
		time.Sleep(20 * time.Millisecond)
		fmt.Fprint(w, rewriteResponse)
	})
	before := time.Now().UTC()
	audit, err := d.Rewrite(context.Background(), history, current)
	if err != nil {
		t.Fatal(err)
	}
	if audit.Query != "stand-alone query ≤ 1" || audit.RequestedModel != DefaultRewriteModel || audit.ReturnedModel != "model-returned" || audit.SystemFingerprint != "fp1" ||
		audit.Provider != "deepseek" || audit.PromptVersion != RewritePromptVersion || audit.Thinking != "disabled" || audit.MaxTokens != 128 || audit.Temperature != 0 ||
		audit.RequestedAt.Before(before) || audit.RequestedAt.After(time.Now()) || audit.RequestedAt.Location() != time.UTC || audit.LatencyMS <= 0 || audit.HTTPStatus != 200 {
		t.Fatalf("wrong audit: %+v", audit)
	}
	if *audit.Usage.PromptTokens != 8 || *audit.Usage.CompletionTokens != 3 || *audit.Usage.TotalTokens != 11 || *audit.Usage.CacheHitTokens != 0 {
		t.Fatalf("wrong usage: %+v", audit.Usage)
	}
	evidence, err := json.Marshal(audit)
	if err != nil || strings.Contains(string(evidence), testRewriteKey) {
		t.Error("invalid audit JSON")
	}
}

func TestDeepSeekInvalidResponsesNeverBecomeQueries(t *testing.T) {
	for _, tc := range []struct {
		name     string
		response string
		hasUsage bool
	}{
		{"empty", strings.Replace(rewriteResponse, "  stand-alone query ≤ 1  ", "  ", 1), true},
		{"truncated", strings.Replace(rewriteResponse, `"stop"`, `"length"`, 1), true},
		{"role", strings.Replace(rewriteResponse, `"assistant"`, `"tool"`, 1), true},
		{"missing_model", strings.Replace(rewriteResponse, `"model-returned"`, `""`, 1), true},
		{"missing_choices", `{"model":"m","choices":[],"usage":{"prompt_tokens":1,"completion_tokens":0,"total_tokens":1}}`, true},
		{"bad_json", testRewriteKey, false},
		{"trailing_json", rewriteResponse + " {}", false},
		{"large", strings.Repeat(" ", 1<<20) + rewriteResponse, false},
		{"missing_usage", strings.Replace(rewriteResponse, `"usage"`, `"metadata"`, 1), false},
		{"missing_total", strings.Replace(rewriteResponse, `"total_tokens"`, `"other"`, 1), false},
		{"total_mismatch", strings.Replace(rewriteResponse, `"total_tokens":11`, `"total_tokens":3`, 1), false},
		{"negative_count", strings.Replace(rewriteResponse, `"prompt_tokens":8`, `"prompt_tokens":-1`, 1), false},
		{"bad_cache_counts", strings.Replace(rewriteResponse, `"prompt_cache_hit_tokens":0`, `"prompt_cache_hit_tokens":1`, 1), false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			d := localDeepSeek(t, func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, tc.response) })
			audit, err := d.Rewrite(context.Background(), nil, "current request")
			if err == nil || strings.Contains(err.Error(), testRewriteKey) || audit == nil || audit.Query != "" || (audit.Usage != nil) != tc.hasUsage {
				t.Fatalf("bad response accepted or failure metadata incorrect: %+v, %v", audit, err)
			}
		})
	}
}

func TestDeepSeekHTTPFailureNoRetryOrRedirect(t *testing.T) {
	var redirected atomic.Int32
	other := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		redirected.Add(1)
	}))
	defer other.Close()
	for _, status := range []int{http.StatusUnauthorized, http.StatusPaymentRequired, http.StatusTooManyRequests, http.StatusInternalServerError, http.StatusTemporaryRedirect, http.StatusCreated} {
		t.Run(fmt.Sprint(status), func(t *testing.T) {
			var calls atomic.Int32
			d := localDeepSeek(t, func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				w.Header().Set("Location", other.URL)
				w.WriteHeader(status)
				fmt.Fprint(w, testRewriteKey)
			})
			audit, err := d.Rewrite(context.Background(), nil, "current request")
			if err == nil || !strings.Contains(err.Error(), fmt.Sprint(status)) || strings.Contains(err.Error(), testRewriteKey) ||
				calls.Load() != 1 || redirected.Load() != 0 || audit.HTTPStatus != status || audit.Query != "" {
				t.Fatalf("incorrect HTTP failure handling: %v", err)
			}
		})
	}
}

func TestDeepSeekDeadlineAndCancellation(t *testing.T) {
	release := make(chan struct{})
	defer close(release)
	d := localDeepSeek(t, func(w http.ResponseWriter, r *http.Request) { <-release })
	d.timeout = 30 * time.Millisecond
	audit, err := d.Rewrite(context.Background(), nil, "query")
	if !errors.Is(err, context.DeadlineExceeded) || audit == nil || audit.Query != "" || audit.LatencyMS <= 0 {
		t.Fatalf("expected timeout and empty query, got %+v, %v", audit, err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	audit, err = d.Rewrite(ctx, nil, "query")
	if !errors.Is(err, context.Canceled) || audit != nil {
		t.Fatal("expected cancellation before API call")
	}
}

func TestDeepSeekRequiresUsableSettings(t *testing.T) {
	for _, cfg := range []struct {
		k, m    string
		timeout time.Duration
	}{
		{"", DefaultRewriteModel, time.Second}, {"bad\r\nkey", DefaultRewriteModel, time.Second},
		{testRewriteKey, " ", time.Second}, {testRewriteKey, DefaultRewriteModel, 0},
	} {
		if _, err := NewDeepSeek(cfg.k, cfg.m, cfg.timeout); err == nil {
			t.Error("accepted invalid settings")
		}
	}
}

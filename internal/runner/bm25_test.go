package runner

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestRRFTopKUsesFiniteFusionUnion(t *testing.T) {
	text, truncated, latency := "text", false, 0.5
	for _, tc := range []struct {
		method               string
		topK, pool, returned int
		valid                bool
	}{
		{"rrf", 20, 1000, 20, true}, {"rrf", 20, 1000, 19, false},
		{"rrf", 150, 1000, 100, true}, {"rrf", 150, 1000, 150, true}, {"rrf", 150, 1000, 99, false},
		{"rrf", 250, 1000, 161, true}, {"rrf", 250, 1000, 200, true}, {"rrf", 250, 1000, 201, false},
		{"rrf", 250, 75, 75, true}, {"rrf", 250, 75, 74, false},
		{"e5", 250, 1000, 200, false}, {"bm25", 250, 1000, 200, false},
	} {
		ids := make([]string, tc.returned)
		for i := range ids {
			ids[i] = fmt.Sprint(i)
		}
		response := bm25Response{ID: "1", Status: "ok", IDs: ids, Pool: tc.pool,
			Effective: &text, Before: 8, After: 8, Truncated: &truncated, Latency: &latency}
		err := response.validate(bm25Request{ID: "1", Method: tc.method, TopK: tc.topK}, 0)
		if (err == nil) != tc.valid {
			t.Errorf("%+v: %v", tc, err)
		}
	}
}

// Use the test binary as the peer to exercise real pipes and process cleanup
// on both Windows and Unix without downloading a tokenizer for every test.
func TestBM25WorkerHelper(t *testing.T) {
	mode := os.Getenv("RUNNER_BM25_TEST_PEER")
	if mode == "" {
		return
	}
	if mode == "bad-start" {
		fmt.Println(`{"status":"wrong"}`)
		os.Exit(0)
	}
	if mode == "hang-start" {
		time.Sleep(time.Minute)
	}
	fmt.Println(`{"status":"ready"}`)
	lines := bufio.NewScanner(os.Stdin)
	for lines.Scan() {
		var req struct {
			ID     string `json:"request_id"`
			Query  string `json:"query"`
			Method string `json:"method"`
			TopK   int    `json:"top_k"`
		}
		var fields map[string]json.RawMessage
		if json.Unmarshal(lines.Bytes(), &req) != nil || json.Unmarshal(lines.Bytes(), &fields) != nil ||
			len(fields) != 4 || req.ID == "" || req.Method != "bm25" || req.TopK != 2 {
			os.Exit(3)
		}
		response := map[string]any{"request_id": req.ID, "status": "ok", "ranked_skill_ids": []string{"s2", "s1"},
			"effective_query": req.Query, "query_tokens_before": 8, "query_tokens_after": 8,
			"truncated": false, "pool_size": 5, "retrieval_latency_ms": 0.5}
		switch req.Query {
		case "backend error":
			response = map[string]any{"request_id": req.ID, "status": "error", "error": map[string]string{"code": "invalid_request", "message": "test message"}}
		case "third query":
			time.Sleep(20 * time.Millisecond)
		case "wrong id":
			response["request_id"] = "other"
		case "bad ranking":
			response["ranked_skill_ids"] = []string{"s2", "s2"}
		case "short ranking":
			response["ranked_skill_ids"] = []string{"s2"}
		case "different pool":
			response["pool_size"] = 6
		case "missing audit":
			delete(response, "truncated")
		case "hang":
			time.Sleep(time.Minute)
		case "crash":
			os.Exit(42)
		}
		if err := json.NewEncoder(os.Stdout).Encode(response); err != nil {
			os.Exit(4)
		}
	}
	os.Exit(0)
}

func testBM25Worker(ctx context.Context, mode string, timeout time.Duration) (*BM25, error) {
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestBM25WorkerHelper$")
	cmd.Env = append(os.Environ(), "RUNNER_BM25_TEST_PEER="+mode)
	cmd.Stderr = io.Discard
	return startBM25(ctx, cmd, timeout)
}

func TestBM25PersistentRequestsAndAudit(t *testing.T) {
	ctx := context.Background()
	b, err := testBM25Worker(ctx, "serve", 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := b.Close(); err != nil {
			t.Error(err)
		}
	})
	for _, query := range []string{"原文\nline 2", "backend error", "third query"} {
		ids, err := b.Retrieve(ctx, query, 2)
		if query == "backend error" {
			var failure *Failure
			if !errors.As(err, &failure) || failure.Code != "invalid_request" || failure.Message != "test message" || b.LastQueryAudit() != nil {
				t.Fatalf("backend error=%v audit=%+v", err, b.LastQueryAudit())
			}
			continue
		}
		audit := b.LastQueryAudit()
		if err != nil || !reflect.DeepEqual(ids, []string{"s2", "s1"}) || audit == nil ||
			audit.EffectiveQuery != query || audit.PoolSize != 5 || audit.QueryTokensBefore != 8 || audit.RetrievalLatencyMS != 0.5 {
			t.Fatalf("query=%q ids=%v audit=%+v err=%v", query, ids, audit, err)
		}
		if query == "third query" && audit.CallerLatencyMS < 10 {
			t.Fatalf("caller latency did not include the peer's response delay: %+v", audit)
		}
	}
	if err := b.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Retrieve(ctx, "closed", 2); err == nil {
		t.Fatal("used closed worker")
	}
}

func TestBM25RejectsBrokenPeer(t *testing.T) {
	for _, query := range []string{"wrong id", "bad ranking", "short ranking", "missing audit", "crash"} {
		t.Run(query, func(t *testing.T) {
			b, err := testBM25Worker(context.Background(), "serve", 5*time.Second)
			if err != nil {
				t.Fatal(err)
			}
			defer b.Close()
			_, err = b.Retrieve(context.Background(), query, 2)
			if err == nil || b.LastQueryAudit() != nil {
				t.Fatalf("accepted response to %q", query)
			}
			if closeErr := b.Close(); closeErr == nil {
				t.Fatal("Close reported a clean session after a broken response")
			}
			if _, err = b.Retrieve(context.Background(), "later", 2); err == nil {
				t.Fatal("reused broken protocol")
			}
		})
	}
}

func TestRunStopsAtCaseThatLostBM25Worker(t *testing.T) {
	ctx := context.Background()
	b, err := testBM25Worker(ctx, "serve", 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer b.Close()
	second := loadTestCase(t, strings.Replace(caseLine(exampleCase(t, "two")), "request two", "crash", 1))
	cases := []Case{exampleCase(t, "one"), second, exampleCase(t, "three")}
	rows, err := Run(ctx, cases, Config{RunID: "run", TopK: 2}, b)
	var exited *exec.ExitError
	if !errors.As(err, &exited) || exited.ExitCode() != 42 || !strings.Contains(err.Error(), `case "two"`) {
		t.Fatalf("lost case or process exit cause: %v", err)
	}
	if b.sequence != 2 || len(rows) != 1 || rows[0].CaseID != "one" || rows[0].Status != "ok" {
		t.Fatalf("requests=%d rows=%+v", b.sequence, rows)
	}
}

func TestBM25RejectsPoolChange(t *testing.T) {
	ctx := context.Background()
	b, err := testBM25Worker(ctx, "serve", 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer b.Close()
	if _, err = b.Retrieve(ctx, "first", 2); err != nil {
		t.Fatal(err)
	}
	if _, err = b.Retrieve(ctx, "different pool", 2); err == nil || !strings.Contains(err.Error(), "pool_size") || b.LastQueryAudit() != nil {
		t.Fatalf("accepted changing pool_size: err=%v audit=%+v", err, b.LastQueryAudit())
	}
	if _, err = b.Retrieve(ctx, "later", 2); err == nil {
		t.Fatal("reused worker after pool_size changed")
	}
}

func TestBM25StartupAndRequestDeadlines(t *testing.T) {
	for _, mode := range []string{"bad-start", "hang-start"} {
		timeout := 5 * time.Second
		if mode == "hang-start" {
			timeout = 150 * time.Millisecond
		}
		if b, err := testBM25Worker(context.Background(), mode, timeout); err == nil {
			b.Close()
			t.Fatalf("%s accepted", mode)
		}
	}
	b, err := testBM25Worker(context.Background(), "serve", 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer b.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 125*time.Millisecond)
	defer cancel()
	_, err = b.Retrieve(ctx, "hang", 2)
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("timed-out request: %v", err)
	}
	for i := 0; i < 2; i++ {
		if err := b.Close(); !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("Close lost the request timeout: %v", err)
		}
	}
	if _, err = b.Retrieve(context.Background(), "later", 2); err == nil || !strings.Contains(err.Error(), "closed") {
		t.Fatalf("reused timed-out worker: %v", err)
	}
}

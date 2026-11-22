package runner

import (
	"context"
	"errors"
	"os/exec"
	"reflect"
	"slices"
	"strings"
	"testing"
)

func TestExcludeDeepSeekKeyPreservesOtherSubprocessVariables(t *testing.T) {
	cmd := &exec.Cmd{Env: []string{"deepseek_api_key=fixture", "ABC=two=three", "DEEPSEEK_API_KEY_ENV=keep"}}
	ExcludeDeepSeekKey(cmd)
	for _, entry := range cmd.Env {
		name, _, _ := strings.Cut(entry, "=")
		if strings.EqualFold(name, "DEEPSEEK_API_KEY") {
			t.Fatal("subprocess received the provider key")
		}
	}
	if !slices.Contains(cmd.Env, "ABC=two=three") || !slices.Contains(cmd.Env, "DEEPSEEK_API_KEY_ENV=keep") {
		t.Fatal("subprocess lost unrelated environment variables")
	}
}

type rewriteFunc func(context.Context, []Message, string) (*RewriteAudit, error)

func (fn rewriteFunc) Rewrite(ctx context.Context, h []Message, q string) (*RewriteAudit, error) {
	return fn(ctx, h, q)
}

func TestRunRewritesHistoryAndOnlyRetrievesSuccessfulQueries(t *testing.T) {
	first := loadTestCase(t, `{"case_id":"first","task_id":"t","split":"dev","condition_id":"related","current_request":"apply it","history":[{"role":"user","content":"format ≤ 10 rows","extension":"omit"}],"extension":"omit"}`)
	cases := []Case{first, exampleCase(t, "2"), exampleCase(t, "3"), exampleCase(t, "4"), exampleCase(t, "5")}
	calls := 0
	rewrite := rewriteFunc(func(ctx context.Context, h []Message, q string) (*RewriteAudit, error) {
		c := cases[calls]
		calls++
		if !reflect.DeepEqual(h, c.History()) || q != c.CurrentRequest() {
			t.Fatalf("unexpected rewrite input %v %q", h, q)
		}
		switch calls {
		case 2:
			return &RewriteAudit{}, errors.New("HTTP 429")
		case 3:
			return &RewriteAudit{Query: "  "}, nil
		case 4:
			return nil, nil
		}
		return &RewriteAudit{Query: "rewritten " + q}, nil
	})
	backend := &recordingRetriever{fn: func(n int) ([]string, error) {
		if n == 2 {
			return nil, &Failure{"retrieval_failed", "index failed"}
		}
		return []string{"a", "b"}, nil
	}}
	ps, err := RunWithRewriter(context.Background(), cases, Config{"r", 2}, backend, rewrite)
	if err != nil || len(ps) != len(cases) || calls != len(cases) {
		t.Fatalf("predictions=%v err=%v calls=%d", ps, err, calls)
	}
	if !reflect.DeepEqual(backend.queries, []string{"rewritten apply it", "rewritten request 5"}) {
		t.Fatal(backend.queries)
	}
	for i, p := range ps {
		if p.CaseID != cases[i].CaseID() || p.Strategy != "query_rewriting" {
			t.Fatal(p)
		}
		if i == 0 {
			if p.Status != "ok" || p.Rewrite.Query != backend.queries[0] || !reflect.DeepEqual(p.RankedSkillIDs, []string{"a", "b"}) {
				t.Fatal(p)
			}
		} else if p.Error == nil || p.Status != "error" || len(p.RankedSkillIDs) != 0 {
			t.Fatal(p)
		}
	}
	if ps[1].Error.Code != "rewrite_failed" || ps[1].Rewrite == nil || ps[4].Error.Code != "retrieval_failed" || ps[4].Rewrite.Query != backend.queries[1] {
		t.Fatal(ps)
	}
}

func TestRunStopsAfterCancellationDuringRewrite(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	backend := &recordingRetriever{}
	rewrite := rewriteFunc(func(context.Context, []Message, string) (*RewriteAudit, error) {
		cancel()
		return &RewriteAudit{Query: "should never reach B"}, nil
	})
	ps, err := RunWithRewriter(ctx, []Case{exampleCase(t, "one")}, Config{"r", 1}, backend, rewrite)
	if !errors.Is(err, context.Canceled) || len(ps) != 0 || len(backend.queries) != 0 {
		t.Fatalf("ps=%v err=%v queries=%v", ps, err, backend.queries)
	}
}

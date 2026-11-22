package runner

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"strings"
	"testing"
)

func exampleCase(t *testing.T, id string) Case {
	t.Helper()
	return loadTestCase(t, `{"case_id":"`+id+`","task_id":"task-`+id+`","split":"dev","condition_id":"no-history","current_request":"request `+id+`","history":[]}`)
}

func loadTestCase(t *testing.T, input string) Case {
	t.Helper()
	cases, err := LoadCases(strings.NewReader(input))
	if err != nil || len(cases) != 1 {
		t.Fatalf("bad test case: %v", err)
	}
	return cases[0]
}

func caseLine(c Case) string {
	b, _ := json.Marshal(c)
	return string(b)
}

func TestLoadCases(t *testing.T) {
	c := exampleCase(t, "one")
	cases, err := LoadCases(strings.NewReader("\ufeff\n" + caseLine(c) + "\n\n"))
	if err != nil || !reflect.DeepEqual(cases, []Case{c}) {
		t.Fatalf("got %#v, %v", cases, err)
	}
}

func TestLoadCasesRejectsBadInput(t *testing.T) {
	valid := caseLine(exampleCase(t, "one"))
	duplicate := exampleCase(t, "two")
	duplicate = loadTestCase(t, strings.Replace(strings.Replace(caseLine(duplicate), "task-two", "task-one", 1), `"dev"`, `"test"`, 1))
	cases := map[string]string{
		"empty":                 "\n",
		"malformed":             "{",
		"trailing object":       valid + " {}",
		"answer field":          strings.TrimSuffix(valid, "}") + `,"skill_names":["answer"]}`,
		"empty request":         strings.Replace(valid, "request one", "  ", 1),
		"null history":          strings.Replace(valid, `"history":[]`, `"history":null`, 1),
		"missing history":       strings.Replace(valid, `,"history":[]`, "", 1),
		"unknown split":         strings.Replace(valid, `"dev"`, `"train"`, 1),
		"duplicate case":        valid + "\n" + valid,
		"task crosses split":    valid + "\n" + caseLine(duplicate),
		"unknown message field": strings.Replace(valid, `"history":[]`, `"history":[{"role":"user","content":"hi","answer":"hidden"}]`, 1),
		"bad role":              strings.Replace(valid, `"history":[]`, `"history":[{"role":"system","content":"hi"}]`, 1),
		"empty history message": strings.Replace(valid, `"history":[]`, `"history":[{"role":"user","content":" "}]`, 1),
		"oversized":             strings.Replace(valid, "request one", strings.Repeat("x", 1024*1024), 1),
		"invalid utf8":          strings.Replace(valid, "request one", "bad\xff", 1),
	}
	for name, input := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := LoadCases(strings.NewReader(input)); err == nil {
				t.Fatal("expected input rejection")
			}
		})
	}
}

type recordingRetriever struct {
	queries []string
	limits  []int
	fn      func(int) ([]string, error)
}

func (r *recordingRetriever) Name() string    { return "test-backend" }
func (r *recordingRetriever) Simulated() bool { return false }
func (r *recordingRetriever) Retrieve(_ context.Context, query string, topK int) ([]string, error) {
	r.queries = append(r.queries, query)
	r.limits = append(r.limits, topK)
	return r.fn(len(r.queries))
}

func TestRunIsolatesRequestAndPreservesIdentity(t *testing.T) {
	one, two := exampleCase(t, "one"), exampleCase(t, "two")
	one = loadTestCase(t, strings.Replace(caseLine(one), `"history":[]`, `"history":[{"role":"user","content":"history must not enter query"}]`, 1))
	backend := &recordingRetriever{fn: func(int) ([]string, error) { return []string{"skill-b", "skill-a"}, nil }}
	predictions, err := Run(context.Background(), []Case{one, two}, Config{RunID: "run-1", TopK: 2}, backend)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(backend.queries, []string{one.CurrentRequest(), two.CurrentRequest()}) || !reflect.DeepEqual(backend.limits, []int{2, 2}) {
		t.Fatalf("unexpected calls: %#v", backend)
	}
	if len(predictions) != 2 {
		t.Fatalf("got %d records", len(predictions))
	}
	for i, p := range predictions {
		c := []Case{one, two}[i]
		if p.CaseID != c.CaseID() || p.TaskID != c.TaskID() || p.ConditionID != c.ConditionID() || p.RunID != "run-1" || p.Status != "ok" || p.Strategy != "query_only" || p.Method != "test-backend" || p.Simulated {
			t.Fatalf("identity/metadata mismatch: %#v", p)
		}
		if !reflect.DeepEqual(p.RankedSkillIDs, []string{"skill-b", "skill-a"}) {
			t.Fatal(p)
		}
	}
}

func TestRunRecordsFailureAndContinues(t *testing.T) {
	backend := &recordingRetriever{fn: func(n int) ([]string, error) {
		if n == 2 {
			return nil, errors.New("backend unavailable")
		}
		return []string{"skill-a"}, nil
	}}
	ps, err := Run(context.Background(), []Case{exampleCase(t, "1"), exampleCase(t, "2"), exampleCase(t, "3")}, Config{"r", 2}, backend)
	if err != nil || len(ps) != 3 {
		t.Fatalf("got %v, %v", ps, err)
	}
	if ps[0].Status != "ok" || ps[1].Status != "error" || ps[2].Status != "ok" || ps[1].Error == nil || ps[1].Error.Code != "retrieval_failed" || len(ps[1].RankedSkillIDs) != 0 {
		t.Fatal(ps)
	}
}

func TestRunRejectsInvalidRankings(t *testing.T) {
	for _, ids := range [][]string{nil, {""}, {" "}, {"a", "a"}, {"a", "b", "c"}} {
		backend := &recordingRetriever{fn: func(int) ([]string, error) { return ids, nil }}
		ps, err := Run(context.Background(), []Case{exampleCase(t, "one")}, Config{"r", 2}, backend)
		if err != nil || len(ps) != 1 || ps[0].Status != "error" || ps[0].Error.Code != "invalid_ranking" {
			t.Fatalf("ids=%v: %v, %v", ids, ps, err)
		}
	}
}

func TestRunCopiesBackendSlices(t *testing.T) {
	shared := []string{"initial"}
	backend := &recordingRetriever{fn: func(n int) ([]string, error) {
		if n == 2 {
			shared[0] = "changed"
		}
		return shared, nil
	}}
	ps, err := Run(context.Background(), []Case{exampleCase(t, "1"), exampleCase(t, "2")}, Config{"r", 1}, backend)
	if err != nil || ps[0].RankedSkillIDs[0] != "initial" || ps[1].RankedSkillIDs[0] != "changed" {
		t.Fatalf("%v, %v", ps, err)
	}
}

func TestRunSecondFailureKeepsOrderAndContinues(t *testing.T) {
	for name, tc := range map[string]struct {
		ids  []string
		err  error
		code string
	}{
		"backend error with partial IDs": {[]string{"must-not-leak"}, errors.New("backend unavailable"), "retrieval_failed"},
		"backend error without message":  {nil, errors.New("\u3000\t"), "retrieval_failed"},
		"nil ranking":                    {nil, nil, "invalid_ranking"},
		"empty ranking":                  {[]string{}, nil, "invalid_ranking"},
		"empty ID":                       {[]string{""}, nil, "invalid_ranking"},
		"Unicode blank ID":               {[]string{"\u3000\t"}, nil, "invalid_ranking"},
		"duplicate ID":                   {[]string{"a", "a"}, nil, "invalid_ranking"},
		"too many IDs":                   {[]string{"a", "b", "c"}, nil, "invalid_ranking"},
	} {
		t.Run(name, func(t *testing.T) {
			cases := []Case{exampleCase(t, "1"), exampleCase(t, "2"), exampleCase(t, "3")}
			backend := &recordingRetriever{fn: func(n int) ([]string, error) {
				if n == 2 {
					return tc.ids, tc.err
				}
				return []string{"valid"}, nil
			}}
			ps, err := Run(context.Background(), cases, Config{"r", 2}, backend)
			if err != nil || len(ps) != 3 || len(backend.queries) != 3 {
				t.Fatalf("results=%+v calls=%v err=%v", ps, backend.queries, err)
			}
			for i, p := range ps {
				if p.CaseID != cases[i].CaseID() || p.TaskID != cases[i].TaskID() || backend.queries[i] != cases[i].CurrentRequest() {
					t.Fatalf("order changed: %+v", ps)
				}
				if i != 1 && (p.Status != "ok" || p.Error != nil || !reflect.DeepEqual(p.RankedSkillIDs, []string{"valid"})) {
					t.Fatalf("good case failed: %+v", p)
				}
			}
			p := ps[1]
			if p.Status != "error" || p.Error == nil || p.Error.Code != tc.code || strings.TrimSpace(p.Error.Message) == "" || len(p.RankedSkillIDs) != 0 {
				t.Fatalf("bad failure record: %+v", p)
			}
			encoded, err := json.Marshal(p)
			if err != nil || strings.Contains(string(encoded), "ranked_skill_ids") {
				t.Fatalf("failure serialized a ranking: %s, %v", encoded, err)
			}
		})
	}
}

func TestRunCancellationDuringRetrievalStopsBeforeThirdCase(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	backend := &recordingRetriever{fn: func(n int) ([]string, error) {
		if n == 2 {
			cancel()
		}
		return []string{"valid"}, nil
	}}
	ps, err := Run(ctx, []Case{exampleCase(t, "1"), exampleCase(t, "2"), exampleCase(t, "3")}, Config{"r", 1}, backend)
	if !errors.Is(err, context.Canceled) || len(backend.queries) != 2 || len(ps) != 1 || ps[0].CaseID != "1" || ps[0].Status != "ok" {
		t.Fatalf("results=%+v calls=%v err=%v", ps, backend.queries, err)
	}
}

func TestRunCancelsAndValidatesConfiguration(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	backend := &recordingRetriever{fn: func(int) ([]string, error) { return []string{"a"}, nil }}
	if _, err := Run(ctx, []Case{exampleCase(t, "1")}, Config{"r", 1}, backend); !errors.Is(err, context.Canceled) {
		t.Fatalf("got %v", err)
	}
	if len(backend.queries) != 0 {
		t.Fatal("called backend after cancellation")
	}
	for _, conf := range []Config{{"", 1}, {"r", 0}} {
		if _, err := Run(context.Background(), []Case{exampleCase(t, "1")}, conf, backend); err == nil {
			t.Fatal("invalid config accepted")
		}
	}
}

func TestMockExplicitAndDeterministic(t *testing.T) {
	mock := &MockRetriever{FailOnCall: 2}
	ps, err := Run(context.Background(), []Case{exampleCase(t, "1"), exampleCase(t, "2"), exampleCase(t, "3")}, Config{"r", 20}, mock)
	if err != nil || len(ps) != 3 {
		t.Fatalf("%v, %v", ps, err)
	}
	if !ps[0].Simulated || ps[0].Method != "mock" || !reflect.DeepEqual(ps[0].RankedSkillIDs, []string{"demo/alpha", "demo/beta", "demo/gamma"}) || ps[1].Status != "error" || !reflect.DeepEqual(ps[0].RankedSkillIDs, ps[2].RankedSkillIDs) {
		t.Fatal(ps)
	}
}

type auditedRetriever struct {
	recordingRetriever
	audit QueryAudit
}

func (r *auditedRetriever) LastQueryAudit() *QueryAudit { return &r.audit }

func TestRunSnapshotsAuditAndKeepsBackendFailureCode(t *testing.T) {
	r := &auditedRetriever{}
	r.fn = func(n int) ([]string, error) {
		r.audit.EffectiveQuery = r.queries[n-1]
		if n == 2 {
			return nil, &Failure{Code: "invalid_request", Message: "backend rejected query"}
		}
		return []string{"skill"}, nil
	}
	cases := []Case{exampleCase(t, "1"), exampleCase(t, "2"), exampleCase(t, "3")}
	ps, err := Run(context.Background(), cases, Config{"run", 1}, r)
	if err != nil || len(ps) != 3 {
		t.Fatalf("expected three results: %+v, %v", ps, err)
	}
	if ps[0].Audit == nil || ps[0].Audit.EffectiveQuery != cases[0].CurrentRequest() ||
		ps[2].Audit == nil || ps[2].Audit.EffectiveQuery != cases[2].CurrentRequest() {
		t.Fatalf("audit no longer matches case: %+v", ps)
	}
	if ps[1].Audit != nil || ps[1].Error == nil || ps[1].Error.Code != "invalid_request" || ps[1].Error.Message != "backend rejected query" {
		t.Fatalf("failed case contains a stale audit or a different failure: %+v", ps[1])
	}
}

package runner

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
)

type windowWithoutAudit struct{ recordingRetriever }

func (*windowWithoutAudit) RetrieveWindow(context.Context, string, []Message, int) ([]string, error) {
	return []string{"s"}, nil
}

func (*windowWithoutAudit) LastQueryAudit() *QueryAudit { return nil }

func TestRunFixedWindowRequiresMatchingAudit(t *testing.T) {
	ps, err := RunWithStrategy(context.Background(), []Case{exampleCase(t, "one")}, Config{"r", 1}, &windowWithoutAudit{}, "fixed_window", nil)
	if err != nil || len(ps) != 1 || ps[0].Error == nil || ps[0].Status != "error" || len(ps[0].RankedSkillIDs) != 0 {
		t.Fatalf("unexpected predictions or error: %+v, %v", ps, err)
	}
}

func TestFixedWindowAuditChecksBudgetAndRetention(t *testing.T) {
	history := []Message{{Role: "user", Content: "old"}, {Role: "assistant", Content: "new"}}
	req := bm25Request{Query: "now", Strategy: "fixed_window", History: &history}
	for _, tc := range []struct {
		name  string
		audit *WindowAudit
		count int
		ok    bool
	}{
		{"kept partial newest", &WindowAudit{"now\nassistant: ew", 5, 2, 1, true, true}, 256, true},
		{"current exhausts budget", &WindowAudit{"now", 257, 2, 0, true, false}, 257, true},
		{"missing window", nil, 5, false},
		{"wrong history total", &WindowAudit{"now", 5, 1, 0, true, false}, 5, false},
		{"lost current", &WindowAudit{"assistant: new", 5, 2, 1, true, false}, 11, false},
		{"changed current without history", &WindowAudit{"now!", 5, 2, 0, true, false}, 5, false},
		{"budget exceeded with history", &WindowAudit{"now\nassistant: new", 5, 2, 1, true, false}, 257, false},
		{"hid partial message", &WindowAudit{"now\nuser: ld\nassistant: new", 5, 2, 2, false, true}, 256, false},
		{"hidden clipping", &WindowAudit{"now", 256, 2, 0, false, false}, 256, false},
		{"claimed partial without history", &WindowAudit{"now", 256, 2, 0, true, true}, 256, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if err := tc.audit.validate(req, tc.count); (err == nil) != tc.ok {
				t.Fatalf("err=%v want success=%t", err, tc.ok)
			}
		})
	}
}

func TestFixedWindowAuditRequiresZeroAndFalseFieldsOnWire(t *testing.T) {
	const raw = `{"assembled_query":"now","current_tokens_before":5,"history_messages_total":0,"history_messages_kept":0,"history_clipped":false,"partial_oldest":false}`
	for _, bad := range []string{
		strings.Replace(raw, `"history_messages_kept":0,`, "", 1),
		strings.Replace(raw, `,"partial_oldest":false`, "", 1),
		strings.Replace(raw, `"history_clipped":false`, `"history_clipped":null`, 1),
	} {
		var audit WindowAudit
		if json.Unmarshal([]byte(bad), &audit) == nil {
			t.Fatalf("accepted incomplete audit %s", bad)
		}
	}
}

package runner

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
)

type fixedWindowRetriever interface {
	RetrieveWindow(context.Context, string, []Message, int) ([]string, error)
	LastQueryAudit() *QueryAudit
}

// WindowAudit describes history selection before B applies its query policy.
// HistoryMessagesKept includes the oldest selected message even if partial.
type WindowAudit struct {
	AssembledQuery       string `json:"assembled_query"`
	CurrentTokensBefore  int    `json:"current_tokens_before"`
	HistoryMessagesTotal int    `json:"history_messages_total"`
	HistoryMessagesKept  int    `json:"history_messages_kept"`
	HistoryClipped       bool   `json:"history_clipped"`
	PartialOldest        bool   `json:"partial_oldest"`
}

// Empty history legitimately yields zero counts and false flags. Reject
// absent or null fields so incomplete bridge responses cannot claim parity.
func (w *WindowAudit) UnmarshalJSON(data []byte) error {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(data, &fields); err != nil {
		return err
	}
	for _, key := range []string{"assembled_query", "current_tokens_before", "history_messages_total", "history_messages_kept", "history_clipped", "partial_oldest"} {
		if value := fields[key]; len(value) == 0 || string(value) == "null" {
			return fmt.Errorf("missing fixed_window audit field %q", key)
		}
	}
	type plain WindowAudit
	return json.Unmarshal(data, (*plain)(w))
}

func (w *WindowAudit) validate(req bm25Request, assembledTokens int) error {
	if w == nil || req.History == nil || w.CurrentTokensBefore <= 0 || w.HistoryMessagesTotal != len(*req.History) ||
		w.HistoryMessagesKept < 0 || w.HistoryMessagesKept > w.HistoryMessagesTotal ||
		w.HistoryClipped != (w.HistoryMessagesKept < w.HistoryMessagesTotal || w.PartialOldest) {
		return errors.New("missing or inconsistent fixed_window history counts")
	}
	if w.HistoryMessagesKept == 0 {
		if w.AssembledQuery != req.Query || assembledTokens != w.CurrentTokensBefore || w.PartialOldest {
			return errors.New("fixed_window changed the current request with no retained history")
		}
	} else if !strings.HasPrefix(w.AssembledQuery, req.Query+"\n") || w.CurrentTokensBefore >= 256 || assembledTokens > 256 {
		return errors.New("fixed_window lost current text or exceeded the available history budget")
	}
	return nil
}

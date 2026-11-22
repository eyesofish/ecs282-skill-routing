// Package runner handles case validation and experiment orchestration.
package runner

import (
	"context"
	"errors"
	"strings"
)

type Failure struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

func (f *Failure) Error() string { return f.Message }

type Prediction struct {
	SchemaVersion  int           `json:"schema_version"`
	RunID          string        `json:"run_id"`
	CaseID         string        `json:"case_id"`
	TaskID         string        `json:"task_id"`
	ConditionID    string        `json:"condition_id"`
	Strategy       string        `json:"strategy"`
	Method         string        `json:"method"`
	Simulated      bool          `json:"simulated"`
	Status         string        `json:"status"`
	RankedSkillIDs []string      `json:"ranked_skill_ids,omitempty"`
	Error          *Failure      `json:"error,omitempty"`
	Audit          *QueryAudit   `json:"-"`
	Rewrite        *RewriteAudit `json:"-"`
}

type Config struct {
	RunID string
	TopK  int
}

// Retriever receives the chosen query. A fixed-window backend also implements
// RetrieveWindow to assemble the query using its own loaded tokenizer.
type Retriever interface {
	Retrieve(context.Context, string, int) ([]string, error)
	Name() string
	Simulated() bool
}

// Rewriter sees only the conversation text and publishes the exact query sent to retrieval.
type Rewriter interface {
	Rewrite(context.Context, []Message, string) (*RewriteAudit, error)
}

// Run records per-case failures but returns immediately on cancellation.
func Run(ctx context.Context, cases []Case, config Config, retriever Retriever) ([]Prediction, error) {
	return RunWithRewriter(ctx, cases, config, retriever, nil)
}

// RunWithRewriter uses query_only when no rewriter is supplied.
func RunWithRewriter(ctx context.Context, cases []Case, config Config, retriever Retriever, rewriter Rewriter) ([]Prediction, error) {
	strategy := "query_only"
	if rewriter != nil {
		strategy = "query_rewriting"
	}
	return RunWithStrategy(ctx, cases, config, retriever, strategy, rewriter)
}

// RunWithStrategy selects the retrieval input explicitly. Only the fixed-window
// bridge and the rewrite provider receive history. Neither sees case labels.
func RunWithStrategy(ctx context.Context, cases []Case, config Config, retriever Retriever, strategy string, rewriter Rewriter) ([]Prediction, error) {
	if strings.TrimSpace(config.RunID) == "" || config.TopK <= 0 {
		return nil, errors.New("run ID must not be blank and top K must be positive")
	}
	if retriever == nil || strings.TrimSpace(retriever.Name()) == "" {
		return nil, errors.New("a named retriever is required")
	}
	if (strategy == "query_rewriting") != (rewriter != nil) {
		return nil, errors.New("a rewriter is required only for query_rewriting")
	}
	var window fixedWindowRetriever
	switch strategy {
	case "query_only", "query_rewriting":
	case "fixed_window":
		var ok bool
		window, ok = retriever.(fixedWindowRetriever)
		if !ok {
			return nil, errors.New("fixed_window requires a tokenizer-aware retriever")
		}
	default:
		return nil, errors.New("unknown input strategy")
	}
	if err := validateCases(cases); err != nil {
		return nil, err
	}
	results := make([]Prediction, 0, len(cases))
	audited, _ := retriever.(interface{ LastQueryAudit() *QueryAudit })
	for _, c := range cases {
		if err := ctx.Err(); err != nil {
			return results, err
		}
		p := Prediction{
			SchemaVersion: 1, RunID: config.RunID, CaseID: c.CaseID(),
			TaskID: c.TaskID(), ConditionID: c.ConditionID(), Strategy: strategy,
			Method: retriever.Name(), Simulated: retriever.Simulated(), Status: "ok",
		}
		query := c.CurrentRequest()
		if rewriter != nil {
			audit, err := rewriter.Rewrite(ctx, c.History(), query)
			if cancelErr := ctx.Err(); cancelErr != nil {
				return results, cancelErr
			}
			p.Rewrite = audit
			if err == nil && (audit == nil || strings.TrimSpace(audit.Query) == "") {
				err = errors.New("rewriter returned an empty query")
			}
			if err != nil {
				p.Status, p.Error = "error", &Failure{"rewrite_failed", err.Error()}
				results = append(results, p)
				continue
			}
			query = audit.Query
		}
		var ids []string
		var err error
		if window != nil {
			ids, err = window.RetrieveWindow(ctx, query, c.History(), config.TopK)
		} else {
			ids, err = retriever.Retrieve(ctx, query, config.TopK)
		}
		if cancelErr := ctx.Err(); cancelErr != nil {
			return results, cancelErr
		}
		if err != nil {
			code := "retrieval_failed"
			var failure *Failure
			if errors.As(err, &failure) && strings.TrimSpace(failure.Code) != "" {
				code = failure.Code
			}
			message := err.Error()
			if strings.TrimSpace(message) == "" {
				message = "retriever failed without an error message"
			}
			p.Status, p.Error = "error", &Failure{code, message}
		} else if err := validateRanking(ids, config.TopK); err != nil {
			p.Status, p.Error = "error", &Failure{"invalid_ranking", err.Error()}
		} else {
			if audited != nil {
				if audit := audited.LastQueryAudit(); audit != nil {
					snapshot := *audit
					if audit.Window != nil {
						windowSnapshot := *audit.Window
						snapshot.Window = &windowSnapshot
					}
					p.Audit = &snapshot
				}
			}
			if window != nil && (p.Audit == nil || p.Audit.Window == nil) {
				p.Status, p.Error = "error", &Failure{"retrieval_failed", "fixed_window retriever returned a ranking without its window audit"}
			} else {
				// Backend buffers may be reused; each result must own its ranking.
				p.RankedSkillIDs = append([]string(nil), ids...)
			}
		}
		results = append(results, p)
	}
	return results, nil
}

func validateRanking(ids []string, topK int) error {
	if len(ids) == 0 || len(ids) > topK {
		return errors.New("ranking must contain between 1 and top_k IDs")
	}
	seen := make(map[string]bool)
	for _, id := range ids {
		if strings.TrimSpace(id) == "" || seen[id] {
			return errors.New("ranking contains a blank or duplicate skill ID")
		}
		seen[id] = true
	}
	return nil
}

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

// Retriever receives only the chosen query, never the case IDs, history or labels.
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
	if strings.TrimSpace(config.RunID) == "" || config.TopK <= 0 {
		return nil, errors.New("run ID must not be blank and top K must be positive")
	}
	if retriever == nil || strings.TrimSpace(retriever.Name()) == "" {
		return nil, errors.New("a named retriever is required")
	}
	if err := validateCases(cases); err != nil {
		return nil, err
	}
	results := make([]Prediction, 0, len(cases))
	audited, _ := retriever.(interface{ LastQueryAudit() *QueryAudit })
	strategy := "query_only"
	if rewriter != nil {
		strategy = "query_rewriting"
	}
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
		ids, err := retriever.Retrieve(ctx, query, config.TopK)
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
			// Backend buffers may be reused; each result must own its ranking.
			p.RankedSkillIDs = append([]string(nil), ids...)
			if audited != nil {
				if audit := audited.LastQueryAudit(); audit != nil {
					snapshot := *audit
					p.Audit = &snapshot
				}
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

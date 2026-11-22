package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"path/filepath"
	"strings"

	"github.com/eyesofish/ecs282-skill-routing/internal/runner"
)

type rewriteReplay struct {
	SourceRunID        string `json:"source_run_id"`
	SourceConfigSHA256 string `json:"source_config_sha256"`
	SourceAuditSHA256  string `json:"source_audit_sha256"`
	APICalls           int    `json:"api_calls"`
}

// Hash the same bytes that are decoded, including the source file line endings.
func digestOf(data []byte) string {
	return fmt.Sprintf("%x", sha256.Sum256(data))
}

func readSavedRun(dir, inputSHA, model string, cases []runner.Case) (map[string]*runner.RewriteAudit, *rewriteReplay, *rewriteConfig, error) {
	configBytes, err := readInput(filepath.Join(dir, "run_config.json"))
	if err != nil {
		return nil, nil, nil, err
	}
	var source runConfig
	if err := json.Unmarshal(configBytes, &source); err != nil {
		return nil, nil, nil, err
	}
	settings := source.Rewrite
	if source.SchemaVersion != 1 || strings.TrimSpace(source.RunID) == "" || source.InputSHA256 != inputSHA ||
		source.Simulated || source.Strategy != "query_rewriting" || source.RewriteReplay != nil ||
		source.Status != "completed" || source.Total != len(cases) || source.Succeeded != len(cases) || source.Failed != 0 {
		return nil, nil, nil, errors.New("expected a complete, live query_rewriting run for the exact input bytes and cohort")
	}
	if settings == nil || settings.Provider != runner.DeepSeekProvider || settings.RequestedModel != model ||
		settings.PromptVersion != runner.RewritePromptVersion || settings.Thinking != runner.RewriteThinking ||
		settings.Temperature != runner.RewriteTemperature || settings.MaxTokens != runner.RewriteMaxTokens {
		return nil, nil, nil, errors.New("source model, prompt or decoding settings do not match")
	}
	auditBytes, err := readInput(filepath.Join(dir, "query-audit.jsonl"))
	if err != nil {
		return nil, nil, nil, err
	}
	expected := make(map[string]bool, len(cases))
	for _, c := range cases {
		expected[c.CaseID()] = true
	}
	saved := make(map[string]*runner.RewriteAudit, len(cases))
	for i, line := range bytes.Split(bytes.TrimSpace(auditBytes), []byte("\n")) {
		var row struct {
			ID      string               `json:"case_id"`
			Status  string               `json:"status"`
			Rewrite *runner.RewriteAudit `json:"rewrite"`
		}
		if err := json.Unmarshal(line, &row); err != nil {
			return nil, nil, nil, fmt.Errorf("source audit line %d: %w", i+1, err)
		}
		if !expected[row.ID] || row.Status != "success" || !row.Rewrite.ValidOriginal(model) {
			return nil, nil, nil, fmt.Errorf("unexpected, duplicate or invalid original rewrite at source audit line %d (%q)", i+1, row.ID)
		}
		delete(expected, row.ID)
		row.Rewrite.SourceRunID = source.RunID
		saved[row.ID] = row.Rewrite
	}
	if len(expected) != 0 {
		return nil, nil, nil, fmt.Errorf("source audit is missing %d cases", len(expected))
	}
	replay := &rewriteReplay{SourceRunID: source.RunID, SourceConfigSHA256: digestOf(configBytes), SourceAuditSHA256: digestOf(auditBytes)}
	return saved, replay, settings, nil
}

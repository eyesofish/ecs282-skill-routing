package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"

	"github.com/eyesofish/ecs282-skill-routing/internal/runner"
)

// outputOps keeps file faults controllable in tests, without replacing the
// entire filesystem or sharing mutable package-level test hooks.
type outputOps struct {
	create  func(string) (io.WriteCloser, error)
	publish func(string, string) error
}

func diskOutputOps() outputOps {
	return outputOps{
		create: func(path string) (io.WriteCloser, error) {
			return os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0644)
		},
		publish: os.Rename,
	}
}

// A v1 has a closed schema. Transport and query details belong in the audit.
type scorePrediction struct {
	SchemaVersion  string   `json:"schema_version"`
	RunID          string   `json:"run_id"`
	CaseID         string   `json:"case_id"`
	Strategy       string   `json:"strategy"`
	Method         string   `json:"method"`
	Status         string   `json:"status"`
	RankedSkillIDs []string `json:"ranked_skill_ids"`
	Error          string   `json:"error,omitempty"`
}

func predictionRow(p runner.Prediction) any {
	if p.Simulated {
		return p
	}
	row := scorePrediction{
		SchemaVersion: "1.0", RunID: p.RunID, CaseID: p.CaseID, Strategy: p.Strategy,
		Method: p.Method, Status: "success", RankedSkillIDs: p.RankedSkillIDs,
	}
	if p.Error != nil {
		row.Status = "error"
		row.RankedSkillIDs = []string{}
		row.Error = p.Error.Message
	}
	return row
}

func auditRow(p runner.Prediction) any {
	status := "success"
	if p.Error != nil {
		status = "error"
	}
	return struct {
		CaseID string `json:"case_id"`
		Status string `json:"status"`
		*runner.QueryAudit
		Rewrite *runner.RewriteAudit `json:"rewrite,omitempty"`
		Error   *runner.Failure      `json:"error,omitempty"`
	}{p.CaseID, status, p.Audit, p.Rewrite, p.Error}
}

func (ops outputOps) writeRows(ctx context.Context, path string, predictions []runner.Prediction, row func(runner.Prediction) any) error {
	return ops.withNewFile(ctx, path, func(w io.Writer) error {
		encoder := json.NewEncoder(w)
		for _, p := range predictions {
			if err := encoder.Encode(row(p)); err != nil {
				return err
			}
		}
		return nil
	})
}

func (ops outputOps) writeJSON(ctx context.Context, path string, value any) error {
	return ops.withNewFile(ctx, path, func(w io.Writer) error {
		encoder := json.NewEncoder(w)
		encoder.SetIndent("", "  ")
		return encoder.Encode(value)
	})
}

// writeSummary is called only after predictions close successfully, in the new
// directory reserved by runCLI. The final name is the completion marker.
func (ops outputOps) writeSummary(ctx context.Context, path string, value any) error {
	temporaryPath := path + ".tmp"
	if err := ops.writeJSON(ctx, temporaryPath, value); err != nil {
		return fmt.Errorf("write temporary summary: %w", err)
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := ops.publish(temporaryPath, path); err != nil {
		return fmt.Errorf("publish summary: %w", err)
	}
	// Successful publication commits this run. A later cancellation must not
	// report it as incomplete while a valid completion marker is visible.
	return nil
}

func (ops outputOps) withNewFile(ctx context.Context, path string, write func(io.Writer) error) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	file, err := ops.create(path)
	if err != nil {
		return err
	}
	writeErr := write(checkedOutputWriter{ctx: ctx, writer: file})
	closeErr := file.Close()
	// Always close, preserve both causes, and observe cancellation during Close.
	return errors.Join(writeErr, closeErr, ctx.Err())
}

type checkedOutputWriter struct {
	ctx    context.Context
	writer io.Writer
}

func (w checkedOutputWriter) Write(p []byte) (int, error) {
	if err := w.ctx.Err(); err != nil {
		return 0, err
	}
	n, err := w.writer.Write(p)
	if err != nil {
		return n, err
	}
	if n != len(p) {
		return n, io.ErrShortWrite
	}
	return n, w.ctx.Err()
}

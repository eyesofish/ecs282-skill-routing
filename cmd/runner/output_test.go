package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

// These wrappers use real temporary files, but inject faults at exact operations.
// Close still closes the underlying file even when reporting a simulated error.
type observedOutputFile struct {
	file       *os.File
	write      func([]byte) (int, error)
	close      func() error
	closeCalls int
}

func (f *observedOutputFile) Write(p []byte) (int, error) {
	if f.write != nil {
		return f.write(p)
	}
	return f.file.Write(p)
}

func (f *observedOutputFile) Close() error {
	f.closeCalls++
	err := f.file.Close()
	if f.close != nil {
		return errors.Join(err, f.close())
	}
	return err
}

func observeOutputFile(t *testing.T, path string) (*observedOutputFile, error) {
	t.Helper()
	file, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return nil, err
	}
	t.Cleanup(func() { _ = file.Close() }) // Leak safeguard; assertions still check production Close calls.
	return &observedOutputFile{file: file}, nil
}

func outputKind(path string) string {
	if filepath.Base(path) == "predictions.jsonl" {
		return "predictions"
	}
	return "summary"
}

func requireNoCompletion(t *testing.T, output string) {
	t.Helper()
	path := filepath.Join(output, "run_config.json")
	if data, err := os.ReadFile(path); err == nil {
		t.Errorf("incomplete run published run_config.json: %s", data)
	} else if !errors.Is(err, os.ErrNotExist) {
		t.Fatal(err)
	}
}

// Contract：文件失败时非零退出、明确未完成、不发布摘要，已打开的文件会关闭。
func TestOutputFileFailuresNeverPublishCompletion(t *testing.T) {
	for _, scenario := range []struct{ kind, phase string }{
		{"predictions", "create"}, {"predictions", "write"}, {"predictions", "short_write"}, {"predictions", "close"},
		{"summary", "create"}, {"summary", "write"}, {"summary", "short_write"}, {"summary", "close"}, {"summary", "publish"},
	} {
		t.Run(scenario.kind+"/"+scenario.phase, func(t *testing.T) {
			input, output := cliPaths(t)
			before, err := os.ReadFile(input)
			if err != nil {
				t.Fatal(err)
			}
			fault := errors.New("injected " + scenario.kind + " " + scenario.phase + " failure")
			var files []*observedOutputFile
			var openedKinds []string
			publishCalls := 0
			ops := diskOutputOps()
			ops.create = func(path string) (io.WriteCloser, error) {
				kind := outputKind(path)
				openedKinds = append(openedKinds, kind)
				if kind == scenario.kind && scenario.phase == "create" {
					return nil, fault
				}
				file, err := observeOutputFile(t, path)
				if err != nil {
					return nil, err
				}
				files = append(files, file)
				if kind == scenario.kind {
					switch scenario.phase {
					case "write", "short_write":
						file.write = func(p []byte) (int, error) {
							n, err := file.file.Write(p[:len(p)/2])
							if err != nil {
								return n, err
							}
							if scenario.phase == "short_write" {
								return n, nil
							}
							return n, fault
						}
					case "close":
						file.close = func() error { return fault }
					}
				}
				return file, nil
			}
			ops.publish = func(from, to string) error {
				publishCalls++
				if scenario.phase == "publish" {
					return fault
				}
				return os.Rename(from, to)
			}
			var out, errs bytes.Buffer
			if code := runCLIWithOutput(context.Background(), argsFor(input, output), &out, &errs, ops); code != 1 {
				t.Errorf("want exit 1, got %d", code)
			}
			if strings.Contains(out.String(), "Processed") {
				t.Errorf("reported completion: %s", out.String())
			}
			if !strings.Contains(errs.String(), "Run incomplete") {
				t.Errorf("missing incomplete report: %s", errs.String())
			}
			wantError := fault.Error()
			if scenario.phase == "short_write" {
				wantError = io.ErrShortWrite.Error()
			}
			if !strings.Contains(errs.String(), wantError) {
				t.Errorf("lost cause %q: %s", wantError, errs.String())
			}
			requireNoCompletion(t, output)
			for _, file := range files {
				if file.closeCalls != 1 {
					t.Errorf("%s closed %d times", file.file.Name(), file.closeCalls)
				}
			}
			if scenario.kind == "predictions" && !reflect.DeepEqual(openedKinds, []string{"predictions"}) {
				t.Errorf("attempted summary after prediction failure: %v", openedKinds)
			}
			if scenario.phase != "publish" && publishCalls != 0 {
				t.Errorf("published after file failure")
			}
			if scenario.phase == "publish" && publishCalls != 1 {
				t.Errorf("publication fault was not reached")
			}
			// 部分文件应留下，既不冒充完成，也不为了“清理”而丢掉排错证据。
			for _, file := range files {
				if _, err := os.Stat(file.file.Name()); err != nil {
					t.Errorf("partial file removed: %v", err)
				}
			}
			after, err := os.ReadFile(input)
			if err != nil || !bytes.Equal(before, after) {
				t.Fatal("input changed")
			}
		})
	}
}

// Invariant：临时摘要成功关闭前，没有正式摘要；发布后所有输出都可读。
func TestOutputPublishesOnlyAfterBothFilesClose(t *testing.T) {
	for _, failOnSecond := range []bool{false, true} {
		name := "all_success"
		if failOnSecond {
			name = "completed_with_errors"
		}
		t.Run(name, func(t *testing.T) {
			input, output := cliPaths(t)
			var events []string
			var files []*observedOutputFile
			ops := diskOutputOps()
			ops.create = func(path string) (io.WriteCloser, error) {
				requireNoCompletion(t, output)
				name := filepath.Base(path)
				events = append(events, "create:"+name)
				file, err := observeOutputFile(t, path)
				if err != nil {
					return nil, err
				}
				files = append(files, file)
				file.close = func() error { events = append(events, "close:"+name); requireNoCompletion(t, output); return nil }
				return file, nil
			}
			ops.publish = func(from, to string) error {
				events = append(events, "publish")
				if len(files) != 2 || files[0].closeCalls != 1 || files[1].closeCalls != 1 {
					t.Error("publication before both files close")
				}
				if filepath.Dir(from) != filepath.Dir(to) || from == to {
					t.Error("summary must use same-directory temporary file")
				}
				requireNoCompletion(t, output)
				data, err := os.ReadFile(from)
				if err != nil || !json.Valid(data) {
					t.Errorf("temporary summary is incomplete: %v", err)
				}
				return os.Rename(from, to)
			}
			args := argsFor(input, output)
			wantCode, wantStatus, wantFailed := 0, "completed", 0
			if failOnSecond {
				args = append(args, "--mock-fail-on-call", "2")
				wantCode, wantStatus, wantFailed = 1, "completed_with_errors", 1
			}
			var out, errs bytes.Buffer
			if code := runCLIWithOutput(context.Background(), args, &out, &errs, ops); code != wantCode {
				t.Fatalf("code=%d: %s", code, errs.String())
			}
			wantEvents := []string{"create:predictions.jsonl", "close:predictions.jsonl", "create:run_config.json.tmp", "close:run_config.json.tmp", "publish"}
			if !reflect.DeepEqual(events, wantEvents) {
				t.Errorf("publication order: %v", events)
			}
			var summary runConfig
			data, err := os.ReadFile(filepath.Join(output, "run_config.json"))
			if err != nil {
				t.Fatal(err)
			}
			if err := json.Unmarshal(data, &summary); err != nil {
				t.Fatal(err)
			}
			if summary.Status != wantStatus || summary.Total != 3 || summary.Failed != wantFailed || summary.Succeeded != 3-wantFailed {
				t.Errorf("wrong completed summary: %+v", summary)
			}
			if _, err := os.Stat(filepath.Join(output, "run_config.json.tmp")); !errors.Is(err, os.ErrNotExist) {
				t.Errorf("temporary name remains after successful rename: %v", err)
			}
			predictions, err := os.ReadFile(filepath.Join(output, "predictions.jsonl"))
			if err != nil || len(bytes.Split(bytes.TrimSpace(predictions), []byte("\n"))) != 3 {
				t.Errorf("incomplete predictions: %v", err)
			}
		})
	}
}

// Failure Mode：即使写入或 Close 返回 nil，中途取消也必须阻止发布。
func TestOutputCancellationBeforePublication(t *testing.T) {
	for _, point := range []string{"predictions:create", "predictions:write", "predictions:close", "summary:create", "summary:write", "summary:close"} {
		t.Run(point, func(t *testing.T) {
			input, output := cliPaths(t)
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			var files []*observedOutputFile
			publishCalls := 0
			ops := diskOutputOps()
			ops.create = func(path string) (io.WriteCloser, error) {
				kind := outputKind(path)
				file, err := observeOutputFile(t, path)
				if err != nil {
					return nil, err
				}
				files = append(files, file)
				if point == kind+":create" {
					cancel()
				}
				file.write = func(p []byte) (int, error) {
					n, err := file.file.Write(p)
					if point == kind+":write" {
						cancel()
					}
					return n, err
				}
				file.close = func() error {
					if point == kind+":close" {
						cancel()
					}
					return nil
				}
				return file, nil
			}
			ops.publish = func(from, to string) error { publishCalls++; return os.Rename(from, to) }
			var out, errs bytes.Buffer
			if code := runCLIWithOutput(ctx, argsFor(input, output), &out, &errs, ops); code != 1 {
				t.Errorf("canceled run exited %d", code)
			}
			if !strings.Contains(errs.String(), context.Canceled.Error()) || !strings.Contains(errs.String(), "Run incomplete") {
				t.Errorf("lost cancellation: %s", errs.String())
			}
			if strings.Contains(out.String(), "Processed") {
				t.Errorf("reported completed: %s", out.String())
			}
			if publishCalls != 0 {
				t.Errorf("attempted publication after cancellation")
			}
			requireNoCompletion(t, output)
			for _, file := range files {
				if file.closeCalls != 1 {
					t.Errorf("file closed %d times", file.closeCalls)
				}
			}
		})
	}
}

func TestOutputCancellationAfterPublicationKeepsCompletedResult(t *testing.T) {
	input, output := cliPaths(t)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	published := false
	ops := diskOutputOps()
	ops.publish = func(from, to string) error {
		if err := os.Rename(from, to); err != nil {
			return err
		}
		published = true
		cancel()
		return nil
	}
	var out, errs bytes.Buffer
	if code := runCLIWithOutput(ctx, argsFor(input, output), &out, &errs, ops); code != 0 {
		t.Fatalf("already published result was called incomplete: code=%d %s", code, errs.String())
	}
	if !published {
		t.Fatal("publication callback was not used")
	}
	if !strings.Contains(out.String(), "Processed 3 cases") {
		t.Fatalf("missing completion: %s", out.String())
	}
	data, err := os.ReadFile(filepath.Join(output, "run_config.json"))
	if err != nil || !json.Valid(data) {
		t.Fatalf("lost completed result: %v", err)
	}
}

func TestOutputPreservesWriteAndCloseErrors(t *testing.T) {
	writeFailure, closeFailure := errors.New("injected write failure"), errors.New("injected close failure")
	var opened *observedOutputFile
	ops := diskOutputOps()
	ops.create = func(path string) (io.WriteCloser, error) {
		file, err := observeOutputFile(t, path)
		if err != nil {
			return nil, err
		}
		opened = file
		file.close = func() error { return closeFailure }
		return file, nil
	}
	err := ops.withNewFile(context.Background(), filepath.Join(t.TempDir(), "partial.json"), func(io.Writer) error { return writeFailure })
	if !errors.Is(err, writeFailure) || !errors.Is(err, closeFailure) {
		t.Fatalf("lost write or close cause: %v", err)
	}
	if opened == nil || opened.closeCalls != 1 {
		t.Fatal("file not closed exactly once")
	}
}

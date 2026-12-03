package runner

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"reflect"
	"strings"
	"testing"
)

func TestCasePreservesUnknownFieldRoundTrip(t *testing.T) {
	// 1. 读取一条合法案例，它只多了一个普通备注字段。
	input, err := os.ReadFile("testdata/case-with-note.jsonl")
	if err != nil {
		t.Fatalf("read fixture: %v", err)
	}

	// 2. 先证明不带备注时可以读取，排除其他字段本身不合法。
	var base map[string]json.RawMessage
	if err := json.Unmarshal(input, &base); err != nil {
		t.Fatalf("decode fixture: %v", err)
	}
	delete(base, "source_note")
	baseJSON, err := json.Marshal(base)
	if err != nil {
		t.Fatalf("encode base case: %v", err)
	}
	baseCases, err := LoadCases(bytes.NewReader(baseJSON))
	if err != nil || len(baseCases) != 1 {
		t.Fatalf("case without source_note must be valid: count=%d, err=%v", len(baseCases), err)
	}

	// 3. 带上备注，也应该读取成功。
	cases, err := LoadCases(bytes.NewReader(input))
	if err != nil {
		t.Fatalf("LoadCases must accept ordinary source_note: %v", err)
	}
	if len(cases) != 1 {
		t.Fatalf("want 1 case, got %d", len(cases))
	}

	// 4. 把读到的同一案例转回 JSON，备注必须存在且内容不变。
	output, err := json.Marshal(cases[0])
	if err != nil {
		t.Fatalf("marshal loaded case: %v", err)
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(output, &fields); err != nil {
		t.Fatalf("decode round-trip output: %v", err)
	}
	noteJSON, exists := fields["source_note"]
	if !exists {
		t.Fatal("source_note disappeared after marshaling the loaded case")
	}
	var note string
	if err := json.Unmarshal(noteJSON, &note); err != nil {
		t.Fatalf("source_note must remain a string: %v", err)
	}
	const wantNote = "这是单元测试的备注"
	if note != wantNote {
		t.Fatalf("source_note changed: got %q, want %q", note, wantNote)
	}
}

// 以下测试按 Contract / Invariant / Failure Mode 分组，完整对应表见 input-test-review.md。
const validCaseJSON = `{"case_id":"case-1","task_id":"task-1","split":"dev","condition_id":"none","current_request":"  original request  ","history":[]}`

func mustJSON(t *testing.T, value any) []byte {
	t.Helper()
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func decodeJSONValue(t *testing.T, data []byte) any {
	t.Helper()
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber() // 比较大整数时不能先损失精度。
	var value any
	if err := decoder.Decode(&value); err != nil {
		t.Fatal(err)
	}
	return value
}

func changeCaseJSON(t *testing.T, change func(map[string]any)) string {
	t.Helper()
	value := decodeJSONValue(t, []byte(validCaseJSON)).(map[string]any)
	change(value)
	return string(mustJSON(t, value))
}

func requireRejected(t *testing.T, input, reason string) {
	t.Helper()
	cases, err := LoadCases(strings.NewReader(input))
	if err == nil {
		t.Fatalf("expected rejection containing %q", reason)
	}
	if cases != nil {
		t.Fatalf("failure returned partial cases: %d", len(cases))
	}
	if !strings.Contains(err.Error(), reason) {
		t.Fatalf("error %q does not locate %q", err, reason)
	}
}

// Contract：普通扩展可以取任意 JSON 值，成功后能够完整往返。
func TestCasePreservesExtensionValues(t *testing.T) {
	for _, value := range []any{"", "note", nil, true, json.Number("9007199254740993"), []any{false, nil, "x"}, map[string]any{"nested": []any{json.Number("123456789012345678901234567890"), nil}}} {
		t.Run(string(mustJSON(t, value)), func(t *testing.T) {
			input := changeCaseJSON(t, func(c map[string]any) { c["source_note"] = value })
			cases, err := LoadCases(strings.NewReader(input))
			if err != nil {
				t.Fatal(err)
			}
			if len(cases) != 1 {
				t.Fatalf("got %d cases", len(cases))
			}
			if got := decodeJSONValue(t, mustJSON(t, cases[0])); !reflect.DeepEqual(got, decodeJSONValue(t, []byte(input))) {
				t.Fatalf("round trip changed data: %#v", got)
			}
		})
	}
}

func TestCasePreservesNestedHistoryExtensions(t *testing.T) {
	input, err := os.ReadFile("testdata/case-with-extras.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	cases, err := LoadCases(bytes.NewReader(input))
	if err != nil {
		t.Fatal(err)
	}
	if len(cases) != 1 {
		t.Fatalf("got %d cases", len(cases))
	}
	if got := decodeJSONValue(t, mustJSON(t, cases[0])); !reflect.DeepEqual(got, decodeJSONValue(t, input)) {
		t.Fatalf("nested extension changed: %#v", got)
	}
	// 读取到的消息列表是副本，调用方修改它不能改变已经校验的案例。
	history := cases[0].History()
	if len(history) != 1 {
		t.Fatalf("got %d history messages", len(history))
	}
	original := history[0]
	history[0].Content = "changed by caller"
	if cases[0].History()[0] != original {
		t.Fatal("caller changed the case history")
	}
	if got := decodeJSONValue(t, mustJSON(t, cases[0])); !reflect.DeepEqual(got, decodeJSONValue(t, input)) {
		t.Fatal("history edit changed the snapshot")
	}
}

// Invariant：字段顺序、格式和普通扩展不得改写真正交给检索器的正文。
func TestCaseExactKeysAndRequestIsolation(t *testing.T) {
	for _, input := range []string{
		validCaseJSON,
		strings.Replace(validCaseJSON, `"current_request":`, `"CURRENT_REQUEST":"wrong","current_request":`, 1),
		strings.Replace(validCaseJSON, `"history":[]`, `"history":[{"role":"user","content":"old request","CONTENT":"wrong"}],"CURRENT_REQUEST":"wrong","source_note":"not a query"`, 1),
		`{ "history": [], "current_request": "  original request  ", "condition_id": "none", "split": "dev", "task_id": "task-1", "case_id": "case-1" }`,
	} {
		t.Run(input, func(t *testing.T) {
			cases, err := LoadCases(strings.NewReader(input))
			if err != nil {
				t.Fatal(err)
			}
			backend := &recordingRetriever{fn: func(int) ([]string, error) { return []string{"demo/alpha"}, nil }}
			predictions, err := Run(context.Background(), cases, Config{"run-1", 3}, backend)
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(backend.queries, []string{"  original request  "}) || !reflect.DeepEqual(backend.limits, []int{3}) {
				t.Fatalf("query changed: %q, limits=%v", backend.queries, backend.limits)
			}
			if got := decodeJSONValue(t, mustJSON(t, cases[0])); !reflect.DeepEqual(got, decodeJSONValue(t, []byte(input))) {
				t.Fatal("input fields changed")
			}
			output := decodeJSONValue(t, mustJSON(t, predictions[0])).(map[string]any)
			for _, key := range []string{"source_note", "history", "current_request", "CURRENT_REQUEST"} {
				if _, exists := output[key]; exists {
					t.Fatalf("prediction leaked %s", key)
				}
			}
		})
	}
}

// Invariant：读后续行和改动返回的 JSON 字节，都不能改掉已加载案例。
func TestCasesOwnTheirSnapshots(t *testing.T) {
	var lines []string
	for i := 0; i < 4; i++ {
		lines = append(lines, changeCaseJSON(t, func(c map[string]any) {
			c["case_id"] = fmt.Sprintf("case-%d", i)
			c["source_note"] = strings.Repeat(fmt.Sprint(i), 40000)
		}))
	}
	input := []byte(strings.Join(lines, "\n"))
	cases, err := LoadCases(bytes.NewReader(input))
	if err != nil {
		t.Fatal(err)
	}
	if len(cases) != len(lines) {
		t.Fatalf("count=%d", len(cases))
	}
	for i := range input {
		input[i] = 'x'
	}
	for i, c := range cases {
		want := decodeJSONValue(t, []byte(lines[i]))
		output := mustJSON(t, c)
		if !reflect.DeepEqual(decodeJSONValue(t, output), want) {
			t.Fatalf("case %d overwritten or reordered", i)
		}
		for j := range output {
			output[j] = 'x'
		}
		if marshaler, ok := any(c).(json.Marshaler); ok {
			raw, err := marshaler.MarshalJSON()
			if err != nil {
				t.Fatal(err)
			}
			for j := range raw {
				raw[j] = 'x'
			}
		}
		if !reflect.DeepEqual(decodeJSONValue(t, mustJSON(t, c)), want) {
			t.Fatalf("case %d shares writable bytes", i)
		}
	}
}

// Failure Mode：必需字段的缺失、null、错误类型及空白不能蒙混过关。
func TestLoadCasesEnforcesRequiredFields(t *testing.T) {
	for _, field := range []string{"case_id", "task_id", "split", "condition_id", "current_request", "history"} {
		for _, variant := range []string{"missing", "null", "wrong_type", "uppercase_only"} {
			t.Run(field+"/"+variant, func(t *testing.T) {
				input := changeCaseJSON(t, func(c map[string]any) {
					switch variant {
					case "missing":
						delete(c, field)
					case "null":
						c[field] = nil
					case "wrong_type":
						c[field] = 123
					case "uppercase_only":
						c[strings.ToUpper(field)] = c[field]
						delete(c, field)
					}
				})
				requireRejected(t, input, field)
			})
		}
	}
	for _, field := range []string{"case_id", "task_id", "condition_id", "current_request"} {
		for _, value := range []string{"", " \t\r\n", "\u0085\u00a0\u1680\u2000\u2028\u2029\u202f\u205f\u3000"} {
			t.Run(field+"/blank/"+fmt.Sprintf("%q", value), func(t *testing.T) {
				requireRejected(t, changeCaseJSON(t, func(c map[string]any) { c[field] = value }), field)
			})
		}
	}
	requireRejected(t, strings.Replace(validCaseJSON, `"dev"`, `"train"`, 1), "split")
}

func TestLoadCasesEnforcesHistoryFields(t *testing.T) {
	for _, field := range []string{"role", "content"} {
		for _, variant := range []string{"missing", "null", "wrong_type", "uppercase_only", "blank"} {
			t.Run(field+"/"+variant, func(t *testing.T) {
				message := map[string]any{"role": "user", "content": "hello"}
				switch variant {
				case "missing":
					delete(message, field)
				case "null":
					message[field] = nil
				case "wrong_type":
					message[field] = []any{}
				case "uppercase_only":
					message[strings.ToUpper(field)] = message[field]
					delete(message, field)
				case "blank":
					message[field] = "\u3000\t"
				}
				input := changeCaseJSON(t, func(c map[string]any) { c["history"] = []any{message} })
				requireRejected(t, input, field)
			})
		}
	}
	for _, history := range []any{[]any{nil}, []any{42}, []any{map[string]any{"role": "system", "content": "x"}}} {
		requireRejected(t, changeCaseJSON(t, func(c map[string]any) { c["history"] = history }), "history")
	}
}

func TestLoadCasesRejectsAnswerKeysThroughoutTree(t *testing.T) {
	for _, key := range []string{"skill_names", "gt_skill_ids", "core_gt_ids", "relevance", "answer"} {
		for _, location := range []string{"root", "history", "nested_object", "nested_array"} {
			t.Run(key+"/"+location, func(t *testing.T) {
				input := changeCaseJSON(t, func(c map[string]any) {
					switch location {
					case "root":
						c[key] = nil
					case "history":
						c["history"] = []any{map[string]any{"role": "user", "content": "x", key: nil}}
					case "nested_object":
						c["metadata"] = map[string]any{"inner": map[string]any{key: nil}}
					case "nested_array":
						c["metadata"] = []any{map[string]any{key: nil}}
					}
				})
				requireRejected(t, input, key)
			})
		}
	}
	requireRejected(t, strings.TrimSuffix(validCaseJSON, "}")+`,"\u0061nswer":null}`, "answer")
	input := changeCaseJSON(t, func(c map[string]any) {
		c["source_note"] = "answer relevance skill_names"
		c["ANSWER"] = "unused extension"
	})
	if _, err := LoadCases(strings.NewReader(input)); err != nil {
		t.Fatalf("string values and uppercase extras are allowed: %v", err)
	}
}

func TestLoadCasesRejectsDuplicateJSONKeys(t *testing.T) {
	for _, extra := range []string{
		`,"case_id":"other"`,
		`,"\u0063ase_id":"other"`,
		`,"metadata":{"note":1,"note":2}`,
		`,"metadata":[{"note":1,"\u006eote":2}]`,
	} {
		t.Run(extra, func(t *testing.T) { requireRejected(t, strings.TrimSuffix(validCaseJSON, "}")+extra+"}", "duplicate") })
	}
	input := strings.Replace(validCaseJSON, `"history":[]`, `"history":[{"role":"user","role":"assistant","content":"x"}]`, 1)
	requireRejected(t, input, "role")
}

func TestLoadCasesRejectsWholeBatch(t *testing.T) {
	for _, bad := range []string{
		"{", "null", "[]", validCaseJSON + " {}", strings.Replace(validCaseJSON, "original request", "bad\xff", 1),
		strings.Replace(validCaseJSON, `"history":[]`, `"history":null`, 1),
	} {
		t.Run(fmt.Sprintf("%q", bad), func(t *testing.T) { requireRejected(t, "\ufeff\n"+validCaseJSON+"\n\n"+bad, "line 4") })
	}
	requireRejected(t, "", "no cases")
	requireRejected(t, "\ufeff\n\n", "no cases")
	requireRejected(t, validCaseJSON+"\n"+validCaseJSON, "case-1")
	crossSplit := changeCaseJSON(t, func(c map[string]any) { c["case_id"] = "case-2"; c["split"] = "test" })
	requireRejected(t, validCaseJSON+"\n"+crossSplit, "task-1")
	if cases, err := LoadCases(strings.NewReader("\ufeff\n\n" + validCaseJSON + "\r\n\n")); err != nil || len(cases) != 1 {
		t.Fatalf("BOM/blank line compatibility: %v", err)
	}
}

func TestLoadCasesPreservesUnicodeAcrossJSONEscapes(t *testing.T) {
	for _, escape := range []string{`\ud800`, `\uDC00`, `\uD800x\uDC00`, `\uD800\u0080`} {
		line := strings.Replace(validCaseJSON, "original request", escape, 1)
		line = strings.Replace(line, "case-1", "case-2", 1)
		requireRejected(t, validCaseJSON+"\n"+line, "line 2: unpaired UTF-16 surrogate")
	}
	for encoded, expected := range map[string]string{
		`\ud83d\uDE80`: "🚀",
		`\\uD800`:      `\uD800`,
		`\uFFFD`:       "�",
	} {
		line := strings.Replace(validCaseJSON, "original request", encoded, 1)
		c := loadTestCase(t, line)
		if c.CurrentRequest() != "  "+expected+"  " {
			t.Errorf("decoded request for %q changed to %q", encoded, c.CurrentRequest())
		}
	}
}

func TestLoadCasesLineSizeBoundary(t *testing.T) {
	base := strings.Replace(validCaseJSON, "  original request  ", "", 1)
	for _, size := range []int{MaxRecordBytes - 1, MaxRecordBytes, MaxRecordBytes + 1} {
		for _, ending := range []string{"", "\n", "\r\n"} {
			t.Run(fmt.Sprintf("%d/%q", size, ending), func(t *testing.T) {
				input := strings.Replace(base, `"current_request":""`, `"current_request":"`+strings.Repeat("x", size-len(base))+`"`, 1) + ending
				cases, err := LoadCases(strings.NewReader(input))
				if size > MaxRecordBytes {
					if err == nil || cases != nil || !strings.Contains(err.Error(), "1 MiB") {
						t.Fatalf("oversize must reject all: %v", err)
					}
				} else if err != nil || len(cases) != 1 {
					t.Fatalf("within limit must load: count=%d err=%v", len(cases), err)
				}
			})
		}
	}
}

type brokenCaseReader struct {
	data []byte
	err  error
}

func (r *brokenCaseReader) Read(p []byte) (int, error) {
	if len(r.data) == 0 {
		return 0, r.err
	}
	n := copy(p, r.data)
	r.data = r.data[n:]
	if len(r.data) == 0 {
		return n, r.err
	}
	return n, nil
}

func TestLoadCasesPropagatesReadFailure(t *testing.T) {
	broken := errors.New("injected read failure")
	for _, data := range []string{"", validCaseJSON[:32], validCaseJSON, validCaseJSON + "\n"} {
		cases, err := LoadCases(&brokenCaseReader{[]byte(data), broken})
		if !errors.Is(err, broken) || cases != nil {
			t.Fatalf("must discard partial batch and preserve cause: cases=%v err=%v", cases, err)
		}
	}
	// 小块读取仍是正常 Reader，不应被当作截断或错误。
	cases, err := LoadCases(io.MultiReader(strings.NewReader(validCaseJSON[:20]), strings.NewReader(validCaseJSON[20:])))
	if err != nil || len(cases) != 1 {
		t.Fatalf("chunked reader: %v", err)
	}
}

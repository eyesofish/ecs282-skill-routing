package runner

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/eyesofish/ecs282-skill-routing/contracts"
)

type Message struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

// Case is an immutable, validated input. The known-field view feeds business
// logic; the complete snapshot preserves extensions when marshaling the case.
// Construct cases through LoadCases, not by assigning fields.
type Case struct {
	caseID         string
	taskID         string
	split          string
	conditionID    string
	currentRequest string
	history        []Message
	raw            json.RawMessage
}

func (c Case) CaseID() string         { return c.caseID }
func (c Case) TaskID() string         { return c.taskID }
func (c Case) Split() string          { return c.split }
func (c Case) ConditionID() string    { return c.conditionID }
func (c Case) CurrentRequest() string { return c.currentRequest }

// History returns a copy of the known message fields, never writable case state.
// Unknown message fields remain in the full case snapshot.
func (c Case) History() []Message {
	result := make([]Message, len(c.history))
	copy(result, c.history)
	return result
}

func (c Case) MarshalJSON() ([]byte, error) {
	if len(c.raw) == 0 {
		return nil, errors.New("cannot marshal an uninitialized case; use LoadCases")
	}
	return bytes.Clone(c.raw), nil
}

// MaxRecordBytes excludes the LF or CRLF line terminator. All field data counts.
const MaxRecordBytes = 1024 * 1024

// LoadCases consumes r and validates the entire input before returning cases.
// Every error discards the partial batch. It does not retrieve or write files.
func LoadCases(r io.Reader) ([]Case, error) {
	scanner := bufio.NewScanner(r)
	scanner.Buffer(make([]byte, 64*1024), MaxRecordBytes+2)
	var cases []Case
	lineNumber := 0
	for scanner.Scan() {
		lineNumber++
		// A Reader may return bytes and an error together. Scanner can expose a
		// partial final line; preserve the I/O cause before attempting JSON parsing.
		if err := scanner.Err(); err != nil {
			return nil, fmt.Errorf("reading near line %d: %w", lineNumber, err)
		}
		line := scanner.Bytes()
		if len(line) > MaxRecordBytes {
			return nil, fmt.Errorf("line %d exceeds 1 MiB", lineNumber)
		}
		if !utf8.Valid(line) {
			return nil, fmt.Errorf("line %d is not valid UTF-8", lineNumber)
		}
		if lineNumber == 1 {
			line = bytes.TrimPrefix(line, []byte{0xef, 0xbb, 0xbf})
		}
		if len(bytes.TrimSpace(line)) == 0 {
			continue
		}
		c, err := parseCase(line)
		if err != nil {
			return nil, fmt.Errorf("line %d: %w", lineNumber, err)
		}
		cases = append(cases, c)
	}
	if err := scanner.Err(); err != nil {
		return nil, fmt.Errorf("reading line %d (maximum 1 MiB per record): %w", lineNumber+1, err)
	}
	if err := validateCases(cases); err != nil {
		return nil, err
	}
	return cases, nil
}

func parseCase(line []byte) (Case, error) {
	// A map would lose duplicate keys. Check decoded token names before mapping.
	decoder := json.NewDecoder(bytes.NewReader(line))
	decoder.UseNumber()
	if err := checkJSONKeys(decoder, "$"); err != nil {
		return Case{}, err
	}
	if _, err := decoder.Token(); err != io.EOF {
		if err != nil {
			return Case{}, fmt.Errorf("after JSON value: %w", err)
		}
		return Case{}, errors.New("expected exactly one JSON object")
	}
	if err := checkSurrogatePairs(line); err != nil {
		return Case{}, err
	}
	decoder = json.NewDecoder(bytes.NewReader(line))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return Case{}, err
	}
	if err := contracts.ValidateCase(value); err != nil {
		return Case{}, err
	}

	// Schema has established types and required fields. Exact map lookups avoid
	// encoding/json's case-insensitive struct field matching.
	object := value.(map[string]any)
	c := Case{
		caseID: object["case_id"].(string), taskID: object["task_id"].(string),
		split: object["split"].(string), conditionID: object["condition_id"].(string),
		currentRequest: object["current_request"].(string),
	}
	for _, item := range object["history"].([]any) {
		message := item.(map[string]any)
		c.history = append(c.history, Message{Role: message["role"].(string), Content: message["content"].(string)})
	}
	if err := checkNonblankText(c); err != nil {
		return Case{}, err
	}
	// Scanner reuses its buffer: every returned case must own its bytes.
	c.raw = bytes.Clone(line)
	return c, nil
}

// The token pass has already validated JSON syntax, so each Unicode escape has
// four hex digits. encoding/json silently replaces an unpaired surrogate with
// U+FFFD, which would change a case ID or query at the retrieval boundary.
func checkSurrogatePairs(line []byte) error {
	for i := 0; i < len(line); {
		offset := bytes.IndexByte(line[i:], '\\')
		if offset < 0 {
			break
		}
		start := i + offset
		i = start + 2
		if line[start+1] != 'u' {
			continue
		}
		first, _ := strconv.ParseUint(string(line[i:i+4]), 16, 16)
		i += 4
		if !utf16.IsSurrogate(rune(first)) {
			continue
		}
		if bytes.HasPrefix(line[i:], []byte("\\u")) {
			second, _ := strconv.ParseUint(string(line[i+2:i+6]), 16, 16)
			if utf16.DecodeRune(rune(first), rune(second)) != utf8.RuneError {
				i += 6
				continue
			}
		}
		return fmt.Errorf("unpaired UTF-16 surrogate at byte %d", start+1)
	}
	return nil
}

// checkJSONKeys consumes one complete JSON value, rejecting duplicate object
// keys at every depth, including keys written with equivalent escape sequences.
func checkJSONKeys(decoder *json.Decoder, path string) error {
	token, err := decoder.Token()
	if err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	delim, container := token.(json.Delim)
	if !container {
		return nil
	}
	switch delim {
	case '{':
		seen := make(map[string]struct{})
		for decoder.More() {
			keyToken, err := decoder.Token()
			if err != nil {
				return fmt.Errorf("%s: %w", path, err)
			}
			key, ok := keyToken.(string)
			if !ok {
				return fmt.Errorf("%s: expected object key", path)
			}
			keyPath := fmt.Sprintf("%s[%q]", path, key)
			if _, exists := seen[key]; exists {
				return fmt.Errorf("%s: duplicate object key", keyPath)
			}
			seen[key] = struct{}{}
			if err := checkJSONKeys(decoder, keyPath); err != nil {
				return err
			}
		}
	case '[':
		for i := 0; decoder.More(); i++ {
			if err := checkJSONKeys(decoder, fmt.Sprintf("%s[%d]", path, i)); err != nil {
				return err
			}
		}
	default:
		return fmt.Errorf("%s: unexpected closing delimiter", path)
	}
	if _, err := decoder.Token(); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	return nil
}

func checkNonblankText(c Case) error {
	for _, field := range []struct{ name, value string }{
		{"case_id", c.caseID}, {"task_id", c.taskID},
		{"condition_id", c.conditionID}, {"current_request", c.currentRequest},
	} {
		if strings.TrimSpace(field.value) == "" {
			return fmt.Errorf("%s must not be blank", field.name)
		}
	}
	for i, message := range c.history {
		if strings.TrimSpace(message.Content) == "" {
			return fmt.Errorf("history[%d].content must not be blank", i)
		}
	}
	return nil
}

func validateCases(cases []Case) error {
	if len(cases) == 0 {
		return errors.New("input contains no cases")
	}
	ids := make(map[string]struct{})
	splits := make(map[string]string)
	for i, c := range cases {
		if len(c.raw) == 0 {
			return fmt.Errorf("case %d is uninitialized; use LoadCases", i)
		}
		if _, exists := ids[c.caseID]; exists {
			return fmt.Errorf("duplicate case_id %q", c.caseID)
		}
		ids[c.caseID] = struct{}{}
		if previous, ok := splits[c.taskID]; ok && previous != c.split {
			return fmt.Errorf("task_id %q appears in both dev and test", c.taskID)
		}
		splits[c.taskID] = c.split
	}
	return nil
}

// Package contracts embeds and executes the shared input contract.
package contracts

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"fmt"
	"sync"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

//go:embed case.schema.json
var caseSchemaJSON []byte

var compiledCaseSchema = sync.OnceValues(func() (*jsonschema.Schema, error) {
	var document any
	decoder := json.NewDecoder(bytes.NewReader(caseSchemaJSON))
	decoder.UseNumber()
	if err := decoder.Decode(&document); err != nil {
		return nil, fmt.Errorf("decode embedded case schema: %w", err)
	}
	const resource = "https://ecs282.invalid/contracts/case-v1.schema.json"
	compiler := jsonschema.NewCompiler()
	if err := compiler.AddResource(resource, document); err != nil {
		return nil, err
	}
	// All references resolve inside the embedded resource; never fetch a schema.
	compiler.UseLoader(nil)
	return compiler.Compile(resource)
})

// ValidateCase validates JSON values decoded using json.Number.
// It does not enforce file limits, whitespace-only strings or cross-case rules.
func ValidateCase(value any) error {
	schema, err := compiledCaseSchema()
	if err != nil {
		return fmt.Errorf("compile embedded case schema: %w", err)
	}
	return schema.Validate(value)
}

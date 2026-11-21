package runner

import (
	"context"
	"errors"
)

type MockRetriever struct {
	FailOnCall int
	calls      int
}

func (m *MockRetriever) Name() string    { return "mock" }
func (m *MockRetriever) Simulated() bool { return true }

const MockVersion = "fixed-demo-v1"

func (m *MockRetriever) Retrieve(ctx context.Context, _ string, topK int) ([]string, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if topK <= 0 {
		return nil, errors.New("top K must be positive")
	}
	m.calls++
	if m.FailOnCall > 0 && m.calls == m.FailOnCall {
		return nil, errors.New("simulated retrieval failure")
	}
	ids := []string{"demo/alpha", "demo/beta", "demo/gamma"}
	if topK < len(ids) {
		ids = ids[:topK]
	}
	return ids, nil
}

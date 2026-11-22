package main

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

func TestIdentifyBM25UsesActualCandidateAndTokenizerBytes(t *testing.T) {
	dir := t.TempDir()
	candidates := filepath.Join(dir, "candidates.jsonl")
	for _, name := range []string{candidates, filepath.Join(dir, "tokenizer.json"), filepath.Join(dir, "model.safetensors")} {
		if err := os.WriteFile(name, []byte("abc"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	id, err := identifyRetrieval(context.Background(), dir, candidates, dir)
	if err != nil {
		t.Fatal(err)
	}
	const hash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
	if id.CandidatesSHA256 != hash || len(id.TokenizerSHA256) != 1 || id.TokenizerSHA256["tokenizer.json"] != hash || id.RetrievalRevision != "" {
		t.Fatalf("incorrect identity: %+v", id)
	}
}

package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"github.com/eyesofish/ecs282-skill-routing/internal/runner"
)

type retrievalIdentity struct {
	CandidatesSHA256  string            `json:"candidates_sha256"`
	TokenizerSHA256   map[string]string `json:"tokenizer_files_sha256"`
	RetrievalRevision string            `json:"retrieval_revision,omitempty"`
	RetrievalDirty    *bool             `json:"retrieval_code_dirty,omitempty"`
}

// B validates the entire manifest and vector matrix while opening its index.
// Use the manifest's execution settings so query encoding matches the passages.
func readDenseCache(dir string) (*runner.DenseCache, error) {
	raw, err := readInput(filepath.Join(dir, "manifest.json"))
	if err != nil {
		return nil, err
	}
	var manifest struct {
		Schema  int `json:"schema"`
		Encoder struct {
			Device    string `json:"device"`
			Threads   int    `json:"torch_num_threads"`
			BatchSize int    `json:"batch_size"`
		} `json:"encoder"`
	}
	if err := json.Unmarshal(raw, &manifest); err != nil {
		return nil, fmt.Errorf("dense cache manifest: %w", err)
	}
	enc := manifest.Encoder
	if manifest.Schema != 2 || strings.TrimSpace(enc.Device) == "" || enc.Threads <= 0 || enc.BatchSize <= 0 {
		return nil, errors.New("invalid dense cache schema or encoder execution settings")
	}
	return &runner.DenseCache{Dir: dir, ManifestSHA256: digestOf(raw), Device: enc.Device,
		Threads: enc.Threads, BatchSize: enc.BatchSize}, nil
}

func fileSHA256(path string) (string, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer file.Close()
	hash := sha256.New()
	if _, err := io.Copy(hash, file); err != nil {
		return "", err
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}

// Record the bytes supplied to B, including local changes to tokenizer files.
func identifyRetrieval(ctx context.Context, repo, candidates, modelDir string) (retrievalIdentity, error) {
	var id retrievalIdentity
	var err error
	if id.CandidatesSHA256, err = fileSHA256(candidates); err != nil {
		return id, fmt.Errorf("identify candidates: %w", err)
	}
	if info, err := os.Stat(modelDir); err != nil {
		return id, err
	} else if !info.IsDir() {
		return id, fmt.Errorf("tokenizer path is not a directory: %s", modelDir)
	}
	id.TokenizerSHA256 = make(map[string]string)
	for _, name := range []string{"config.json", "tokenizer_config.json", "tokenizer.json", "sentencepiece.bpe.model", "special_tokens_map.json", "added_tokens.json"} {
		digest, err := fileSHA256(filepath.Join(modelDir, name))
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return id, err
		}
		id.TokenizerSHA256[name] = digest
	}
	// Source exports can be run without Git. Only attribute a revision to an
	// actual checkout at repo, never to a surrounding workspace repository.
	if _, err := os.Stat(filepath.Join(repo, ".git")); err == nil {
		if rev, err := gitOutput(ctx, repo, "rev-parse", "--verify", "HEAD"); err == nil {
			id.RetrievalRevision = strings.TrimSpace(string(rev))
			if status, err := gitOutput(ctx, repo, "status", "--porcelain", "--", "skill_retrieval"); err == nil {
				dirty := len(status) != 0
				id.RetrievalDirty = &dirty
			}
		}
	}
	return id, ctx.Err()
}

func gitOutput(ctx context.Context, repo string, args ...string) ([]byte, error) {
	cmd := exec.CommandContext(ctx, "git", append([]string{"-C", repo}, args...)...)
	runner.ExcludeDeepSeekKey(cmd)
	return cmd.Output()
}

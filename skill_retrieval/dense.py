import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

import numpy as np

from .core import Retriever, TEXT_SPEC, adapt_records, document, ranked


MODEL = "intfloat/multilingual-e5-base"


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(value):
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for chunk in encoder.iterencode(value):
        digest.update(chunk.encode("utf-8"))
    return digest.hexdigest()


def model_files_hash(model_dir):
    root = Path(model_dir)
    files = sorted(p for p in root.rglob("*") if p.is_file()
                   and ".cache" not in p.relative_to(root).parts)
    if not files:
        raise ValueError("local model directory is empty")
    return fingerprint([(str(p.relative_to(root)), file_hash(p)) for p in files])


def local_tokenizer(model_dir):
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(model_dir), local_files_only=True)
    tokenizer.truncation_side = "right"
    tokenizer.padding_side = "right"
    return tokenizer


class E5Encoder:
    def __init__(self, model_dir, revision, batch_size=32, device="cpu", tokenizer=None):
        if not isinstance(revision, str) or not re.fullmatch(r"[a-fA-F0-9]{40}", revision):
            raise ValueError("revision must be the immutable 40-character model commit")
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be positive")
        import torch
        import transformers
        from transformers import AutoModel
        self.torch = torch
        self.batch_size = batch_size
        self.tokenizer = tokenizer or local_tokenizer(model_dir)
        self.tokenizer.truncation_side = "right"
        self.tokenizer.padding_side = "right"
        self.model = AutoModel.from_pretrained(str(model_dir), local_files_only=True).to(device)
        self.model.eval()
        self.device = device
        self.dimension = self.model.config.hidden_size
        self.signature = {
            "model": MODEL, "revision": revision.lower(),
            "model_files": model_files_hash(model_dir),
            "pooling": "attention-masked-mean", "normalize": True,
            "dtype": "float32-le", "passage_budget": 512, "query_budget": 256,
            "prefixes": ["query: ", "passage: "], "truncation_side": "right",
            "batch_size": batch_size, "device": str(device),
            "torch": torch.__version__, "transformers": transformers.__version__,
            "text_spec": TEXT_SPEC,
            "torch_num_threads": torch.get_num_threads(),
        }

    def _encode(self, inputs):
        torch = self.torch
        inputs = {k: v.to(self.device) for k, v in inputs.items()}
        with torch.inference_mode():
            hidden = self.model(**inputs).last_hidden_state
            mask = inputs["attention_mask"].unsqueeze(-1)
            pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
            normalized = torch.nn.functional.normalize(pooled.float(), p=2, dim=1)
        return normalized.cpu().numpy().astype("<f4", copy=False)

    def encode_passages(self, texts):
        chunks = []
        for start in range(0, len(texts), self.batch_size):
            inputs = self.tokenizer(["passage: " + text for text in texts[start:start + self.batch_size]],
                                    padding=True, truncation=True, max_length=512,
                                    return_tensors="pt")
            chunks.append(self._encode(inputs))
        return np.concatenate(chunks) if chunks else np.empty((0, self.dimension), dtype="<f4")

    def encode_query(self, prepared):
        inputs = self.tokenizer.pad({"input_ids": [prepared.input_ids],
                                     "attention_mask": [[1] * len(prepared.input_ids)]},
                                    padding=True, return_tensors="pt")
        return self._encode(inputs)[0]


class CacheError(ValueError):
    pass


def expected_manifest(records, encoder):
    return {"schema": 2, "dataset_sha256": fingerprint(records),
            "ids_sha256": fingerprint([r["skill_id"] for r in records]), "text_spec": TEXT_SPEC,
            "encoder": encoder.signature, "rows": len(records),
            "dimension": encoder.dimension, "dtype": "<f4",
            "batch_order": "stable-document-character-length; scatter-to-original-row"}


def validate_vectors(vectors, shape):
    vectors = np.asarray(vectors, dtype="<f4")
    if vectors.shape != shape or not np.isfinite(vectors).all():
        raise ValueError("encoder returned invalid vector shape or non-finite values")
    if len(vectors) and not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-4):
        raise ValueError("encoder must return L2-normalized vectors")
    return vectors


def build_cache(records, encoder, cache_dir, force=False, progress=None):
    records = adapt_records(records)
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    if not force and ((root / "manifest.json").exists() or (root / "vectors.f32").exists()):
        load_cache(records, encoder, root)
        return dict(json.loads((root / "manifest.json").read_text()), reused=True)
    manifest = expected_manifest(records, encoder)
    encoding_seconds = 0.0
    binary_temp = manifest_temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
            binary_temp = Path(stream.name)
            stream.truncate(len(records) * encoder.dimension * 4)
        matrix = (np.memmap(binary_temp, dtype="<f4", mode="r+", shape=(len(records), encoder.dimension))
                  if records else None)
        order = sorted(range(len(records)), key=lambda i: len(document(records[i])))
        try:
            for start in range(0, len(records), encoder.batch_size):
                positions = order[start:start + encoder.batch_size]
                batch = [records[i] for i in positions]
                started = time.perf_counter()
                vectors = validate_vectors(encoder.encode_passages([document(r) for r in batch]),
                                           (len(batch), encoder.dimension))
                encoding_seconds += time.perf_counter() - started
                matrix[positions] = vectors
                if progress:
                    progress(min(start + len(batch), len(records)), len(records), encoding_seconds)
            if matrix is not None:
                matrix.flush()
        finally:
            del matrix
        manifest["matrix_sha256"] = file_hash(binary_temp)
        manifest["skill_encoding_s"] = encoding_seconds
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as stream:
            manifest_temp = Path(stream.name)
            json.dump(manifest, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(binary_temp, root / "vectors.f32")
        os.replace(manifest_temp, root / "manifest.json")
    finally:
        for path in (binary_temp, manifest_temp):
            if path is not None and path.exists():
                path.unlink()
    return dict(manifest, reused=False)


def load_cache(records, encoder, cache_dir):
    root = Path(cache_dir)
    expected = expected_manifest(records, encoder)
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or any(manifest.get(k) != v for k, v in expected.items()):
            raise CacheError("cache identity mismatch; explicitly rebuild")
        path = root / "vectors.f32"
        size = expected["rows"] * expected["dimension"] * 4
        if path.stat().st_size != size or file_hash(path) != manifest.get("matrix_sha256"):
            raise CacheError("cache matrix is incomplete or corrupt; explicitly rebuild")
        shape = (expected["rows"], expected["dimension"])
        if not shape[0]:
            return np.empty(shape, dtype="<f4")
        return np.memmap(path, dtype="<f4", mode="r", shape=shape)
    except (OSError, json.JSONDecodeError) as exc:
        raise CacheError("cache missing or unreadable; explicitly build/rebuild") from exc


class Dense(Retriever):
    def __init__(self, records, policy, encoder, cache_dir):
        self.records = adapt_records(records)
        self.policy, self.encoder = policy, encoder
        if getattr(encoder, "tokenizer", policy.tokenizer) is not policy.tokenizer:
            raise ValueError("dense encoder and query policy must share a tokenizer")
        self.vectors = load_cache(self.records, encoder, cache_dir)
        self.last_query_info = None

    def _retrieve(self, prepared, top_k):
        if not self.records:
            return []
        query = validate_vectors(np.asarray(self.encoder.encode_query(prepared))[None, :],
                                 (1, self.encoder.dimension))[0]
        scores = self.vectors @ query
        # Stable sort preserves corpus order for equal scores, including negative ones.
        positions = np.argsort(-scores, kind="stable")[:top_k]
        return ranked(self.records, {int(i): float(scores[i]) for i in positions}, top_k)

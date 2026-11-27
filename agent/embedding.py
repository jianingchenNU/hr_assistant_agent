"""Dense embedding channel for policy retrieval.

The Embedder protocol is all rag.py depends on. FastEmbedEmbedder is the
real implementation (ONNX via fastembed, no torch); tests use a
deterministic fake and never download a model or touch the network.

Supply chain, all pinned here:
  - EMBED_MODEL_NAME is the model fastembed knows; its weights are a
    quantized ONNX conversion published by Qdrant (EMBED_MODEL_REPO), not
    by BAAI, pinned to one git revision (EMBED_MODEL_REVISION).
  - The ONNX file's sha256 (from the Hugging Face API for that revision) is
    checked after download and again every time the model is loaded.
  - Nothing is downloaded at runtime. `python -m agent.rag --download-model`
    is the only code path that touches the network; everything else loads
    from _run_data/models/ and fails with a clear message if it is missing.
  - fastembed runs ONNX graphs only; it has no trust_remote_code option and
    the pinned repo contains no Python files.
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
from pathlib import Path
from typing import Protocol

EMBED_MODEL_NAME = "BAAI/bge-small-en-v1.5"
EMBED_MODEL_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
EMBED_MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
EMBED_MODEL_FILE = "model_optimized.onnx"
EMBED_MODEL_FILE_SHA256 = "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431"

# BAAI/bge-small-en-v1.5 model card, "query instruction for retrieval":
# prepended to queries only, never to passages. Used exactly as published.
EMBED_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

MODEL_CACHE_DIR = Path(__file__).resolve().parent.parent / "_run_data" / "models"

INSTALL_HINT = 'pip install -e ".[dense]"'
DOWNLOAD_HINT = "python -m agent.rag --download-model"


class Embedder(Protocol):
    model_name: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class DenseUnavailableError(RuntimeError):
    """The dense channel was requested but its dependency or model is missing."""


def normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def model_dir(cache_dir: Path = MODEL_CACHE_DIR) -> Path:
    """Where huggingface_hub puts the pinned revision (its standard cache layout)."""
    return cache_dir / ("models--" + EMBED_MODEL_REPO.replace("/", "--")) / "snapshots" / EMBED_MODEL_REVISION


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify_model_files(cache_dir: Path = MODEL_CACHE_DIR) -> Path:
    path = model_dir(cache_dir)
    model_file = path / EMBED_MODEL_FILE
    if not model_file.exists():
        raise DenseUnavailableError(
            f"Embedding model {EMBED_MODEL_REPO}@{EMBED_MODEL_REVISION[:8]} is not downloaded "
            f"(expected {model_file}). Run: {DOWNLOAD_HINT}"
        )
    actual = _sha256(model_file)
    if actual != EMBED_MODEL_FILE_SHA256:
        raise DenseUnavailableError(
            f"{model_file} has sha256 {actual}, expected {EMBED_MODEL_FILE_SHA256}. "
            f"Delete {path} and run: {DOWNLOAD_HINT}"
        )
    return path


def ensure_dense_available(cache_dir: Path = MODEL_CACHE_DIR) -> None:
    """Fail fast (at startup) instead of silently falling back to tfidf."""
    if importlib.util.find_spec("fastembed") is None:
        raise DenseUnavailableError(
            "The dense retrieval channel needs the optional 'dense' dependency, which is not installed. "
            f"Run: {INSTALL_HINT}  then: {DOWNLOAD_HINT}  (or set POLICY_RETRIEVER=tfidf)"
        )
    verify_model_files(cache_dir)


def download_model(cache_dir: Path = MODEL_CACHE_DIR) -> Path:
    """The only network path: fetch the pinned revision, then verify it."""
    from huggingface_hub import snapshot_download

    snapshot_download(repo_id=EMBED_MODEL_REPO, revision=EMBED_MODEL_REVISION, cache_dir=str(cache_dir))
    return verify_model_files(cache_dir)


class FastEmbedEmbedder:
    """Lazy: constructing it is free; the model is loaded (and its hash
    checked) on the first embed call, from local files only."""

    def __init__(self, cache_dir: Path = MODEL_CACHE_DIR) -> None:
        self.model_name = EMBED_MODEL_NAME
        self.revision = EMBED_MODEL_REVISION
        self._cache_dir = cache_dir
        self._model = None

    def _load(self):
        if self._model is None:
            ensure_dense_available(self._cache_dir)
            from fastembed import TextEmbedding

            self._model = TextEmbedding(
                model_name=EMBED_MODEL_NAME,
                cache_dir=str(self._cache_dir),
                specific_model_path=str(model_dir(self._cache_dir)),
                local_files_only=True,
            )
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [normalize([float(x) for x in v]) for v in self._load().embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        # fastembed's query_embed adds no prefix for this model, so add the card's.
        (vec,) = self._load().embed([EMBED_QUERY_PREFIX + text])
        return normalize([float(x) for x in vec])

"""agent/embedding.py and POLICY_RETRIEVER startup checks. No model is
downloaded and no network is used: the fastembed model object is replaced by
a fake, and the download function is made to fail if it is ever reached."""

from __future__ import annotations

import pytest

from agent import config as config_module
from agent import embedding


class _FakeTextEmbedding:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts):
        self.calls.append(list(texts))
        for _ in texts:
            yield [3.0, 4.0]  # normalized -> [0.6, 0.8]


def _embedder_with_fake_model() -> tuple[embedding.FastEmbedEmbedder, _FakeTextEmbedding]:
    emb = embedding.FastEmbedEmbedder()
    fake = _FakeTextEmbedding()
    emb._model = fake  # bypass the real model load
    return emb, fake


def test_query_prefix_is_exactly_the_model_card_instruction() -> None:
    assert embedding.EMBED_QUERY_PREFIX == "Represent this sentence for searching relevant passages: "


def test_prefix_is_added_to_queries_only() -> None:
    emb, fake = _embedder_with_fake_model()
    emb.embed_documents(["Alcohol is not reimbursed."])
    emb.embed_query("Can I expense a drink?")
    assert fake.calls == [
        ["Alcohol is not reimbursed."],
        ["Represent this sentence for searching relevant passages: Can I expense a drink?"],
    ]


def test_outputs_are_normalized() -> None:
    emb, _ = _embedder_with_fake_model()
    assert emb.embed_query("x") == pytest.approx([0.6, 0.8])
    assert emb.embed_documents(["a", "b"]) == [pytest.approx([0.6, 0.8])] * 2


def test_construction_is_lazy(tmp_path) -> None:
    emb = embedding.FastEmbedEmbedder(cache_dir=tmp_path)  # empty cache: would fail if it loaded
    assert emb._model is None
    assert emb.model_name == "BAAI/bge-small-en-v1.5"
    assert emb.revision == embedding.EMBED_MODEL_REVISION


def test_missing_model_fails_with_download_hint_and_never_downloads(tmp_path, monkeypatch) -> None:
    import huggingface_hub

    monkeypatch.setattr(
        huggingface_hub, "snapshot_download", lambda *a, **k: pytest.fail("runtime path must never download")
    )
    emb = embedding.FastEmbedEmbedder(cache_dir=tmp_path)
    with pytest.raises(embedding.DenseUnavailableError, match="python -m agent.rag --download-model"):
        emb.embed_query("x")


def test_tampered_model_file_is_rejected(tmp_path) -> None:
    d = embedding.model_dir(tmp_path)
    d.mkdir(parents=True)
    (d / embedding.EMBED_MODEL_FILE).write_bytes(b"not the pinned model")
    with pytest.raises(embedding.DenseUnavailableError, match="expected " + embedding.EMBED_MODEL_FILE_SHA256):
        embedding.verify_model_files(tmp_path)


def test_model_dir_is_the_pinned_revision(tmp_path) -> None:
    d = embedding.model_dir(tmp_path)
    assert d.name == embedding.EMBED_MODEL_REVISION
    assert "models--Qdrant--bge-small-en-v1.5-onnx-Q" in d.parts


def test_missing_dependency_message(monkeypatch) -> None:
    monkeypatch.setattr(embedding.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(embedding.DenseUnavailableError, match=r'pip install -e "\.\[dense\]"'):
        embedding.ensure_dense_available()


# --- POLICY_RETRIEVER at startup (agent/config.py) --------------------------------


@pytest.fixture
def base_env(monkeypatch):
    monkeypatch.setenv("MCP_PYTHON", "python")
    monkeypatch.setenv("MCP_SERVER_CWD", ".")


def test_hybrid_without_dependency_fails_at_startup(base_env, monkeypatch) -> None:
    monkeypatch.setenv("POLICY_RETRIEVER", "hybrid")
    monkeypatch.setattr(embedding.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(RuntimeError, match=r'POLICY_RETRIEVER=hybrid: .*pip install -e "\.\[dense\]"'):
        config_module.load_config()


def test_dense_without_model_fails_at_startup(base_env, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("POLICY_RETRIEVER", "dense")
    monkeypatch.setattr(embedding, "MODEL_CACHE_DIR", tmp_path)
    monkeypatch.setattr(
        embedding, "ensure_dense_available", lambda cache_dir=tmp_path: embedding.verify_model_files(tmp_path)
    )
    with pytest.raises(RuntimeError, match="--download-model"):
        config_module.load_config()


def test_tfidf_needs_no_dense_dependency(base_env, monkeypatch) -> None:
    monkeypatch.setenv("POLICY_RETRIEVER", "tfidf")
    monkeypatch.setattr(embedding, "ensure_dense_available", lambda *a, **k: pytest.fail("must not be checked"))
    assert config_module.load_config().policy_retriever == "tfidf"


def test_invalid_retriever_value_fails_at_startup(base_env, monkeypatch) -> None:
    monkeypatch.setenv("POLICY_RETRIEVER", "bm25")
    with pytest.raises(RuntimeError, match="POLICY_RETRIEVER must be one of"):
        config_module.load_config()


def test_default_is_hybrid(base_env, monkeypatch) -> None:
    monkeypatch.delenv("POLICY_RETRIEVER", raising=False)
    monkeypatch.setattr(embedding, "ensure_dense_available", lambda *a, **k: None)
    assert config_module.load_config().policy_retriever == "hybrid"

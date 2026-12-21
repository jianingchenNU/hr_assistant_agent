"""agent/rag.py hybrid retrieval: RRF, the soft coverage signal, per-channel
scores, model-aware index fingerprint, and tfidf mode unchanged.

Uses a deterministic fake embedder: no model download, no network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import rag

SNAPSHOT = Path(__file__).parent / "data" / "tfidf_payload_snapshot.json"

# Concept dimensions for the fake embedder: words mapping to the same concept
# get similar vectors even when they share no characters (the paraphrase case).
_CONCEPTS = {
    "baby": 0, "parental": 0, "child": 0,
    "drink": 1, "alcohol": 1,
    "request": 2, "advance": 2, "ahead": 2,
}


class FakeEmbedder:
    def __init__(self, model_name: str = "fake/concepts-v1") -> None:
        self.model_name = model_name
        self.queries: list[str] = []
        self.documents: list[str] = []

    def _vec(self, text: str) -> list[float]:
        v = [0.0, 0.0, 0.0, 0.05]  # small bias so no vector is all zeros
        for word in text.lower().replace(".", " ").split():
            if word in _CONCEPTS:
                v[_CONCEPTS[word]] += 1.0
        return v

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.documents.extend(texts)
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        return self._vec(text)


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    policies = tmp_path / "policies"
    policies.mkdir()
    (policies / "leave.md").write_text(
        "# Leave\n\n## 1. Parental Leave\nParental leave lasts twelve weeks after a child arrives.\n", encoding="utf-8"
    )
    (policies / "timeoff.md").write_text(
        "# Time Off\n\n## 1. Requesting Time Off\nRequest time off two weeks in advance.\n", encoding="utf-8"
    )
    (policies / "travel.md").write_text(
        "# Travel\n\n## 1. Travel\nAlcohol is not reimbursed on business travel.\n", encoding="utf-8"
    )
    return policies


def _index(policies: Path, mode: str, embedder=None) -> rag.Index:
    index = rag.build_index(rag.load_corpus(policies), embedder=embedder or FakeEmbedder())
    index.retriever = mode
    return index


# --- RRF ------------------------------------------------------------------------


def test_rrf_math_on_hand_built_ranking() -> None:
    fused = rag.rrf_fuse([[0, 1, 2], [2, 0]])
    scores = dict(fused)
    assert scores[0] == pytest.approx(1 / 61 + 1 / 62)
    assert scores[1] == pytest.approx(1 / 62)
    assert scores[2] == pytest.approx(1 / 63 + 1 / 61)
    assert [i for i, _ in fused] == [0, 2, 1]


def test_rrf_chunk_in_one_channel_only_still_appears() -> None:
    fused = dict(rag.rrf_fuse([[0], [5]]))
    assert set(fused) == {0, 5}
    assert fused[5] == pytest.approx(1 / 61)


def test_rrf_ties_are_deterministic() -> None:
    # 3 and 1 both appear once at rank 1: equal score, equal best rank -> lower index first.
    assert [i for i, _ in rag.rrf_fuse([[3], [1]])] == [1, 3]


def test_hybrid_returns_a_chunk_only_the_dense_channel_found(corpus: Path) -> None:
    """'drink' shares no word with the travel section, so TF-IDF scores it 0
    and never ranks it; the dense channel does, and it must survive fusion."""
    index = _index(corpus, "hybrid")
    res = rag.search("can I expense a drink", index, dense_min_score=0.5)
    assert res.coverage == "found"
    top = res.results[0]
    assert top.citation() == "travel.md § 1. Travel"
    assert top.scores["tfidf"] is None  # TF-IDF did not return it
    assert top.scores["dense"] == pytest.approx(round(top.scores["dense"], 3))
    assert top.scores["rrf"] == pytest.approx(round(1 / 61, 4))


# --- soft coverage signal -------------------------------------------------------


def test_weak_still_returns_top_k(corpus) -> None:
    """Dense top-1 below the threshold -> "weak", but the results are still
    returned (this used to be a hard "none" that hid them)."""
    res = rag.search("request time off", _index(corpus, "hybrid"), dense_min_score=1.01)
    assert res.coverage == "weak"
    assert res.no_coverage is False
    assert [r.citation() for r in res.results][0] == "timeoff.md § 1. Requesting Time Off"
    assert len(res.results) == len(rag.load_corpus(corpus))  # all 3 chunks, i.e. min(k, chunks)


def test_found_when_dense_top1_clears_the_threshold(corpus) -> None:
    res = rag.search("baby", _index(corpus, "hybrid"), dense_min_score=0.5)
    assert res.coverage == "found"


def test_weak_even_when_tfidf_has_nothing(corpus) -> None:
    # No shared word (TF-IDF scores 0 everywhere) and dense below threshold:
    # still "weak", never "none", because the dense channel did return chunks.
    res = rag.search("zzqx wqvy", _index(corpus, "hybrid"), dense_min_score=0.99)
    assert res.coverage == "weak"
    assert res.results


def test_none_only_when_no_channel_returns_anything(tmp_path) -> None:
    policies = tmp_path / "policies"
    policies.mkdir()  # empty corpus: no chunks, so neither channel returns anything
    index = rag.build_index(rag.load_corpus(policies), embedder=FakeEmbedder())
    index.retriever = "hybrid"
    res = rag.search("anything", index)
    assert res.coverage == "none" and res.results == []
    payload = rag.search_policies_tool_result("anything", index)
    assert payload["coverage"] == "none" and payload["results"] == []


def test_dense_mode_is_soft_too(corpus) -> None:
    res = rag.search("request time off", _index(corpus, "dense"), dense_min_score=1.01)
    assert res.coverage == "weak" and res.results


def test_weak_payload_instruction(corpus) -> None:
    import agent.rag as r

    index = _index(corpus, "hybrid")
    original = r.DENSE_MIN_SCORE
    try:
        r.DENSE_MIN_SCORE = 1.01  # force weak through the module constant the tool reads
        payload = rag.search_policies_tool_result("request time off", index)
    finally:
        r.DENSE_MIN_SCORE = original
    assert payload["coverage"] == "weak"
    assert payload["results"]
    assert payload["instruction"] == (
        "These passages scored low and may not answer the question. Judge whether they actually "
        "answer it; before saying the handbook does not cover the topic, confirm with grep_policies "
        "on the key concept."
    )


def test_found_payload_keeps_the_old_instruction(corpus) -> None:
    payload = rag.search_policies_tool_result("baby leave", _index(corpus, "hybrid"))
    assert payload["coverage"] == "found"
    assert payload["instruction"].startswith("Answer only using these passages.")


def test_threshold_and_states() -> None:
    assert rag.DENSE_MIN_SCORE == 0.629
    assert rag.DEFAULT_RETRIEVER == "hybrid"
    assert rag.COVERAGE_STATES == ("found", "weak", "none")
    assert not hasattr(rag, "NO_COVERAGE_RULES")  # the hard gate is gone


# --- payload shape --------------------------------------------------------------


def test_hybrid_payload_has_per_channel_scores(corpus) -> None:
    payload = rag.search_policies_tool_result("baby leave", _index(corpus, "hybrid"))
    assert payload["coverage"] == "found"
    assert len(payload["results"]) <= rag.DEFAULT_TOP_K
    for r in payload["results"]:
        assert set(r) == {"doc_id", "citation", "text", "score"}
        assert set(r["score"]) == {"rrf", "tfidf", "dense"}
        assert r["score"]["rrf"] is not None


def test_dense_mode_payload(corpus) -> None:
    payload = rag.search_policies_tool_result("baby", _index(corpus, "dense"))
    assert payload["results"][0]["citation"] == "leave.md § 1. Parental Leave"
    assert payload["results"][0]["score"]["rrf"] is None
    assert payload["results"][0]["score"]["tfidf"] is None


def test_queries_and_documents_are_embedded_separately(corpus) -> None:
    emb = FakeEmbedder()
    index = _index(corpus, "hybrid", emb)
    rag.search("baby", index)
    assert emb.queries == ["baby"]  # the real embedder adds the prefix itself (see test_embedding.py)
    assert len(emb.documents) == len(index.chunks)


# --- POLICY_RETRIEVER=tfidf reproduces the pre-change results exactly -----------


def test_tfidf_mode_reproduces_pre_change_payloads_exactly() -> None:
    """tests/data/tfidf_payload_snapshot.json was captured from the TF-IDF-only
    code before this change, for every retrieval-eval query."""
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["payloads"]
    index = rag.build_index(rag.load_corpus())  # retriever defaults to "tfidf"
    assert index.retriever == "tfidf"
    for query, old in snapshot.items():
        new = rag.search_policies_tool_result(query, index)
        assert new["coverage"] == old["coverage"], query
        assert new["instruction"] == old["instruction"], query
        assert len(new["results"]) == len(old["results"]), query
        for n, o in zip(new["results"], old["results"]):
            assert (n["doc_id"], n["citation"], n["text"]) == (o["doc_id"], o["citation"], o["text"]), query
            assert n["score"] == {"rrf": None, "tfidf": o["score"], "dense": None}, query


def test_tfidf_mode_needs_no_embedder() -> None:
    index = rag.build_index(rag.load_corpus())
    assert index.dense_vectors is None and index.embedder is None
    rag.search("PTO days", index)  # must not raise


def test_hybrid_without_dense_vectors_fails_loudly() -> None:
    index = rag.build_index(rag.load_corpus())
    index.retriever = "hybrid"
    with pytest.raises(rag.embedding.DenseUnavailableError):
        rag.search("PTO days", index)


# --- index fingerprint covers the embedding model --------------------------------


def test_changing_the_model_name_triggers_a_rebuild(corpus, capsys) -> None:
    index_path = corpus.parent / "_run_data" / "policy_index.json"
    rag.load_or_build_index(corpus, index_path, embedder=FakeEmbedder("fake/model-a"))
    capsys.readouterr()

    rag.load_or_build_index(corpus, index_path, embedder=FakeEmbedder("fake/model-a"))
    assert "rebuilding" not in capsys.readouterr().err  # same model: reused

    index = rag.load_or_build_index(corpus, index_path, embedder=FakeEmbedder("fake/model-b"))
    err = capsys.readouterr().err
    assert "[rag] embedding model changed (fake/model-a -> fake/model-b), rebuilding index" in err
    assert index.embed_model == "fake/model-b"
    assert json.loads(index_path.read_text(encoding="utf-8"))["embed_model"] == "fake/model-b"


def test_revision_is_part_of_the_embedder_id() -> None:
    emb = FakeEmbedder("fake/m")
    assert rag.embedder_id(emb) == "fake/m"
    emb.revision = "abc123"
    assert rag.embedder_id(emb) == "fake/m@abc123"
    assert rag.index_fingerprint(rag.POLICIES_DIR, "fake/m") != rag.index_fingerprint(rag.POLICIES_DIR, "fake/m@abc123")


def test_switching_tfidf_to_dense_rebuilds_with_vectors(corpus, capsys) -> None:
    index_path = corpus.parent / "_run_data" / "policy_index.json"
    rag.load_or_build_index(corpus, index_path)  # tfidf-only
    capsys.readouterr()
    index = rag.load_policy_index("hybrid", corpus, index_path, embedder=FakeEmbedder())
    assert "embedding model changed (none -> fake/concepts-v1)" in capsys.readouterr().err
    assert index.retriever == "hybrid" and index.dense_vectors is not None


def test_load_policy_index_never_falls_back_to_tfidf(corpus, monkeypatch) -> None:
    def missing():
        raise rag.embedding.DenseUnavailableError("not installed")

    monkeypatch.setattr(rag.embedding, "ensure_dense_available", missing)
    with pytest.raises(rag.embedding.DenseUnavailableError):
        rag.load_policy_index("hybrid", corpus, corpus.parent / "i.json")
    with pytest.raises(ValueError, match="POLICY_RETRIEVER must be one of"):
        rag.load_policy_index("bm25", corpus, corpus.parent / "i.json")


# --- one channel first, the other as backup ----------------------------------------


def _citations(res: rag.SearchResult) -> list[str]:
    return [r.citation() for r in res.ranking]


def test_keyword_first_does_not_embed_the_query_when_keywords_match_well(corpus) -> None:
    emb = FakeEmbedder()
    res = rag.search("alcohol reimbursed travel", _index(corpus, "keyword_first", emb))
    assert _citations(res) == _citations(rag.search("alcohol reimbursed travel", _index(corpus, "tfidf")))
    assert res.coverage == "found" and res.channel_top1["dense"] is None
    assert emb.queries == []  # the point of this order: no model call for most questions


def test_keyword_first_switches_to_semantic_when_keywords_match_badly(corpus) -> None:
    """"baby" is not in the handbook; only the meaning leads to parental leave."""
    res = rag.search("baby", _index(corpus, "keyword_first"), dense_min_score=0.5)
    assert _citations(res) == _citations(rag.search("baby", _index(corpus, "dense")))
    assert res.results[0].citation() == "leave.md § 1. Parental Leave" and res.coverage == "found"


def test_semantic_first_is_dense_while_the_dense_score_is_high_enough(corpus) -> None:
    res = rag.search("baby", _index(corpus, "semantic_first"), dense_min_score=0.5)
    assert _citations(res) == _citations(rag.search("baby", _index(corpus, "dense")))
    assert res.coverage == "found" and res.channel_top1["tfidf"] is None


def test_semantic_first_switches_to_keywords_when_the_dense_score_is_low(corpus) -> None:
    res = rag.search("alcohol reimbursed", _index(corpus, "semantic_first"), dense_min_score=1.01)
    assert _citations(res) == _citations(rag.search("alcohol reimbursed", _index(corpus, "tfidf")))
    assert res.coverage == "weak" and res.results[0].scores["dense"] is None


def test_semantic_first_keeps_a_weak_semantic_result_when_no_keyword_matches(corpus) -> None:
    res = rag.search("baby", _index(corpus, "semantic_first"), dense_min_score=1.01)
    assert res.coverage == "weak" and res.results[0].citation() == "leave.md § 1. Parental Leave"

"""agent/rag.py: doubled-consonant stemmer fix and index schema versioning.
No LLM, no network; index tests use tmp_path only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import rag


# --- stemmer -------------------------------------------------------------------


@pytest.mark.parametrize(
    "base, inflected",
    [("submit", "submitted"), ("stop", "stopped"), ("plan", "planning")],
)
def test_doubled_consonant_is_undoubled(base: str, inflected: str) -> None:
    assert rag._stem(inflected) == rag._stem(base) == base


@pytest.mark.parametrize(
    "base, inflected",
    [("fall", "falling"), ("miss", "missed")],
)
def test_doubled_l_s_keep_both_letters(base: str, inflected: str) -> None:
    assert rag._stem(inflected) == rag._stem(base) == base


def test_submitted_now_matches_submit_in_retrieval(tmp_path: Path) -> None:
    """End to end: a query saying "submit" scores the chunk that says
    "submitted" (before the fix the two never shared a term)."""
    policies = tmp_path / "policies"
    policies.mkdir()
    (policies / "a.md").write_text("# A\n\n## 1. Reports\nReports must be submitted promptly.\n", encoding="utf-8")
    (policies / "b.md").write_text("# B\n\n## 1. Other\nStaff badges open the front doors.\n", encoding="utf-8")
    index = rag.build_index(rag.load_corpus(policies))
    results = rag.retrieve("when to submit", index)
    assert [r.filename for r in results] == ["a.md"]


# --- schema versioning ---------------------------------------------------------


@pytest.fixture
def corpus(tmp_path: Path) -> tuple[Path, Path]:
    policies = tmp_path / "policies"
    policies.mkdir()
    (policies / "pto.md").write_text("# PTO\n\n## 1. Allowance\nTwenty vacation days are submitted yearly.\n", encoding="utf-8")
    return policies, tmp_path / "_run_data" / "policy_index.json"


def test_schema_version_is_part_of_the_fingerprint(corpus, monkeypatch) -> None:
    policies, _ = corpus
    current = rag.index_fingerprint(policies)
    monkeypatch.setattr(rag, "INDEX_SCHEMA_VERSION", rag.INDEX_SCHEMA_VERSION + 1)
    assert rag.index_fingerprint(policies) != current
    assert rag.corpus_fingerprint(policies)  # the corpus part alone is unaffected by the version


def test_index_saved_under_older_schema_is_rebuilt(corpus, monkeypatch, capsys) -> None:
    policies, index_path = corpus
    real_version = rag.INDEX_SCHEMA_VERSION

    monkeypatch.setattr(rag, "INDEX_SCHEMA_VERSION", real_version - 1)
    rag.load_or_build_index(policies, index_path)  # saved under the older version
    assert json.loads(index_path.read_text(encoding="utf-8"))["schema_version"] == real_version - 1
    monkeypatch.setattr(rag, "INDEX_SCHEMA_VERSION", real_version)
    capsys.readouterr()

    index = rag.load_or_build_index(policies, index_path)  # corpus untouched, schema moved on

    err = capsys.readouterr().err
    assert f"[rag] index schema changed (v{real_version - 1} -> v{real_version}), rebuilding index" in err
    assert index.schema_version == real_version
    saved = json.loads(index_path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == real_version
    assert saved["fingerprint"] == rag.index_fingerprint(policies)


def test_index_from_before_versioning_is_rebuilt(corpus, capsys) -> None:
    """An index in the pre-versioning format (corpus_fingerprint only, no
    schema_version), like the one already sitting in _run_data, is rebuilt
    with its stems recomputed."""
    policies, index_path = corpus
    stale = rag.build_index(rag.load_corpus(policies))
    payload = {
        "chunks": [vars(c) for c in stale.chunks],
        "vocab": {"submitt": 0},  # an old-stemmer term
        "idf": [1.0],
        "vectors": [{"0": 1.0}],
        "corpus_fingerprint": rag.corpus_fingerprint(policies),
    }
    index_path.parent.mkdir(parents=True)
    index_path.write_text(json.dumps(payload), encoding="utf-8")

    index = rag.load_or_build_index(policies, index_path)

    assert f"[rag] index schema changed (v1 -> v{rag.INDEX_SCHEMA_VERSION}), rebuilding index" in capsys.readouterr().err
    assert "submit" in index.vocab and "submitt" not in index.vocab


def test_unchanged_index_is_reused_under_current_schema(corpus, monkeypatch, capsys) -> None:
    policies, index_path = corpus
    rag.load_or_build_index(policies, index_path)
    capsys.readouterr()
    monkeypatch.setattr(rag, "rebuild_index", lambda *a, **k: pytest.fail("must not rebuild"))

    rag.load_or_build_index(policies, index_path)

    assert "rebuilding" not in capsys.readouterr().err

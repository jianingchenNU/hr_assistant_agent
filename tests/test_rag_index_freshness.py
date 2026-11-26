"""agent/rag.py: the saved policy index is rebuilt when the corpus changes
(finding 7). Uses tmp_path only; the real policies/ and _run_data/ are never
touched."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import rag

REBUILD_MSG = "[rag] policy corpus changed, rebuilding index"


@pytest.fixture
def corpus(tmp_path: Path) -> tuple[Path, Path]:
    policies = tmp_path / "policies"
    policies.mkdir()
    (policies / "pto.md").write_text(
        "# PTO\n\n## 1. Allowance\nFull-time staff receive twenty vacation days each year.\n", encoding="utf-8"
    )
    (policies / "remote.md").write_text(
        "# Remote\n\n## 1. Eligibility\nEngineers may work remotely three days weekly.\n", encoding="utf-8"
    )
    (policies / "README.md").write_text("# Inventory\n", encoding="utf-8")
    return policies, tmp_path / "_run_data" / "policy_index.json"


def _count_rebuilds(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    real = rag.rebuild_index

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(rag, "rebuild_index", counting)
    return calls


def test_unchanged_corpus_reuses_index(corpus, monkeypatch, capsys) -> None:
    policies, index_path = corpus
    rag.load_or_build_index(policies, index_path)  # first build (no index yet)
    capsys.readouterr()
    rebuilds = _count_rebuilds(monkeypatch)

    index = rag.load_or_build_index(policies, index_path)

    assert rebuilds == []
    assert REBUILD_MSG not in capsys.readouterr().err
    assert index.corpus_fingerprint == rag.corpus_fingerprint(policies)


def test_edited_policy_file_triggers_rebuild(corpus, monkeypatch, capsys) -> None:
    policies, index_path = corpus
    first = rag.load_or_build_index(policies, index_path)
    assert rag.retrieve("sabbatical", first) == []
    capsys.readouterr()

    (policies / "pto.md").write_text(
        "# PTO\n\n## 1. Allowance\nAfter five years staff may take a sabbatical of eight weeks.\n",
        encoding="utf-8",
    )
    rebuilds = _count_rebuilds(monkeypatch)

    index = rag.load_or_build_index(policies, index_path)

    assert rebuilds == [1]
    assert REBUILD_MSG in capsys.readouterr().err
    assert rag.retrieve("sabbatical", index)[0].filename == "pto.md"
    saved = json.loads(index_path.read_text(encoding="utf-8"))
    assert saved["corpus_fingerprint"] == rag.corpus_fingerprint(policies)
    assert saved["corpus_fingerprint"] != first.corpus_fingerprint


def test_index_without_fingerprint_is_rebuilt(corpus, monkeypatch, capsys) -> None:
    policies, index_path = corpus
    rag.load_or_build_index(policies, index_path)
    saved = json.loads(index_path.read_text(encoding="utf-8"))
    del saved["corpus_fingerprint"]  # simulate the pre-fix index format
    index_path.write_text(json.dumps(saved), encoding="utf-8")
    capsys.readouterr()
    rebuilds = _count_rebuilds(monkeypatch)

    rag.load_or_build_index(policies, index_path)

    assert rebuilds == [1]
    assert REBUILD_MSG in capsys.readouterr().err
    assert "corpus_fingerprint" in json.loads(index_path.read_text(encoding="utf-8"))


def test_fingerprint_tracks_add_and_ignores_readme(corpus) -> None:
    policies, _ = corpus
    base = rag.corpus_fingerprint(policies)

    (policies / "README.md").write_text("# Inventory, edited\n", encoding="utf-8")
    assert rag.corpus_fingerprint(policies) == base  # README is not indexed

    (policies / "expenses.md").write_text("# Expenses\n", encoding="utf-8")
    assert rag.corpus_fingerprint(policies) != base  # a new file changes it

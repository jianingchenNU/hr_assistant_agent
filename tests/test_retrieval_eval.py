"""evals/run_retrieval_eval.py metric math, on a hand-built fake retriever.
No LLM, no network, no index: the fake retriever returns fixed rankings."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from agent import rag

_PATH = Path(__file__).resolve().parent.parent / "evals" / "run_retrieval_eval.py"
_spec = importlib.util.spec_from_file_location("run_retrieval_eval_under_test", _PATH)
rre = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = rre  # @dataclass resolves annotations via sys.modules
_spec.loader.exec_module(rre)


def _out(citations: list[str], *, no_coverage: bool = False, top1: float = 0.5) -> "rre.RetrievalOutput":
    ranked = [] if no_coverage else [(c, top1 - i * 0.01) for i, c in enumerate(citations)]
    return rre.RetrievalOutput(
        ranked=ranked,
        no_coverage=no_coverage,
        top1_raw_citation=citations[0] if citations else None,
        top1_raw_score=top1,
    )


def _fake_retriever(table: dict[str, "rre.RetrievalOutput"]):
    def _retrieve(query: str):
        return table[query]

    return _retrieve


CASES = [
    {"id": "a_rank1", "kind": "doc_wording", "query": "q1", "expected_citations": ["A § 1"]},
    {"id": "a_rank2", "kind": "paraphrase", "query": "q2", "expected_citations": ["B § 1"]},
    {"id": "a_absent", "kind": "paraphrase", "query": "q3", "expected_citations": ["C § 1"]},
    {"id": "u_found", "kind": "unanswerable", "query": "q4"},
    {"id": "u_none", "kind": "unanswerable", "query": "q5"},
]

TABLE = {
    "q1": _out(["A § 1", "X § 1", "Y § 1"], top1=0.9),
    "q2": _out(["X § 1", "B § 1", "Y § 1"], top1=0.6),
    "q3": _out(["X § 1", "Y § 1", "Z § 1"], top1=0.3),
    "q4": _out(["X § 1"], top1=0.4),  # unanswerable, but the retriever claims coverage
    "q5": _out(["X § 1"], no_coverage=True, top1=0.02),
}


def test_mrr_rank1_rank2_absent() -> None:
    outcomes, _ = rre.evaluate(CASES, _fake_retriever(TABLE), k=3)
    ranks = {o.id: o.hit_rank for o in outcomes}
    assert ranks == {"a_rank1": 1, "a_rank2": 2, "a_absent": None, "u_found": None, "u_none": None}

    answerable = [o for o in outcomes if o.kind != "unanswerable"]
    assert rre.mrr(answerable) == pytest.approx((1 + 0.5 + 0) / 3)
    assert rre.mrr([o for o in outcomes if o.id == "a_rank2"]) == 0.5
    assert rre.mrr([o for o in outcomes if o.id == "a_absent"]) == 0.0


def test_recall_at_k_depends_on_k() -> None:
    outcomes, _ = rre.evaluate(CASES, _fake_retriever(TABLE), k=3)
    answerable = [o for o in outcomes if o.kind != "unanswerable"]
    assert rre.recall_at_k(answerable, 1) == pytest.approx(1 / 3)  # only a_rank1
    assert rre.recall_at_k(answerable, 2) == pytest.approx(2 / 3)  # + a_rank2
    assert rre.recall_at_k(answerable, 3) == pytest.approx(2 / 3)  # a_absent never hits


def test_false_recall_counts_unanswerable_with_coverage() -> None:
    outcomes, summary = rre.evaluate(CASES, _fake_retriever(TABLE), k=3)
    assert rre.false_recall([o for o in outcomes if o.kind == "unanswerable"]) == 0.5
    assert summary["overall"]["false_recall"] == 0.5
    assert summary["by_kind"]["unanswerable"] == {"false_recall": 0.5, "n": 2, "coverage": {"found": 1, "weak": 0, "none": 1}}


def test_summary_per_kind_and_score_distribution() -> None:
    _, summary = rre.evaluate(CASES, _fake_retriever(TABLE), k=3)
    assert summary["by_kind"]["doc_wording"] == {"recall": 1.0, "mrr": 1.0, "n": 1, "coverage": {"found": 1, "weak": 0, "none": 0}}
    assert summary["by_kind"]["paraphrase"]["recall"] == 0.5
    assert summary["by_kind"]["paraphrase"]["mrr"] == pytest.approx(0.25)  # (0.5 + 0) / 2
    assert summary["overall"]["n_answerable"] == 3
    assert summary["top1_scores"]["answerable"] == (0.3, 0.6, 0.9)
    assert summary["top1_scores"]["unanswerable"] == (0.02, pytest.approx(0.21), 0.4)


def test_false_recall_is_not_symmetric() -> None:
    """2 of 3 unanswerable cases claim coverage -> 2/3, not 1/3. (A 1-of-2
    fixture would give 0.5 whether coverage or no-coverage were counted.)"""
    cases = [{"id": f"u{i}", "kind": "unanswerable", "query": f"u{i}"} for i in range(3)]
    table = {"u0": _out(["X § 1"]), "u1": _out(["X § 1"]), "u2": _out(["X § 1"], no_coverage=True)}
    outcomes, summary = rre.evaluate(cases, _fake_retriever(table), k=3)
    assert rre.false_recall(outcomes) == pytest.approx(2 / 3)
    assert summary["overall"]["false_recall"] == pytest.approx(2 / 3)


def test_weak_counts_as_a_hit_and_is_counted() -> None:
    """A "weak" result is still handed to the model, so it is a hit; the
    coverage counts report it separately."""
    case = {"id": "x", "kind": "paraphrase", "query": "q", "expected_citations": ["A § 1"]}
    out = rre.RetrievalOutput(
        ranked=[("A § 1", 0.02)], no_coverage=False, top1_raw_citation="A § 1", top1_raw_score=0.02, coverage="weak"
    )
    outcome = rre.score_case(case, out)
    assert outcome.hit_rank == 1 and outcome.coverage == "weak"
    assert rre.coverage_counts([outcome]) == {"found": 0, "weak": 1, "none": 0}


def test_no_coverage_makes_answerable_a_miss() -> None:
    """If the tool would say "no coverage", the model sees nothing, so a
    correct citation in the ranking must not count as a hit. The ranking is
    deliberately non-empty: a hybrid retriever can rank chunks and still
    report no coverage when every channel is below its threshold."""
    case = {"id": "x", "kind": "doc_wording", "query": "q", "expected_citations": ["A § 1"]}
    out = rre.RetrievalOutput(
        ranked=[("A § 1", 0.04)], no_coverage=True, top1_raw_citation="A § 1", top1_raw_score=0.04
    )
    outcome = rre.score_case(case, out)
    assert outcome.hit_rank is None
    assert rre.recall_at_k([outcome], 3) == 0.0
    assert rre.mrr([outcome]) == 0.0


def test_hit_beyond_rank_depth_scores_zero() -> None:
    ranked = [f"X § {i}" for i in range(rre.RANK_DEPTH)] + ["A § 1"]
    assert rre.hit_rank(ranked, ["A § 1"]) is None
    assert rre.hit_rank(ranked[:3] + ["A § 1"], ["A § 1"]) == 4


def test_any_expected_citation_counts() -> None:
    assert rre.hit_rank(["X § 1", "B § 2", "B § 1"], ["B § 1", "B § 2"]) == 2


def test_validate_cases_rejects_bad_schema() -> None:
    with pytest.raises(ValueError, match="needs expected_citations"):
        rre.validate_cases([{"id": "a", "kind": "paraphrase", "query": "q"}])
    with pytest.raises(ValueError, match="must not have expected_citations"):
        rre.validate_cases([{"id": "a", "kind": "unanswerable", "query": "q", "expected_citations": ["A"]}])
    with pytest.raises(ValueError, match="kind must be"):
        rre.validate_cases([{"id": "a", "kind": "other", "query": "q"}])
    with pytest.raises(ValueError, match="duplicate"):
        rre.validate_cases([{"id": "a", "kind": "unanswerable", "query": "q"}] * 2)


def test_tfidf_adapter_matches_search_policies_tool() -> None:
    """The eval must score what the model would actually be handed: for every
    case, the adapter's top-3 and coverage equal search_policies_tool_result's."""
    index = rag.build_index(rag.load_corpus())
    retriever = rre.make_tfidf_retriever(index)
    for case in rre.load_cases():
        out = retriever(case["query"])
        tool = rag.search_policies_tool_result(case["query"], index)
        assert out.no_coverage == (tool["coverage"] == "none"), case["id"]
        assert [c for c, _ in out.ranked[:3]] == [r["citation"] for r in tool["results"]], case["id"]


def test_tfidf_adapter_reports_nothing_scored_instead_of_an_arbitrary_chunk() -> None:
    """A query with zero term overlap scores 0.0 on every chunk; the first chunk
    in index order must not be reported as its "top-1"."""
    retriever = rre.make_tfidf_retriever(rag.build_index(rag.load_corpus()))
    out = retriever("zzqx wqvy")
    assert out.no_coverage is True
    assert out.top1_raw_citation is None
    assert out.top1_raw_score == 0.0
    assert out.ranked == []


def test_committed_cases_are_valid_and_cite_real_sections() -> None:
    """Every expected citation must be a real section of the real corpus, so a
    typo in the frozen set can't silently turn a case into a guaranteed miss."""
    cases = rre.load_cases()
    real = {c.filename + " § " + c.section for c in rag.load_corpus()}
    assert {c["kind"] for c in cases} == set(rre.KINDS)
    # 24 frozen at Phase 0, 4 exact_term added after Phase 1, 1 post_freeze added after Phase 2,
    # 26 short_literal added before the semantic_first retriever was run.
    assert len(cases) == 55
    counts = {kind: sum(1 for c in cases if c["kind"] == kind) for kind in rre.KINDS}
    assert counts == {"doc_wording": 8, "paraphrase": 10, "exact_term": 4, "post_freeze": 1, "short_literal": 26, "unanswerable": 6}
    for case in cases:
        for citation in case.get("expected_citations", []):
            assert citation in real, f"{case['id']}: {citation!r} is not a section in policies/"


def test_short_literals_cover_every_section_and_occur_in_only_one() -> None:
    """The selection rule for these cases, so they cannot be picked to favor a retriever."""
    chunks = {rag.format_citation(c.filename, c.section): c.text.lower() for c in rag.load_corpus()}
    cases = [c for c in rre.load_cases() if c["kind"] == "short_literal"]
    for case in cases:
        assert 1 <= len(case["query"].split()) <= 3, case["id"]
        assert [name for name, text in chunks.items() if case["query"].lower() in text] == case["expected_citations"], case["id"]
    assert {c["expected_citations"][0] for c in cases} == {name for name in chunks if "(document)" not in name}


def test_comparison_reports_whether_each_switch_helped() -> None:
    def outcomes(ranks, used_dense) -> list[rre.CaseOutcome]:
        return [
            rre.CaseOutcome(f"c{i}", "paraphrase", r, False, "A § 1", 0.5, {"tfidf": 0.2, "dense": 0.7 if d else None})
            for i, (r, d) in enumerate(zip(ranks, used_dense))
        ]

    never, some = [False] * 4, [True, True, True, False]
    runs = {"tfidf": outcomes([None, 2, 1, 1], never), "keyword_first": outcomes([1, 2, 3, 1], some)}
    text = rre.render_comparison({n: (o, rre.summarize(o, 3)) for n, o in runs.items()}, 3)
    assert "keyword_first: switched to dense on 3 of 4: better 1, same 1, worse 1" in text
    assert "semantic_first" not in text

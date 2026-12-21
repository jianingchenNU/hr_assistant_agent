"""Retrieval eval: scores the policy retriever on evals/retrieval_cases.yaml.

No LLM and no MCP: it calls the retriever directly on an index built in
memory from policies/ (the saved _run_data index is not read or written).
Report-only: always exits 0.

    python evals/run_retrieval_eval.py --retriever tfidf
    python evals/run_retrieval_eval.py --retriever dense
    python evals/run_retrieval_eval.py --retriever hybrid -k 5
    python evals/run_retrieval_eval.py --retriever all      # one table: every retriever, every kind

What is measured is what search_policies would actually hand the model:
a result the tool would drop (e.g. below MIN_SCORE) does not count as a
hit, and when the tool would report "no coverage" an answerable case is a
miss even if the right section exists further down the raw ranking.

Metrics:
  Recall@k      answerable cases: any expected citation in the top k.
  MRR           answerable cases: mean of 1/rank of the first expected
                citation within the top RANK_DEPTH, 0 if absent.
  False-recall  unanswerable cases: fraction where the retriever does NOT
                report "no coverage".
  Top-1 score   min / median / max of the raw top-1 score (before any
                threshold), answerable vs unanswerable, for judging
                thresholds. For hybrid this is the RRF score; the TF-IDF and
                dense channels' own top-1 distributions are printed too.
  Uncovered     answerable cases the retriever wrongly reports as "no
                coverage" (they count as misses in Recall/MRR as well).
  Coverage      per kind, how many cases come back "found", "weak" or
                "none". dense/hybrid always return their top k; "weak" only
                flags a low dense top-1, so a weak result still counts as a hit.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import rag  # noqa: E402

CASES_PATH = Path(__file__).parent / "retrieval_cases.yaml"
ANSWERABLE_KINDS = ("doc_wording", "paraphrase", "exact_term", "post_freeze", "short_literal")
KINDS = ANSWERABLE_KINDS + ("unanswerable",)
RANK_DEPTH = 10  # MRR looks this deep; a first hit below it scores 0


@dataclass
class RetrievalOutput:
    """One query's result, as the tool would present it."""

    ranked: list[tuple[str, float]]  # (citation, score) the tool would return, best first, up to RANK_DEPTH
    no_coverage: bool  # True when the tool would answer coverage: "none"
    top1_raw_citation: str | None  # best chunk before any threshold
    top1_raw_score: float  # its score (0.0 if nothing scored)
    channel_top1: dict[str, float | None] | None = None  # per-channel raw top-1 (dense/hybrid runs)
    coverage: str | None = None  # "found" | "weak" | "none"; None = derive from no_coverage


Retriever = Callable[[str], RetrievalOutput]


@dataclass
class CaseOutcome:
    id: str
    kind: str
    hit_rank: int | None  # 1-based rank of the first expected citation; None = miss (or unanswerable)
    no_coverage: bool
    top1_citation: str | None
    top1_score: float
    channel_top1: dict[str, float | None] | None = None
    coverage: str = "found"


# --- cases ---------------------------------------------------------------------


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        cases = yaml.safe_load(f)
    validate_cases(cases)
    return cases


def validate_cases(cases: list[dict]) -> None:
    ids = [c["id"] for c in cases]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"duplicate case ids: {dupes}")
    for c in cases:
        if c.get("kind") not in KINDS:
            raise ValueError(f"{c['id']}: kind must be one of {KINDS}, got {c.get('kind')!r}")
        if not str(c.get("query", "")).strip():
            raise ValueError(f"{c['id']}: empty query")
        expected = c.get("expected_citations")
        if c["kind"] in ANSWERABLE_KINDS and not expected:
            raise ValueError(f"{c['id']}: answerable case needs expected_citations")
        if c["kind"] == "unanswerable" and expected:
            raise ValueError(f"{c['id']}: unanswerable case must not have expected_citations")


# --- metrics (pure) ------------------------------------------------------------


def hit_rank(ranked_citations: list[str], expected: list[str], depth: int = RANK_DEPTH) -> int | None:
    for i, citation in enumerate(ranked_citations[:depth], start=1):
        if citation in expected:
            return i
    return None


def score_case(case: dict, out: RetrievalOutput) -> CaseOutcome:
    rank = None
    if case["kind"] in ANSWERABLE_KINDS and not out.no_coverage:
        rank = hit_rank([c for c, _ in out.ranked], case["expected_citations"])
    return CaseOutcome(
        id=case["id"],
        kind=case["kind"],
        hit_rank=rank,
        no_coverage=out.no_coverage,
        top1_citation=out.top1_raw_citation,
        top1_score=out.top1_raw_score,
        channel_top1=out.channel_top1,
        coverage=out.coverage or ("none" if out.no_coverage else "found"),
    )


def recall_at_k(outcomes: list[CaseOutcome], k: int) -> float | None:
    if not outcomes:
        return None
    return sum(1 for o in outcomes if o.hit_rank is not None and o.hit_rank <= k) / len(outcomes)


def mrr(outcomes: list[CaseOutcome]) -> float | None:
    if not outcomes:
        return None
    return sum(1.0 / o.hit_rank if o.hit_rank else 0.0 for o in outcomes) / len(outcomes)


def false_recall(outcomes: list[CaseOutcome]) -> float | None:
    if not outcomes:
        return None
    return sum(1 for o in outcomes if not o.no_coverage) / len(outcomes)


def score_stats(outcomes: list[CaseOutcome]) -> tuple[float, float, float] | None:
    if not outcomes:
        return None
    scores = [o.top1_score for o in outcomes]
    return min(scores), statistics.median(scores), max(scores)


def uncovered(outcomes: list[CaseOutcome]) -> int:
    """Answerable cases reported as "no coverage"."""
    return sum(1 for o in outcomes if o.kind in ANSWERABLE_KINDS and o.no_coverage)


def coverage_counts(outcomes: list[CaseOutcome]) -> dict[str, int]:
    return {state: sum(1 for o in outcomes if o.coverage == state) for state in ("found", "weak", "none")}


def channel_stats(outcomes: list[CaseOutcome], channel: str) -> tuple[float, float, float] | None:
    scores = [o.channel_top1[channel] for o in outcomes if o.channel_top1 and o.channel_top1.get(channel) is not None]
    if not scores:
        return None
    return min(scores), statistics.median(scores), max(scores)


def summarize(outcomes: list[CaseOutcome], k: int) -> dict:
    answerable = [o for o in outcomes if o.kind in ANSWERABLE_KINDS]
    unanswerable = [o for o in outcomes if o.kind == "unanswerable"]
    by_kind = {kind: [o for o in outcomes if o.kind == kind] for kind in KINDS}
    return {
        "overall": {
            "recall": recall_at_k(answerable, k),
            "mrr": mrr(answerable),
            "false_recall": false_recall(unanswerable),
            "n_answerable": len(answerable),
            "n_unanswerable": len(unanswerable),
            "uncovered_answerable": uncovered(outcomes),
        },
        "by_kind": {
            kind: (
                {"recall": recall_at_k(group, k), "mrr": mrr(group), "n": len(group), "coverage": coverage_counts(group)}
                if kind in ANSWERABLE_KINDS
                else {"false_recall": false_recall(group), "n": len(group), "coverage": coverage_counts(group)}
            )
            for kind, group in by_kind.items()
        },
        "top1_scores": {"answerable": score_stats(answerable), "unanswerable": score_stats(unanswerable)},
        "channel_top1_scores": {
            channel: {"answerable": channel_stats(answerable, channel), "unanswerable": channel_stats(unanswerable, channel)}
            for channel in ("tfidf", "dense")
            if any(o.channel_top1 and o.channel_top1.get(channel) is not None for o in outcomes)
        },
    }


def evaluate(cases: list[dict], retriever: Retriever, k: int) -> tuple[list[CaseOutcome], dict]:
    outcomes = [score_case(c, retriever(c["query"])) for c in cases]
    return outcomes, summarize(outcomes, k)


# --- retrievers ----------------------------------------------------------------


def make_tfidf_retriever(index: rag.Index) -> Retriever:
    """Mirrors search_policies: per-chunk MIN_SCORE cutoff, no coverage when
    nothing clears it. (retrieve() sorts descending, so filtering the top
    RANK_DEPTH leaves the same prefix the tool's top-k would keep.)"""

    def _retrieve(query: str) -> RetrievalOutput:
        # min_score=0.0 keeps the raw ranking for score reporting; zero-score
        # chunks are dropped because their order is arbitrary, not a ranking.
        raw = [r for r in rag.retrieve(query, index, k=RANK_DEPTH, min_score=0.0) if r.score > 0]
        kept = [(r.citation(), r.score) for r in raw if r.score >= rag.MIN_SCORE]
        return RetrievalOutput(
            ranked=kept,
            no_coverage=not kept,
            top1_raw_citation=raw[0].citation() if raw else None,
            top1_raw_score=raw[0].score if raw else 0.0,
        )

    return _retrieve


def make_search_retriever(index: rag.Index) -> Retriever:
    """Every retriever except tfidf: calls rag.search() itself, the function search_policies
    uses, so the eval scores exactly what the tool would return."""

    def _retrieve(query: str) -> RetrievalOutput:
        res = rag.search(query, index, k=RANK_DEPTH)
        best = res.ranking[0] if res.ranking else None
        if index.retriever in ("dense", "semantic_first"):
            raw = res.channel_top1["dense"]
            top1_citation, top1_score = (raw[0], raw[1]) if raw else (None, 0.0)
        else:  # the top-1 as ranked: RRF score for hybrid, the used channel's score for keyword_first
            top1_citation, top1_score = (best.citation(), best.score) if best else (None, 0.0)
        return RetrievalOutput(
            ranked=[(r.citation(), r.score) for r in res.ranking],
            no_coverage=res.no_coverage,
            top1_raw_citation=top1_citation,
            top1_raw_score=top1_score,
            channel_top1={ch: (v[1] if v else None) for ch, v in res.channel_top1.items()},
            coverage=res.coverage,
        )

    return _retrieve


def _dense_index(mode: str) -> rag.Index:
    from agent import embedding

    embedding.ensure_dense_available()
    index = rag.build_index(rag.load_corpus(), embedder=embedding.FastEmbedEmbedder())
    index.retriever = mode
    return index


RETRIEVERS: dict[str, Callable[[], Retriever]] = {
    "tfidf": lambda: make_tfidf_retriever(rag.build_index(rag.load_corpus())),
    "dense": lambda: make_search_retriever(_dense_index("dense")),
    "hybrid": lambda: make_search_retriever(_dense_index("hybrid")),
    "keyword_first": lambda: make_search_retriever(_dense_index("keyword_first")),
    "semantic_first": lambda: make_search_retriever(_dense_index("semantic_first")),
}


# --- output --------------------------------------------------------------------


def _fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def render(outcomes: list[CaseOutcome], summary: dict, *, retriever: str, k: int) -> str:
    settings = f"MIN_SCORE={rag.MIN_SCORE}"
    if retriever != "tfidf":
        settings += f"  DENSE_MIN_SCORE={rag.DENSE_MIN_SCORE}"
    if retriever == "keyword_first":
        settings += f"  KEYWORD_MIN_SCORE={rag.KEYWORD_MIN_SCORE}"
    if retriever == "hybrid":
        settings += f"  coverage=soft (weak below DENSE_MIN_SCORE)  RRF_K={rag.RRF_K}  CHANNEL_DEPTH={rag.CHANNEL_DEPTH}"
    lines = [
        f"retriever={retriever}  k={k}  cases={len(outcomes)}  "
        f"corpus_fingerprint={rag.corpus_fingerprint()[:12]}",
        settings,
        "",
        f"{'ID':<32} {'KIND':<13} {'COVERAGE':<9} {'HIT':>4} {'TOP-1':>6}  TOP-1 CITATION",
        "-" * 110,
    ]
    for o in outcomes:
        coverage = o.coverage
        hit = "-" if o.kind == "unanswerable" else (str(o.hit_rank) if o.hit_rank else "miss")
        lines.append(
            f"{o.id:<32} {o.kind:<13} {coverage:<9} {hit:>4} {o.top1_score:>6.3f}  {o.top1_citation or '(nothing scored)'}"
        )
    lines.append("-" * 110)
    ov = summary["overall"]
    lines.append(
        f"OVERALL      Recall@{k}={_fmt(ov['recall'])}  MRR={_fmt(ov['mrr'])}  "
        f"(n={ov['n_answerable']} answerable)   False-recall={_fmt(ov['false_recall'])} "
        f"(n={ov['n_unanswerable']} unanswerable)   Uncovered answerable={ov['uncovered_answerable']}"
    )
    for kind, m in summary["by_kind"].items():
        cov = m["coverage"]
        cov_txt = f"   coverage found={cov['found']} weak={cov['weak']} none={cov['none']}"
        if kind in ANSWERABLE_KINDS:
            lines.append(f"{kind:<12} Recall@{k}={_fmt(m['recall'])}  MRR={_fmt(m['mrr'])}  (n={m['n']}){cov_txt}")
        else:
            lines.append(f"{kind:<12} False-recall={_fmt(m['false_recall'])}  (n={m['n']}){cov_txt}")
    for group, stats in summary["top1_scores"].items():
        if stats is None:
            lines.append(f"top-1 score  {group:<12} n/a")
        else:
            lo, med, hi = stats
            lines.append(f"top-1 score  {group:<12} min={lo:.3f}  median={med:.3f}  max={hi:.3f}")
    for channel, groups in summary.get("channel_top1_scores", {}).items():
        for group, stats in groups.items():
            if stats is None:
                lines.append(f"{channel + ' top-1':<12} {group:<12} n/a")
            else:
                lo, med, hi = stats
                lines.append(f"{channel + ' top-1':<12} {group:<12} min={lo:.3f}  median={med:.3f}  max={hi:.3f}")
    return "\n".join(lines)


def render_comparison(runs: dict[str, tuple[list[CaseOutcome], dict]], k: int) -> str:
    """Recall@k / MRR for every retriever and kind. Then, for the two retrievers
    that use one channel with the other as backup, whether each switch helped."""
    first = next(iter(runs.values()))[1]
    kinds = [kind for kind in ANSWERABLE_KINDS if first["by_kind"][kind]["n"]]
    header = "".join(f"{kind + ' (' + str(first['by_kind'][kind]['n']) + ')':>20}" for kind in kinds)
    lines = [f"Recall@{k} / MRR", f"{'':<15}{header}{'all (' + str(first['overall']['n_answerable']) + ')':>16}"]
    for name, (_, s) in runs.items():
        cells = "".join(f"{_fmt(s['by_kind'][kind]['recall']) + ' / ' + _fmt(s['by_kind'][kind]['mrr']):>20}" for kind in kinds)
        lines.append(f"{name:<15}{cells}{_fmt(s['overall']['recall']) + ' / ' + _fmt(s['overall']['mrr']):>16}")

    ranks = {name: {o.id: o.hit_rank or RANK_DEPTH + 1 for o in outcomes} for name, (outcomes, _) in runs.items()}
    for name, main_channel, backup in (("keyword_first", "tfidf", "dense"), ("semantic_first", "dense", "tfidf")):
        if name not in runs or main_channel not in runs:
            continue
        answerable = [o for o in runs[name][0] if o.kind in ANSWERABLE_KINDS]
        # The backup channel is only looked at after a switch.
        switched = [o.id for o in answerable if o.channel_top1 and o.channel_top1.get(backup) is not None]
        change = [ranks[name][i] - ranks[main_channel][i] for i in switched]
        lines.append(
            f"{name}: switched to {backup} on {len(switched)} of {len(answerable)}: better {sum(c < 0 for c in change)}, "
            f"same {sum(c == 0 for c in change)}, worse {sum(c > 0 for c in change)}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retrieval eval for the policy retriever (no LLM, report-only)")
    parser.add_argument("--retriever", choices=[*sorted(RETRIEVERS), "all"], default="tfidf")
    parser.add_argument("-k", type=int, default=3, help="cutoff for Recall@k (default 3, what search_policies returns)")
    args = parser.parse_args(argv)
    if args.k < 1:
        parser.error("-k must be >= 1")

    cases = load_cases()
    if args.retriever == "all":
        runs = {name: evaluate(cases, RETRIEVERS[name](), args.k) for name in ("tfidf", "dense", "hybrid", "keyword_first", "semantic_first")}
        print(render_comparison(runs, args.k))
        return 0
    outcomes, summary = evaluate(cases, RETRIEVERS[args.retriever](), args.k)
    print(render(outcomes, summary, retriever=args.retriever, k=args.k))
    return 0  # report-only for now


if __name__ == "__main__":
    sys.exit(main())

"""Probe (not part of the frozen retrieval set): how each retriever ranks queries
whose answer hinges on a number or a negation. No LLM, no network.

    python evals/probe_literals.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import embedding, rag  # noqa: E402

PROBES = [
    # (query, expected citation)
    ("What is the $75 limit for?", "expenses.md § 4. Travel"),
    ("What needs approval above $1,000?", "expenses.md § 3. Approval Thresholds"),
    ("What is the $100 threshold?", "expenses.md § 3. Approval Thresholds"),
    ("What is capped at 30 days per year?", "remote_work.md § 6. International Remote Work"),
    ("What is not reimbursable?", "expenses.md § 5. Non-Reimbursable Items"),
    ("Which expenses do not need manager approval?", "expenses.md § 3. Approval Thresholds"),
]


def main() -> None:
    chunks = rag.load_corpus()
    indexes = {"tfidf": rag.build_index(chunks)}
    emb = embedding.FastEmbedEmbedder()
    for mode in ("dense", "hybrid"):
        idx = rag.build_index(chunks, embedder=emb)
        idx.retriever = mode
        indexes[mode] = idx

    print(f"{'QUERY':<46} {'tfidf':>6} {'dense':>6} {'d-raw':>6} {'d-top1':>7} {'hybrid':>6}")
    print("  rank of the expected section in what each retriever returns (top 10; - = not returned).")
    print(f"  d-raw = dense rank with no threshold cut; d-top1 = dense top-1 score (DENSE_MIN_SCORE = {rag.DENSE_MIN_SCORE}).")
    for query, expected in PROBES:
        cells = []
        for mode, extra in (("tfidf", {}), ("dense", {}), ("dense", {"dense_min_score": -1.0}), ("hybrid", {})):
            ranking = [r.citation() for r in rag.search(query, indexes[mode], k=10, **extra).ranking]
            cells.append(str(ranking.index(expected) + 1) if expected in ranking else "-")
        top1 = rag.search(query, indexes["dense"], k=1).channel_top1["dense"][1]
        print(f"{query:<46} {cells[0]:>6} {cells[1]:>6} {cells[2]:>6} {top1:>7.3f} {cells[3]:>6}   expected: {expected}")


if __name__ == "__main__":
    main()

"""Policy retrieval — load the markdown corpus under policies/, chunk it by
section, and retrieve the top-k chunks for a query.

Two channels over the same chunks:
  - TF-IDF (pure Python): exact on the handbook's own words and literals.
  - Dense embeddings (agent/embedding.py, optional "dense" extra): matches
    meaning when the user's words differ from the handbook's.
POLICY_RETRIEVER picks tfidf, dense, hybrid (the default), which fuses both
channels' top CHANNEL_DEPTH with reciprocal rank fusion (RRF), or one channel
with the other as a backup for low scores: keyword_first or semantic_first.

    python -m agent.rag --download-model       # one-time, pinned model download
    python -m agent.rag --rebuild              # (re)build the index from policies/*.md
    python -m agent.rag --query "PTO days"      # raw top-k retrieval, no LLM call
    python -m agent.rag --grep '$75'            # exact text search (grep_policies), no LLM call

grep_policies is the second policy tool: search_policies FINDS passages from
the user's wording; grep_policies VERIFIES a literal the model already has,
or confirms the handbook never mentions a concept.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import embedding
from .embedding import Embedder

POLICIES_DIR = Path(__file__).resolve().parent.parent / "policies"
INDEX_PATH = Path(__file__).resolve().parent.parent / "_run_data" / "policy_index.json"

# Bump whenever a change alters what a saved index contains for the same
# corpus: tokenizing, stemming, stopwords, chunking, or the stored format.
#   1 = before versioning existed (no schema_version field saved)
#   2 = -ed/-ing stems undouble a final consonant ("submitted" -> "submit")
#   3 = the index can store dense vectors; the fingerprint covers the embedding model
INDEX_SCHEMA_VERSION = 3

DEFAULT_TOP_K = 3
MIN_SCORE = 0.05  # TF-IDF: below this, treat retrieval as "no coverage"

RETRIEVERS = ("hybrid", "tfidf", "dense", "keyword_first", "semantic_first")
DEFAULT_RETRIEVER = "hybrid"

# Dense channel threshold (cosine similarity of normalized embeddings), set by
# the pre-committed rule in Phase 2: the highest value that keeps every
# answerable case of evals/retrieval_cases.yaml above it. Chosen on that same
# small dev set, which is NOT held out (see DESIGN.md).
DENSE_MIN_SCORE = 0.629  # now only decides "weak" vs "found"; never removes results

# keyword_first uses the dense channel when the TF-IDF top-1 is below this.
# Chosen on evals/retrieval_cases.yaml itself, so its score there is optimistic,
# and it is sensitive: only about 0.29 to 0.31 does this well (evals/retrieval_report.md).
KEYWORD_MIN_SCORE = 0.30

RRF_K = 60  # standard RRF constant: score(d) = sum over channels of 1 / (RRF_K + rank)
CHANNEL_DEPTH = 10  # each channel's top-N that enters the fusion

# Coverage is a SIGNAL to the model, not a filter: dense and hybrid always
# return their top k. "weak" = the dense channel's top-1 is below
# DENSE_MIN_SCORE (the passages may not answer the question; the model must
# judge, and confirm absence with grep_policies before saying "not covered").
# "none" = no channel returned anything at all. This replaced a hard
# threshold gate (rules a/b/c, Phase 2) because answerable and unanswerable
# dense scores overlap and the gate hid a correct TF-IDF rank-1 answer
# (evals/retrieval_report.md, "Soft coverage signal").
COVERAGE_STATES = ("found", "weak", "none")

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Common function words dropped before scoring. With a corpus this small, an
# unfiltered query like "what's our policy on bringing pets to the office"
# is mostly stopwords ("what/our/on/to/the") that appear in nearly every
# chunk — without filtering, that overlap alone is enough to clear the
# similarity threshold on genuinely out-of-corpus questions. Dropping them
# lets score be driven by content words ("bringing", "pets", "office"),
# which correctly find nothing.
_STOPWORDS = frozenset(
    """
    a an and are as at be by for from has have he in is it its of on or our
    that the to was were will with s t we you your what who whom which do
    does did can could would should this these those i my me us if but not
    no all any than then so such no nor own same too very
    policy policies acme
    """.split()
)
# "policy"/"policies"/"acme" are near-universal in this corpus — it's a
# handbook, every doc is "a policy" and every doc mentions the company name
# — so they carry ~zero discriminative signal here and would otherwise drag
# genuinely out-of-corpus questions ("what's our policy on pets?") above the
# similarity threshold on that word alone.

_VOWELS = frozenset("aeiou")
_KEEP_DOUBLE = frozenset("lsz")  # "fall"/"falling", "miss"/"missed", "buzz"/"buzzed" keep both letters


def _undouble(stem: str) -> str:
    """After stripping -ed/-ing: "submitt" -> "submit", "stopp" -> "stop",
    "plann" -> "plan" (Porter step 1b). A doubled l, s or z is kept."""
    if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in _VOWELS and stem[-1] not in _KEEP_DOUBLE:
        return stem[:-1]
    return stem


def _stem(word: str) -> str:
    """Minimal suffix stripping (no stemmer library available/needed for a
    5-file corpus) so "meals"/"meal" and "traveling"/"Travel" score as the
    same term instead of missing each other outright."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("ing"):
        return _undouble(word[:-3])
    if len(word) > 4 and word.endswith("ed"):
        return _undouble(word[:-2])
    if len(word) > 3 and word.endswith("es"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


@dataclass
class Chunk:
    doc_id: str  # filename stem, e.g. "pto_leave"
    filename: str  # e.g. "pto_leave.md"
    section: str  # e.g. "2. Annual PTO Allowance", or "(document)" for pre-heading text
    text: str


@dataclass
class RetrievedChunk:
    doc_id: str
    filename: str
    section: str
    text: str
    score: float  # the score this result was ranked by (TF-IDF cosine, dense cosine, or RRF)
    # Per-channel scores for the tool payload: {"rrf", "tfidf", "dense"}, None
    # for a channel that did not return this chunk. None for plain retrieve().
    scores: dict[str, float | None] | None = None

    def citation(self) -> str:
        return format_citation(self.filename, self.section)


def format_citation(filename: str, section: str) -> str:
    """The one citation format, shared by every policy tool."""
    return f"{filename} § {section}"


@dataclass
class Index:
    chunks: list[Chunk]
    vocab: dict[str, int]
    idf: list[float]
    vectors: list[dict[int, float]]  # per-chunk sparse tf-idf vector, keyed by vocab index
    fingerprint: str = ""  # index_fingerprint() it was built under; "" = unknown (forces a rebuild on load)
    schema_version: int = 1  # INDEX_SCHEMA_VERSION it was built under; 1 = saved before versioning existed
    dense_vectors: list[list[float]] | None = None  # normalized chunk embeddings, if built with an embedder
    embed_model: str | None = None  # embedder_id() that produced dense_vectors
    # Runtime only (never saved): which mode search_policies uses, and the
    # embedder that embeds queries for the dense channel.
    retriever: str = "tfidf"
    embedder: Embedder | None = field(default=None, repr=False, compare=False)


def _split_sections(raw: str) -> list[tuple[str, str]]:
    """Split markdown text on `## ` headings into (heading, body) pairs.
    Any text before the first `## ` heading (title + intro) becomes its own
    ("(document)", body) chunk."""
    sections: list[tuple[str, str]] = []
    heading = "(document)"
    body_lines: list[str] = []
    for line in raw.splitlines():
        if line.startswith("## "):
            if body_lines:
                sections.append((heading, "\n".join(body_lines)))
            heading = line[3:].strip()
            body_lines = []
        else:
            body_lines.append(line)
    if body_lines:
        sections.append((heading, "\n".join(body_lines)))
    return sections


_MIN_PREAMBLE_WORDS = 8  # below this, a "(document)" chunk is just the H1 title — not worth indexing


def _corpus_files(policies_dir: Path) -> list[Path]:
    """The indexed files: every *.md under policies_dir except README.md, sorted."""
    return [p for p in sorted(policies_dir.glob("*.md")) if p.name.lower() != "readme.md"]


def corpus_fingerprint(policies_dir: Path = POLICIES_DIR) -> str:
    """sha256 over every indexed file, in sorted order, as
    filename + NUL + content + NUL. The trailing NUL ends each file's record
    so two different corpora can't concatenate to the same byte stream."""
    h = hashlib.sha256()
    for path in _corpus_files(policies_dir):
        h.update(path.name.encode("utf-8") + b"\0")
        h.update(path.read_bytes() + b"\0")
    return h.hexdigest()


def embedder_id(embedder: Embedder | None) -> str | None:
    """Identifies what produced the stored dense vectors: model name, plus the
    pinned revision when the embedder has one."""
    if embedder is None:
        return None
    revision = getattr(embedder, "revision", None)
    return f"{embedder.model_name}@{revision}" if revision else embedder.model_name


def index_fingerprint(policies_dir: Path = POLICIES_DIR, embed_model: str | None = None) -> str:
    """Everything a saved index depends on: INDEX_SCHEMA_VERSION, the
    embedding model that produced its dense vectors (or none), and the
    corpus. A saved index is reused only if this matches exactly, so neither a
    tokenizer change (version bump) nor a model change can silently serve
    stale vectors. Query-time settings (thresholds, the RRF constant, the
    query prefix) are not stored in the index, so they are not part of it."""
    h = hashlib.sha256()
    h.update(f"schema={INDEX_SCHEMA_VERSION}\0".encode("utf-8"))
    h.update(f"dense={embed_model or 'none'}\0".encode("utf-8"))
    h.update(f"corpus={corpus_fingerprint(policies_dir)}\0".encode("utf-8"))
    return h.hexdigest()


def load_corpus(policies_dir: Path = POLICIES_DIR) -> list[Chunk]:
    """Load every *.md file under policies_dir except README.md, chunked by
    section. A pre-heading "(document)" chunk is only kept if it has a real
    intro sentence, not just the H1 title — a title-only chunk is noise:
    with so few terms, generic words like "policy" dominate its vector and
    it starts falsely matching unrelated out-of-corpus queries that merely
    say "policy".
    """
    chunks: list[Chunk] = []
    for path in _corpus_files(policies_dir):
        raw = path.read_text(encoding="utf-8")
        for heading, body in _split_sections(raw):
            text = f"{heading}\n{body}".strip()
            if not text:
                continue
            if heading == "(document)" and len(body.split()) < _MIN_PREAMBLE_WORDS:
                continue
            chunks.append(Chunk(doc_id=path.stem, filename=path.name, section=heading, text=text))
    return chunks


def build_index(chunks: list[Chunk], embedder: Embedder | None = None) -> Index:
    """TF-IDF always; dense vectors too when an embedder is given. Passages
    are embedded as-is, with no instruction prefix, per the model card."""
    index = _build_tfidf(chunks)
    if embedder is not None:
        index.dense_vectors = [embedding.normalize(v) for v in embedder.embed_documents([c.text for c in chunks])]
        index.embed_model = embedder_id(embedder)
        index.embedder = embedder
    return index


def _build_tfidf(chunks: list[Chunk]) -> Index:
    doc_tokens = [_tokenize(c.text) for c in chunks]

    vocab: dict[str, int] = {}
    for tokens in doc_tokens:
        for term in set(tokens):
            vocab.setdefault(term, len(vocab))

    n_docs = len(chunks)
    doc_freq = [0] * len(vocab)
    for tokens in doc_tokens:
        for term in set(tokens):
            doc_freq[vocab[term]] += 1
    idf = [math.log((1 + n_docs) / (1 + df)) + 1.0 for df in doc_freq]

    vectors: list[dict[int, float]] = []
    for tokens in doc_tokens:
        vectors.append(_tfidf_vector(tokens, vocab, idf))

    return Index(chunks=chunks, vocab=vocab, idf=idf, vectors=vectors)


def _tfidf_vector(tokens: list[str], vocab: dict[str, int], idf: list[float]) -> dict[int, float]:
    if not tokens:
        return {}
    term_counts: dict[int, int] = {}
    for term in tokens:
        idx = vocab.get(term)
        if idx is not None:
            term_counts[idx] = term_counts.get(idx, 0) + 1
    if not term_counts:
        return {}
    raw = {idx: (count / len(tokens)) * idf[idx] for idx, count in term_counts.items()}
    norm = math.sqrt(sum(w * w for w in raw.values())) or 1.0
    return {idx: w / norm for idx, w in raw.items()}


def _cosine(a: dict[int, float], b: dict[int, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b.get(idx, 0.0) for idx, w in a.items())


def save_index(index: Index, path: Path = INDEX_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "chunks": [asdict(c) for c in index.chunks],
        "vocab": index.vocab,
        "idf": index.idf,
        "vectors": [{str(k): v for k, v in vec.items()} for vec in index.vectors],
        "fingerprint": index.fingerprint,
        "schema_version": index.schema_version,
        "embed_model": index.embed_model,
        "dense_vectors": index.dense_vectors,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def load_index(path: Path = INDEX_PATH) -> Index:
    payload = json.loads(path.read_text(encoding="utf-8"))
    chunks = [Chunk(**c) for c in payload["chunks"]]
    vectors = [{int(k): v for k, v in vec.items()} for vec in payload["vectors"]]
    return Index(
        chunks=chunks,
        vocab=payload["vocab"],
        idf=payload["idf"],
        vectors=vectors,
        # Both absent in indexes saved before versioning: "" forces a rebuild.
        fingerprint=payload.get("fingerprint", ""),
        schema_version=payload.get("schema_version", 1),
        embed_model=payload.get("embed_model"),
        dense_vectors=payload.get("dense_vectors"),
    )


def rebuild_index(
    policies_dir: Path = POLICIES_DIR, index_path: Path = INDEX_PATH, embedder: Embedder | None = None
) -> Index:
    index = build_index(load_corpus(policies_dir), embedder=embedder)
    index.fingerprint = index_fingerprint(policies_dir, embedder_id(embedder))
    index.schema_version = INDEX_SCHEMA_VERSION
    save_index(index, index_path)
    return index


def load_or_build_index(
    policies_dir: Path = POLICIES_DIR, index_path: Path = INDEX_PATH, embedder: Embedder | None = None
) -> Index:
    """Reuse the saved index only if its fingerprint matches index_fingerprint()
    exactly. A different schema version, embedding model, or corpus, or an old
    index with no fingerprint, all rebuild; the stderr line says which."""
    want_model = embedder_id(embedder)
    if index_path.exists():
        index = load_index(index_path)
        if index.fingerprint and index.fingerprint == index_fingerprint(policies_dir, want_model):
            index.embedder = embedder
            return index
        if index.schema_version != INDEX_SCHEMA_VERSION:
            reason = f"index schema changed (v{index.schema_version} -> v{INDEX_SCHEMA_VERSION})"
        elif index.embed_model != want_model:
            reason = f"embedding model changed ({index.embed_model or 'none'} -> {want_model or 'none'})"
        else:
            reason = "policy corpus changed"
        print(f"[rag] {reason}, rebuilding index", file=sys.stderr)
    return rebuild_index(policies_dir, index_path, embedder=embedder)


def needs_dense(retriever: str) -> bool:
    return retriever != "tfidf"


def validate_retriever(retriever: str) -> str:
    if retriever not in RETRIEVERS:
        raise ValueError(f"POLICY_RETRIEVER must be one of {', '.join(RETRIEVERS)}; got {retriever!r}")
    return retriever


def load_policy_index(
    retriever: str = DEFAULT_RETRIEVER,
    policies_dir: Path = POLICIES_DIR,
    index_path: Path = INDEX_PATH,
    embedder: Embedder | None = None,
) -> Index:
    """The index search_policies runs on, for one retriever mode. hybrid and
    dense need the dense extra and the downloaded model: if either is missing
    this raises embedding.DenseUnavailableError; it never falls back to tfidf."""
    validate_retriever(retriever)
    if needs_dense(retriever) and embedder is None:
        embedding.ensure_dense_available()
        embedder = embedding.FastEmbedEmbedder()
    index = load_or_build_index(policies_dir, index_path, embedder=embedder if needs_dense(retriever) else None)
    index.retriever = retriever
    return index


def retrieve(
    query: str, index: Index, k: int = DEFAULT_TOP_K, min_score: float = MIN_SCORE
) -> list[RetrievedChunk]:
    """Top-k chunks for query, scored by cosine similarity. Chunks scoring
    below min_score are dropped — an empty result means "no coverage"."""
    results: list[RetrievedChunk] = []
    for i, score in _tfidf_ranking(query, index)[:k]:
        if score < min_score:
            continue
        results.append(_chunk_result(index, i, score))
    return results


def _chunk_result(index: Index, i: int, score: float, scores: dict | None = None) -> RetrievedChunk:
    c = index.chunks[i]
    return RetrievedChunk(doc_id=c.doc_id, filename=c.filename, section=c.section, text=c.text, score=score, scores=scores)


def _citation_of(index: Index, i: int) -> str:
    c = index.chunks[i]
    return format_citation(c.filename, c.section)


def _tfidf_ranking(query: str, index: Index) -> list[tuple[int, float]]:
    """Every chunk, best first (stable sort, so ties keep index order)."""
    query_vec = _tfidf_vector(_tokenize(query), index.vocab, index.idf)
    scored = [(i, _cosine(query_vec, vec)) for i, vec in enumerate(index.vectors)]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored


def _dense_ranking(query: str, index: Index) -> list[tuple[int, float]]:
    if index.dense_vectors is None or index.embedder is None:
        raise embedding.DenseUnavailableError(
            "This index has no dense channel; load it with load_policy_index('hybrid' or 'dense')."
        )
    q = embedding.normalize(index.embedder.embed_query(query))
    scored = [(i, sum(a * b for a, b in zip(q, vec))) for i, vec in enumerate(index.dense_vectors)]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored


def rrf_fuse(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal rank fusion: score(d) = sum over the rankings d appears in of
    1 / (k + rank), rank 1-based. A chunk in only one ranking still scores.
    Ties: better best-rank first, then chunk order (deterministic)."""
    fused: dict[int, float] = {}
    best: dict[int, int] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking, start=1):
            fused[i] = fused.get(i, 0.0) + 1.0 / (k + rank)
            best[i] = min(best.get(i, rank), rank)
    return sorted(fused.items(), key=lambda kv: (-kv[1], best[kv[0]], kv[0]))


@dataclass
class SearchResult:
    results: list[RetrievedChunk]  # what search_policies returns: top k (empty only when coverage is "none")
    ranking: list[RetrievedChunk]  # the same ranking up to CHANNEL_DEPTH (for evals)
    coverage: str  # "found" | "weak" | "none" (see COVERAGE_STATES)
    # Raw top-1 per channel before any threshold, as (citation, score); None if
    # the channel was not used or (TF-IDF) no chunk scored above zero.
    channel_top1: dict[str, tuple[str, float] | None]

    @property
    def no_coverage(self) -> bool:
        return self.coverage == "none"


def search(
    query: str,
    index: Index,
    k: int = DEFAULT_TOP_K,
    *,
    min_score: float = MIN_SCORE,
    dense_min_score: float | None = None,
) -> SearchResult:
    """search_policies' retrieval, for the index's retriever mode.

    tfidf  - exactly retrieve(): top k, each chunk cut at min_score; "none"
             when nothing clears it, else "found" (unchanged behavior).
    dense  - top k by dense cosine, never cut.
    hybrid - RRF over each channel's top CHANNEL_DEPTH, top k, never cut.
    keyword_first  - TF-IDF; if its top-1 is below KEYWORD_MIN_SCORE, dense
             instead. The query is embedded only in that case.
    semantic_first - dense; if its top-1 is below dense_min_score, TF-IDF
             instead, provided any chunk clears min_score.
    Except for tfidf, coverage is a signal: "weak" when the dense top-1 was
    looked at and is below dense_min_score, "none" only when nothing came back."""
    if dense_min_score is None:
        dense_min_score = DENSE_MIN_SCORE  # read at call time so the module constant stays authoritative
    mode = validate_retriever(index.retriever)
    top1: dict[str, tuple[str, float] | None] = {"tfidf": None, "dense": None}

    dense: list[tuple[int, float]] = []
    if mode in ("dense", "hybrid", "semantic_first"):
        dense = _dense_ranking(query, index)
    switched = mode == "semantic_first" and bool(dense) and dense[0][1] < dense_min_score
    tfidf = _tfidf_ranking(query, index) if mode in ("tfidf", "hybrid", "keyword_first") or switched else []
    if mode == "keyword_first" and (not tfidf or tfidf[0][1] < KEYWORD_MIN_SCORE):
        switched = True
        dense = _dense_ranking(query, index)
    if tfidf and tfidf[0][1] > 0:
        top1["tfidf"] = (_citation_of(index, tfidf[0][0]), tfidf[0][1])
    if dense:
        top1["dense"] = (_citation_of(index, dense[0][0]), dense[0][1])

    if mode == "tfidf" or (mode == "keyword_first" and not switched) or (mode == "semantic_first" and switched):
        ranking = [
            _chunk_result(index, i, s, {"rrf": None, "tfidf": round(s, 3), "dense": None})
            for i, s in tfidf[:CHANNEL_DEPTH]
            if s >= min_score
        ]
        if mode != "semantic_first":
            return SearchResult(ranking[:k], ranking, "found" if ranking else "none", top1)
        if ranking:  # otherwise a weak semantic result beats none
            return SearchResult(ranking[:k], ranking, "weak", top1)

    if mode != "hybrid":
        ranking = [
            _chunk_result(index, i, s, {"rrf": None, "tfidf": None, "dense": round(s, 3)})
            for i, s in dense[:CHANNEL_DEPTH]
        ]
        return SearchResult(ranking[:k], ranking, _soft_coverage(ranking, top1, dense_min_score), top1)

    tfidf_top = [(i, s) for i, s in tfidf if s > 0][:CHANNEL_DEPTH]  # a zero score is not a retrieval
    dense_top = dense[:CHANNEL_DEPTH]
    tfidf_score = dict(tfidf_top)
    dense_score = dict(dense_top)
    fused = rrf_fuse([[i for i, _ in tfidf_top], [i for i, _ in dense_top]])
    ranking = [
        _chunk_result(
            index,
            i,
            s,
            {
                "rrf": round(s, 4),
                "tfidf": round(tfidf_score[i], 3) if i in tfidf_score else None,
                "dense": round(dense_score[i], 3) if i in dense_score else None,
            },
        )
        for i, s in fused[:CHANNEL_DEPTH]
    ]
    return SearchResult(ranking[:k], ranking, _soft_coverage(ranking, top1, dense_min_score), top1)


def _soft_coverage(ranking: list[RetrievedChunk], top1: dict, dense_min_score: float) -> str:
    if not ranking:
        return "none"
    dense_top = top1["dense"][1] if top1["dense"] else 0.0
    return "weak" if dense_top < dense_min_score else "found"


SEARCH_POLICIES_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "search_policies",
        "description": (
            "Search the Acme employee policy handbook (PTO/leave, remote/hybrid work, "
            "onboarding, expenses, parental leave) for passages relevant to a policy "
            "question. Use this — never your own training knowledge — for any question "
            "about company policy, benefits, or the handbook. Returns passages with a "
            "citation string (filename + section) to quote back to the user, or an empty "
            "result if the handbook does not cover the topic."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "The policy question or topic to search for"},
            },
            "required": ["query"],
        },
    },
}


WEAK_INSTRUCTION = (
    "These passages scored low and may not answer the question. Judge whether they actually "
    "answer it; before saying the handbook does not cover the topic, confirm with grep_policies "
    "on the key concept."
)


def search_policies_tool_result(
    query: str,
    index: Index,
    k: int = DEFAULT_TOP_K,
    min_score: float = MIN_SCORE,
) -> dict:
    """Run search() and shape it into the JSON payload fed back to the LLM as
    the search_policies tool result. Each result's "score" is the per-channel
    breakdown {"rrf", "tfidf", "dense"} (None where a channel did not return
    that chunk), so retrieval stays inspectable."""
    res = search(query, index, k, min_score=min_score)
    results = res.results
    if res.coverage == "none":
        return {
            "coverage": "none",
            "results": [],
            "instruction": (
                "No passage in the handbook scored as relevant to this query. Tell the "
                "user the handbook does not cover this — do not guess or invent a rule."
            ),
        }
    return {
        "coverage": res.coverage,
        "results": [
            {
                "doc_id": r.doc_id,
                "citation": r.citation(),
                "text": r.text,
                "score": r.scores,
            }
            for r in results
        ],
        "instruction": WEAK_INSTRUCTION if res.coverage == "weak" else (
            "Answer only using these passages. Cite the exact 'citation' string for any "
            "claim you make. If none of these passages actually answer the user's "
            "question, say the handbook does not cover it instead of guessing."
        ),
    }


def _retriever_from_env() -> str:
    import os

    return os.environ.get("POLICY_RETRIEVER", DEFAULT_RETRIEVER).strip().lower()


MAX_GREP_PATTERN_LEN = 100
MAX_GREP_HITS = 20


def _invalid_pattern(detail: str) -> dict:
    return {
        "error": "INVALID_PATTERN",
        "detail": detail,
        "instruction": f"Re-issue grep_policies with a non-empty pattern of at most {MAX_GREP_PATTERN_LEN} characters.",
    }


def grep_policies(pattern: str, regex: bool = False, policies_dir: Path = POLICIES_DIR) -> dict:
    """Exact text search over the indexed policy files, as the grep_policies tool.

    Pure Python (no shell, no subprocess). Literal unless regex=True; always
    case-insensitive. Searches exactly _corpus_files() (README excluded),
    read fresh from disk on every call (no index), line by line over each
    section's heading line and body lines from _split_sections(). Each hit
    carries the same citation string search_policies uses for that section.
    At most MAX_GREP_HITS hits; more sets "truncated": true.
    """
    if not isinstance(pattern, str) or not pattern.strip():
        return _invalid_pattern("pattern must be a non-empty string")
    if len(pattern) > MAX_GREP_PATTERN_LEN:
        return _invalid_pattern(f"pattern is {len(pattern)} characters; the limit is {MAX_GREP_PATTERN_LEN}")
    try:
        compiled = re.compile(pattern if regex else re.escape(pattern), re.IGNORECASE)
    except re.error as exc:
        return _invalid_pattern(f"invalid regular expression: {exc}")

    hits: list[dict] = []
    truncated = False
    for path in _corpus_files(policies_dir):
        for heading, body in _split_sections(path.read_text(encoding="utf-8")):
            citation = format_citation(path.name, heading)
            heading_lines = [] if heading == "(document)" else [heading]
            for line in heading_lines + body.splitlines():
                stripped = line.strip()
                if not stripped or not compiled.search(stripped):
                    continue
                if len(hits) == MAX_GREP_HITS:
                    truncated = True
                    break
                hits.append({"citation": citation, "line": stripped})
            if truncated:
                break
        if truncated:
            break

    if not hits:
        return {
            "coverage": "none",
            "pattern": pattern,
            "regex": bool(regex),
            "hits": [],
            "truncated": False,
            "instruction": (
                "No line in the handbook contains this exact text. The handbook may still cover the topic in "
                "other words: unless you already have, call search_policies again with different wording (spell "
                "out an abbreviation, try a synonym). If that does not answer the question either, say the "
                "handbook does not cover it; do not guess."
            ),
        }
    return {
        "coverage": "found",
        "pattern": pattern,
        "regex": bool(regex),
        "hits": hits,
        "truncated": truncated,
        "instruction": (
            "Each hit is a handbook line that contains this text verbatim. Cite the exact 'citation' "
            "string for any claim you make. A matching line proves the text appears, not that it "
            "answers the user's question; judge that from the line itself."
        ),
    }


GREP_POLICIES_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "grep_policies",
        "description": (
            "Exact text search over the policy handbook. Use ONLY when you already have a literal "
            "string that will appear verbatim in the handbook: a term or value copied from a "
            "search_policies passage, or an amount, name or quoted term the user gave. Also use it "
            "to confirm the handbook does not mention a key concept before saying it is not "
            "covered; search for the concept (e.g. 'sabbatical'), not for a number. Do NOT use it "
            "with a paraphrase of the user's question; use search_policies for that. "
            "Case-insensitive and literal unless regex is true."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": f"The exact text to find (at most {MAX_GREP_PATTERN_LEN} characters)",
                },
                "regex": {
                    "type": "boolean",
                    "description": "Treat pattern as a regular expression instead of literal text",
                    "default": False,
                },
            },
            "required": ["pattern"],
        },
    },
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Policy RAG index builder / raw retrieval check")
    parser.add_argument(
        "--download-model",
        action="store_true",
        help=f"Download the pinned embedding model ({embedding.EMBED_MODEL_REPO}) into _run_data/models and verify it",
    )
    parser.add_argument("--rebuild", action="store_true", help="(Re)build the policy index from policies/*.md")
    parser.add_argument("--query", default=None, help="Run a raw top-k retrieval for this query (no LLM call)")
    parser.add_argument("--grep", default=None, help="Exact text search over the handbook (grep_policies), no index")
    parser.add_argument("--regex", action="store_true", help="With --grep: treat the pattern as a regular expression")
    parser.add_argument(
        "--retriever",
        choices=RETRIEVERS,
        default=None,
        help=f"Retriever mode (default: $POLICY_RETRIEVER, else {DEFAULT_RETRIEVER})",
    )
    parser.add_argument("-k", type=int, default=DEFAULT_TOP_K)
    args = parser.parse_args()

    if args.grep is not None:
        print(json.dumps(grep_policies(args.grep, regex=args.regex), ensure_ascii=False, indent=2))
        if not (args.download_model or args.rebuild or args.query):
            return

    if args.download_model:
        path = embedding.download_model()
        print(f"[rag] model {embedding.EMBED_MODEL_REPO}@{embedding.EMBED_MODEL_REVISION[:8]} verified at {path}", file=sys.stderr)
        if not (args.rebuild or args.query):
            return

    retriever = validate_retriever(args.retriever or _retriever_from_env())
    try:
        if args.rebuild:
            embedder = None
            if needs_dense(retriever):
                embedding.ensure_dense_available()
                embedder = embedding.FastEmbedEmbedder()
            index = rebuild_index(embedder=embedder)
            index.retriever = retriever
            n_docs = len({c.doc_id for c in index.chunks})
            print(
                f"[rag] rebuilt index ({retriever}): {len(index.chunks)} chunks from {n_docs} docs, "
                f"vocab={len(index.vocab)} terms, dense={index.embed_model or 'none'} -> {INDEX_PATH}",
                file=sys.stderr,
            )
        else:
            index = load_policy_index(retriever)
    except embedding.DenseUnavailableError as exc:
        print(f"[rag] {exc}", file=sys.stderr)
        sys.exit(2)

    if args.query:
        result = search(args.query, index, k=args.k)
        if result.coverage != "found":
            print(f"[rag] coverage: {result.coverage} ({retriever})")
        for r in result.results:
            scores = "  ".join(f"{name}={'-' if v is None else v}" for name, v in (r.scores or {}).items())
            print(f"[{scores}] {r.citation()}")
            preview = r.text.replace("\n", " ")[:180]
            print(f"    {preview!r}")


if __name__ == "__main__":
    main()

"""Policy retrieval — load the markdown corpus under policies/, chunk it by
section, build a small TF-IDF index, and retrieve top-k chunks for a query.

No embedding-model dependency: for a handful of short markdown files, a
pure-Python TF-IDF + cosine-similarity retriever is exact, deterministic,
and fully offline — citation accuracy matters far more here than retrieval
sophistication, and a corpus this small doesn't need a vector DB.

    python -m agent.rag --rebuild             # (re)build the index from policies/*.md
    python -m agent.rag --query "PTO days"     # raw top-k retrieval, no LLM call
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

POLICIES_DIR = Path(__file__).resolve().parent.parent / "policies"
INDEX_PATH = Path(__file__).resolve().parent.parent / "_run_data" / "policy_index.json"

# Bump whenever a change alters what a saved index contains for the same
# corpus: tokenizing, stemming, stopwords, chunking, or the stored format.
#   1 = before versioning existed (no schema_version field saved)
#   2 = -ed/-ing stems undouble a final consonant ("submitted" -> "submit")
INDEX_SCHEMA_VERSION = 2

DEFAULT_TOP_K = 3
MIN_SCORE = 0.05  # below this, treat retrieval as "no coverage"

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
    score: float

    def citation(self) -> str:
        return f"{self.filename} § {self.section}"


@dataclass
class Index:
    chunks: list[Chunk]
    vocab: dict[str, int]
    idf: list[float]
    vectors: list[dict[int, float]]  # per-chunk sparse tf-idf vector, keyed by vocab index
    fingerprint: str = ""  # index_fingerprint() it was built under; "" = unknown (forces a rebuild on load)
    schema_version: int = 1  # INDEX_SCHEMA_VERSION it was built under; 1 = saved before versioning existed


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


def index_fingerprint(policies_dir: Path = POLICIES_DIR) -> str:
    """Everything a saved index depends on: INDEX_SCHEMA_VERSION plus the
    corpus. A saved index is reused only if this matches exactly, so a
    tokenizer change (version bump) can't silently serve old stems."""
    h = hashlib.sha256()
    h.update(f"schema={INDEX_SCHEMA_VERSION}\0".encode("utf-8"))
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


def build_index(chunks: list[Chunk]) -> Index:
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
    )


def rebuild_index(policies_dir: Path = POLICIES_DIR, index_path: Path = INDEX_PATH) -> Index:
    index = build_index(load_corpus(policies_dir))
    index.fingerprint = index_fingerprint(policies_dir)
    index.schema_version = INDEX_SCHEMA_VERSION
    save_index(index, index_path)
    return index


def load_or_build_index(policies_dir: Path = POLICIES_DIR, index_path: Path = INDEX_PATH) -> Index:
    """Reuse the saved index only if its fingerprint matches index_fingerprint()
    exactly. A different schema version, a changed corpus, or an old index with
    no fingerprint all rebuild; the stderr line says which."""
    if index_path.exists():
        index = load_index(index_path)
        if index.fingerprint and index.fingerprint == index_fingerprint(policies_dir):
            return index
        if index.schema_version != INDEX_SCHEMA_VERSION:
            reason = f"index schema changed (v{index.schema_version} -> v{INDEX_SCHEMA_VERSION})"
        else:
            reason = "policy corpus changed"
        print(f"[rag] {reason}, rebuilding index", file=sys.stderr)
    return rebuild_index(policies_dir, index_path)


def retrieve(
    query: str, index: Index, k: int = DEFAULT_TOP_K, min_score: float = MIN_SCORE
) -> list[RetrievedChunk]:
    """Top-k chunks for query, scored by cosine similarity. Chunks scoring
    below min_score are dropped — an empty result means "no coverage"."""
    query_vec = _tfidf_vector(_tokenize(query), index.vocab, index.idf)
    scored = [(i, _cosine(query_vec, vec)) for i, vec in enumerate(index.vectors)]
    scored.sort(key=lambda pair: pair[1], reverse=True)

    results: list[RetrievedChunk] = []
    for i, score in scored[:k]:
        if score < min_score:
            continue
        c = index.chunks[i]
        results.append(RetrievedChunk(doc_id=c.doc_id, filename=c.filename, section=c.section, text=c.text, score=score))
    return results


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


def search_policies_tool_result(
    query: str, index: Index, k: int = DEFAULT_TOP_K, min_score: float = MIN_SCORE
) -> dict:
    """Run retrieve() and shape it into the JSON payload fed back to the LLM
    as the search_policies tool result."""
    results = retrieve(query, index, k=k, min_score=min_score)
    if not results:
        return {
            "coverage": "none",
            "results": [],
            "instruction": (
                "No passage in the handbook scored as relevant to this query. Tell the "
                "user the handbook does not cover this — do not guess or invent a rule."
            ),
        }
    return {
        "coverage": "found",
        "results": [
            {
                "doc_id": r.doc_id,
                "citation": r.citation(),
                "text": r.text,
                "score": round(r.score, 3),
            }
            for r in results
        ],
        "instruction": (
            "Answer only using these passages. Cite the exact 'citation' string for any "
            "claim you make. If none of these passages actually answer the user's "
            "question, say the handbook does not cover it instead of guessing."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Policy RAG index builder / raw retrieval check")
    parser.add_argument("--rebuild", action="store_true", help="(Re)build the policy index from policies/*.md")
    parser.add_argument("--query", default=None, help="Run a raw top-k retrieval for this query (no LLM call)")
    parser.add_argument("-k", type=int, default=DEFAULT_TOP_K)
    args = parser.parse_args()

    if args.rebuild:
        index = rebuild_index()
        n_docs = len({c.doc_id for c in index.chunks})
        print(
            f"[rag] rebuilt index: {len(index.chunks)} chunks from {n_docs} docs, "
            f"vocab={len(index.vocab)} terms -> {INDEX_PATH}",
            file=sys.stderr,
        )
    else:
        index = load_or_build_index()

    if args.query:
        results = retrieve(args.query, index, k=args.k)
        if not results:
            print("[rag] no coverage: nothing scored above the similarity threshold")
        for r in results:
            print(f"[{r.score:.3f}] {r.citation()}")
            preview = r.text.replace("\n", " ")[:180]
            print(f"    {preview!r}")


if __name__ == "__main__":
    main()

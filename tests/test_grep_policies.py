"""agent/rag.py grep_policies (Phase 3). Pure Python, no shell. tmp_path corpora
unless a test says it uses the real policies/."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent import rag


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    policies = tmp_path / "policies"
    policies.mkdir()
    (policies / "expenses.md").write_text(
        "# Expenses\n\n"
        "## 1. Travel Meals\n"
        "Business travel meals are reimbursed up to **$75 per day**.\n"
        "A single meal over $75 needs a receipt.\n\n"
        "## 2. Alcohol\n"
        "Alcohol is not reimbursed.\n",
        encoding="utf-8",
    )
    (policies / "README.md").write_text("# Inventory\nOnly this README mentions zebras.\n", encoding="utf-8")
    return policies


def test_dollar_amount_matches_literally(corpus) -> None:
    out = rag.grep_policies("$75", policies_dir=corpus)
    assert out["coverage"] == "found"
    assert [h["line"] for h in out["hits"]] == [
        "Business travel meals are reimbursed up to **$75 per day**.",
        "A single meal over $75 needs a receipt.",
    ]
    assert out["regex"] is False and out["truncated"] is False


def test_literal_mode_does_not_interpret_regex_syntax(corpus) -> None:
    # "$75" as a regex would mean end-of-string followed by "75" and match nothing.
    assert rag.grep_policies("$75", regex=True, policies_dir=corpus)["coverage"] == "none"
    assert rag.grep_policies("meals?", policies_dir=corpus)["coverage"] == "none"  # literal "meals?"


def test_case_insensitive(corpus) -> None:
    upper = rag.grep_policies("ALCOHOL IS NOT", policies_dir=corpus)
    assert [h["line"] for h in upper["hits"]] == ["Alcohol is not reimbursed."]


def test_term_only_in_readme_is_not_found(corpus) -> None:
    out = rag.grep_policies("zebras", policies_dir=corpus)
    assert out["coverage"] == "none"
    assert out["hits"] == []
    assert out["instruction"].startswith("No line in the handbook contains this exact text.")


def test_regex_meals_optional_s(corpus) -> None:
    out = rag.grep_policies(r"meals?", regex=True, policies_dir=corpus)
    lines = [h["line"] for h in out["hits"]]
    assert "Business travel meals are reimbursed up to **$75 per day**." in lines
    assert "A single meal over $75 needs a receipt." in lines
    assert "1. Travel Meals" in lines  # heading line too
    assert out["regex"] is True


@pytest.mark.parametrize(
    "pattern, regex, detail",
    [
        ("(unclosed", True, "invalid regular expression"),
        ("x" * 101, False, "101 characters"),
        ("", False, "non-empty"),
        ("   ", False, "non-empty"),
    ],
)
def test_invalid_pattern(corpus, pattern, regex, detail) -> None:
    out = rag.grep_policies(pattern, regex=regex, policies_dir=corpus)
    assert out["error"] == "INVALID_PATTERN"
    assert detail in out["detail"]
    assert "hits" not in out


def test_exactly_100_chars_is_allowed(corpus) -> None:
    assert "error" not in rag.grep_policies("x" * 100, policies_dir=corpus)


def test_non_string_pattern_is_invalid(corpus) -> None:
    assert rag.grep_policies(None, policies_dir=corpus)["error"] == "INVALID_PATTERN"  # type: ignore[arg-type]


def test_truncates_at_max_hits(tmp_path: Path) -> None:
    policies = tmp_path / "policies"
    policies.mkdir()
    body = "\n".join(f"line {i} mentions widget" for i in range(rag.MAX_GREP_HITS + 5))
    (policies / "a.md").write_text(f"# A\n\n## 1. Widgets\n{body}\n", encoding="utf-8")
    out = rag.grep_policies("widget", policies_dir=policies)
    assert len(out["hits"]) == rag.MAX_GREP_HITS == 20
    assert out["truncated"] is True
    exact = rag.grep_policies("line 3 mentions", policies_dir=policies)
    assert exact["truncated"] is False


def test_exactly_max_hits_is_not_truncated(tmp_path: Path) -> None:
    policies = tmp_path / "policies"
    policies.mkdir()
    body = "\n".join(f"widget {i}" for i in range(rag.MAX_GREP_HITS))
    (policies / "a.md").write_text(f"# A\n\n## 1. W\n{body}\n", encoding="utf-8")
    out = rag.grep_policies("widget", policies_dir=policies)
    assert len(out["hits"]) == 20 and out["truncated"] is False


def test_heading_line_match_gets_that_sections_citation(corpus) -> None:
    # "1. Travel Meals" occurs only on the heading line ("travel meals" alone
    # would also match the body sentence, case-insensitively).
    out = rag.grep_policies("1. Travel Meals", policies_dir=corpus)
    assert out["hits"] == [{"citation": "expenses.md § 1. Travel Meals", "line": "1. Travel Meals"}]


def test_grep_citation_equals_retrieve_citation(corpus) -> None:
    grep_citation = rag.grep_policies("Alcohol is not", policies_dir=corpus)["hits"][0]["citation"]
    index = rag.build_index(rag.load_corpus(corpus))
    retrieved = [r.citation() for r in rag.retrieve("alcohol reimbursed", index, k=5)]
    assert grep_citation == "expenses.md § 2. Alcohol"
    assert grep_citation in retrieved


def test_reads_files_fresh_on_every_call(corpus) -> None:
    assert rag.grep_policies("sabbatical", policies_dir=corpus)["coverage"] == "none"
    (corpus / "expenses.md").write_text("# E\n\n## 9. New\nA sabbatical is allowed.\n", encoding="utf-8")
    assert rag.grep_policies("sabbatical", policies_dir=corpus)["coverage"] == "found"


def test_tool_spec() -> None:
    fn = rag.GREP_POLICIES_TOOL_SPEC["function"]
    assert fn["name"] == "grep_policies"
    assert fn["parameters"]["required"] == ["pattern"]
    assert fn["parameters"]["properties"]["regex"]["type"] == "boolean"
    assert "Do NOT use it with a paraphrase" in fn["description"]


# --- the real policies/ ----------------------------------------------------------


def test_real_corpus_pets_none() -> None:
    assert rag.grep_policies("pets")["coverage"] == "none"


def test_real_corpus_holiday_none() -> None:
    assert rag.grep_policies("holiday")["coverage"] == "none"


def test_real_corpus_75_is_exactly_the_meals_line() -> None:
    out = rag.grep_policies("$75")
    assert out["hits"] == [
        {
            "citation": "expenses.md § 4. Travel",
            "line": (
                "Coach/economy class airfare is standard for flights under 6 hours. Business travel "
                "meals are reimbursed up to **$75 per day**. Alcohol is not reimbursed."
            ),
        }
    ]


def test_no_match_is_not_presented_as_proof_that_the_topic_is_missing() -> None:
    """"WFH allowance" has no literal match, but the handbook has a home office
    stipend. The agent once stopped here and told the user there was nothing."""
    result = rag.grep_policies("WFH allowance")
    assert result["coverage"] == "none"
    assert "search_policies again" in result["instruction"]
    assert rag.grep_policies("home office stipend")["hits"][0]["citation"] == "remote_work.md § 5. Equipment"

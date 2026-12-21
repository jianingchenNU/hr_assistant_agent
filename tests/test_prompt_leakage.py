"""The model must not be shown the eval questions or their answers.

If a prompt or tool description quotes an eval case, that case measures
recall of the prompt, not the behavior it is named for. This covers both the
dev and the held-out set. It catches quoting, not every form of overfitting:
that is what scoring the held-out set separately is for."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from agent import prompts, rag

EVALS = Path(__file__).resolve().parent.parent / "evals"
CASES = [c for name in ("cases.yaml", "cases_heldout.yaml") for c in yaml.safe_load((EVALS / name).read_text(encoding="utf-8"))]

MODEL_FACING = "\n".join(
    [prompts.SYSTEM_PROMPT, json.dumps(rag.SEARCH_POLICIES_TOOL_SPEC), json.dumps(rag.GREP_POLICIES_TOOL_SPEC)]
)
MAX_SHARED_WORDS = 4  # a run this long is ordinary English ("who is on leave"); longer is a quote

# Quoted in the prompt as a word being discussed, not as an example question or search term.
NOT_EXAMPLES = {"policy", "find"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9$]+", text.lower().replace("'", ""))


def longest_shared_run(a: str, b: str) -> int:
    wa, padded = _words(a), " " + " ".join(_words(b)) + " "
    best = 0
    for i in range(len(wa)):
        while i + best < len(wa) and f" {' '.join(wa[i : i + best + 1])} " in padded:
            best += 1
    return best


def quoted_examples() -> set[str]:
    double = re.findall(r'"([^"\n]{3,80})"', prompts.SYSTEM_PROMPT)  # not the specs: there, " is JSON syntax
    single = re.findall(r"(?<!\w)'([^'\n]{3,80})'(?!\w)", MODEL_FACING)
    return {q.lower().strip(" .?") for q in double + single} - NOT_EXAMPLES


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_eval_question_is_not_quoted_to_the_model(case) -> None:
    assert longest_shared_run(case["prompt"], MODEL_FACING) <= MAX_SHARED_WORDS


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_no_quoted_example_appears_in_an_eval_question(case) -> None:
    question = f" {' '.join(_words(case['prompt']))} "
    leaked = [q for q in quoted_examples() if f" {' '.join(_words(q))} " in question]
    assert leaked == []


@pytest.mark.parametrize("case", [c for c in CASES if "answer_cites" in c], ids=lambda c: c["id"])
def test_expected_citation_is_not_given_away(case) -> None:
    assert [c for c in case["answer_cites"] if c.lower() in MODEL_FACING.lower()] == []


def test_the_leak_check_catches_the_leaks_it_was_written_for() -> None:
    """Rule 9 used to quote two dev cases word for word."""
    old_rule_9 = 'e.g. "According to company policy, who works in Sales?" is really asking who works in Sales'
    assert longest_shared_run("According to company policy, who works in Sales?", old_rule_9) == 8
    assert longest_shared_run("Which holiday gives 3 days off?", old_rule_9) == 0

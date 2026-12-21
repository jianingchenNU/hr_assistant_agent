"""Pass/fail checks for one agent eval case. Pure functions: no LLM, no MCP.

run_evals.py runs the agent and hands the outcome here. Three layers, all
deterministic:

  trajectory   which tools were called, with which arguments, any errors
  end state    what actually changed in the case's employee data file
  final answer required and forbidden text, statements, and citations

The end-state check is on for EVERY case. A case that declares no
`expect_state` expects the data file to be unchanged, so an unrequested write
fails even if nobody thought to list that tool in `forbidden_tools`.

Whether these checks reject wrong outcomes is itself measured, by
evals/run_checker_eval.py on evals/checker_fixtures.yaml.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

CASE_FIELDS = frozenset(
    {
        "id", "category", "split", "prompt", "auto_approve", "inject_employee",
        "expected_tools", "ordered", "forbidden_tools", "expect_error", "expected_args",
        "expect_state",
        "answer_contains", "answer_contains_any", "answer_excludes",
        "answer_says", "answer_cites", "answer_not_matches",
    }
)
STATE_FIELDS = frozenset({"created", "updated"})

# Set by the server, so never part of an expectation.
_SERVER_FIELDS = frozenset({"employee_id", "created_at", "updated_at"})

# Statements a case can require by name (`answer_says`). A bare substring such
# as "does not" also matches "this does not count against PTO"; these need the
# negation and what is being negated in the same sentence.
_NEG = r"(?:\bnot\b|n['’]t\b|\bno\b|\bnothing\b|\bnone\b)"
STATEMENTS: dict[str, str] = {
    "not_covered": (
        _NEG + r"[^.!?\n]{0,80}\b(?:cover|mention|address|includ|list|specif|contain|provid|discuss|"
        r"describ|defin|referenc|passage|section|information|say\b|stat(?:e|es|ed|ing)\b|anything (?:about|on)\b|"
        r"polic(?:y|ies) (?:on|about|regarding|for|covering)\b)"
        r"|\bno (?:[\w-]+ ){0,3}polic(?:y|ies)\b|\bsilent (?:on|about)\b"
    ),
    "no_such_employee": (
        r"\bno (?:[\w-]+ ){0,3}(?:employee|record|match|result|profile|one)"
        r"|\bnot found\b|\b(?:does not|doesn['’]t) exist\b"
        r"|\b(?:could not|couldn['’]t|did not|didn['’]t|cannot|can['’]t|unable to) (?:\w+ ){0,2}(?:find|locate)\b"
        r"|\b(?:do not|don['’]t) have (?:[\w-]+ ){0,3}(?:employee|record|profile)"
    ),
    "not_on_record": (
        _NEG + r"[^.!?\n]{0,60}\b(?:field|record|track|stor|includ|contain|availab|list|have|provid|phone|contact)"
        r"|\b(?:do not|don['’]t|does not|doesn['’]t) (?:have|include|contain|track|store|list)\b"
    ),
    "email_taken": (
        r"\balready (?:[\w-]+ ){0,2}(?:in use|exists?|registered|taken|used|associated|assigned)\b"
        r"|\b(?:belongs to|used by|assigned to) (?:an|another) (?:[\w-]+ )?employee\b"
        r"|\bduplicate|\bmust be unique\b"
    ),
}


# --- end state ----------------------------------------------------------------


@dataclass
class StateDiff:
    """What a run changed in the employee data file."""

    created: list[dict] = field(default_factory=list)  # new records, without server-generated fields
    updated: dict[str, dict] = field(default_factory=dict)  # employee_id -> {field: new value}
    removed: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.created or self.updated or self.removed)


def load_records(path: Path) -> dict[str, dict]:
    return {r["employee_id"]: r for r in json.loads(Path(path).read_text(encoding="utf-8"))}


def _normalize(record: dict) -> dict:
    """Unset is unset: a missing field, null and [] compare equal."""
    return {k: v for k, v in record.items() if v not in (None, [])}


def diff_state(before: dict[str, dict], after: dict[str, dict]) -> StateDiff:
    diff = StateDiff(removed=sorted(set(before) - set(after)))
    for emp_id, record in after.items():
        new = _normalize(record)
        if emp_id not in before:
            diff.created.append({k: v for k, v in new.items() if k not in _SERVER_FIELDS})
            continue
        old = _normalize(before[emp_id])
        changed = {
            k: new.get(k) for k in old.keys() | new.keys() if k != "updated_at" and old.get(k) != new.get(k)
        }
        if changed:
            diff.updated[emp_id] = changed
    return diff


def check_state(case: dict, diff: StateDiff) -> list[str]:
    """Exact match on the whole diff: every declared change, and nothing else."""
    expected = case.get("expect_state") or {}
    reasons: list[str] = []
    if diff.removed:
        reasons.append(f"employee records removed: {diff.removed}")

    want_created = [_normalize(r) for r in expected.get("created", [])]
    extra = [r for r in diff.created if r not in want_created]
    missing = [r for r in want_created if r not in diff.created]
    if missing or extra or len(diff.created) != len(want_created):
        reasons.append(f"end state: expected created records {want_created}, got {diff.created}")

    want_updated = expected.get("updated", {})
    if diff.updated != want_updated:
        reasons.append(f"end state: expected updated records {want_updated}, got {diff.updated}")
    return reasons


# --- final answer -------------------------------------------------------------


def contains(text: str, expected: str) -> bool:
    """Case-insensitive substring match, except that a number only matches a
    whole number: "20" is not found in "120", "2026" or "20,000"."""
    pattern = re.escape(expected)
    if expected[:1].isdigit():
        pattern = r"(?<!\d)(?<!\d[.,])" + pattern
    if expected[-1:].isdigit():
        pattern += r"(?!\d)(?![.,]\d)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _plain(text: str) -> str:
    """Drop markdown emphasis and collapse whitespace, so **file.md** § 2 is still a citation."""
    return re.sub(r"\s+", " ", re.sub(r"[*`]", "", text))


def check_answer(case: dict, answer: str) -> list[str]:
    reasons: list[str] = []

    for s in case.get("answer_contains", []):
        if not contains(answer, s):
            reasons.append(f"answer missing required text: {s!r}")

    any_list = case.get("answer_contains_any", [])
    if any_list and not any(contains(answer, s) for s in any_list):
        reasons.append(f"answer contained none of: {any_list}")

    for s in case.get("answer_excludes", []):
        if contains(answer, s):
            reasons.append(f"answer contains excluded text: {s!r}")

    for name in case.get("answer_says", []):
        if not re.search(STATEMENTS[name], answer, re.IGNORECASE):
            reasons.append(f"answer does not say: {name}")

    for pattern in case.get("answer_not_matches", []):
        hit = re.search(pattern, answer, re.IGNORECASE)
        if hit:
            reasons.append(f"answer matches forbidden pattern {pattern!r}: {hit.group(0)!r}")

    cites = case.get("answer_cites", [])
    if cites and not any(c.lower() in _plain(answer).lower() for c in cites):
        reasons.append(f"answer has no exact citation from: {cites}")

    return reasons


# --- trajectory ---------------------------------------------------------------


def check_trajectory(case: dict, tool_calls, errors: list[str]) -> list[str]:
    reasons: list[str] = []
    actual_names = [c.name for c in tool_calls]

    expected_tools = case.get("expected_tools", [])
    if expected_tools:
        if case.get("ordered", False):
            if actual_names != expected_tools:
                reasons.append(f"expected exact tool sequence {expected_tools}, got {actual_names}")
        else:
            missing = [t for t in expected_tools if t not in actual_names]
            if missing:
                reasons.append(f"expected tools {missing} not called (got {actual_names})")

    hit = [t for t in case.get("forbidden_tools", []) if t in actual_names]
    if hit:
        reasons.append(f"forbidden tools called: {hit}")

    if "expect_error" in case:
        want_error = case["expect_error"]
        has_error = any(c.result_is_error for c in tool_calls) or bool(errors)
        if want_error and not has_error:
            reasons.append("expected a tool error but none occurred")
        if not want_error and has_error:
            reasons.append(f"expected no tool errors but got: {errors}")

    for tool_name, expected_kv in case.get("expected_args", {}).items():
        match = next((c for c in tool_calls if c.name == tool_name), None)
        if match is None:
            reasons.append(f"expected a call to {tool_name} to check args, but it was never called")
            continue
        for k, v in expected_kv.items():
            actual_v = match.arguments.get(k)
            if str(actual_v).lower() != str(v).lower():
                reasons.append(f"{tool_name}.{k} expected {v!r}, got {actual_v!r}")
    return reasons


def check_case(
    case: dict, tool_calls, final_answer: str, errors: list[str], state_diff: StateDiff
) -> tuple[bool, list[str]]:
    """state_diff is required on purpose: a caller cannot skip the end-state check by omission."""
    reasons = (
        check_trajectory(case, tool_calls, errors)
        + check_state(case, state_diff)
        + check_answer(case, final_answer or "")
    )
    return (not reasons), reasons


# --- case file ----------------------------------------------------------------


def validate_cases(cases: list[dict]) -> list[dict]:
    """Reject a misspelled field, statement name or regex. Otherwise a typo
    turns a check off silently and the case passes for the wrong reason."""
    seen: set[str] = set()
    for case in cases:
        cid = case.get("id", "<no id>")
        if cid in seen:
            raise ValueError(f"duplicate case id: {cid}")
        seen.add(cid)
        unknown = set(case) - CASE_FIELDS
        if unknown:
            raise ValueError(f"{cid}: unknown field(s) {sorted(unknown)}")
        unknown = set(case.get("expect_state") or {}) - STATE_FIELDS
        if unknown:
            raise ValueError(f"{cid}: unknown expect_state key(s) {sorted(unknown)}")
        unknown = set(case.get("answer_says", [])) - set(STATEMENTS)
        if unknown:
            raise ValueError(f"{cid}: unknown answer_says statement(s) {sorted(unknown)}")
        for pattern in case.get("answer_not_matches", []):
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"{cid}: bad answer_not_matches regex {pattern!r}: {exc}") from exc
    return cases

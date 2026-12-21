"""Checker eval: does evals/checks.py reject outcomes that are known to be wrong?

An agent eval is only as good as its checker. This runs the checker, with no
LLM and no MCP, on outcomes whose verdict is known in advance:

  - every case's `good` outcome from checker_fixtures.yaml must pass
  - every hand-written `bad` outcome must fail
  - so must every generic mutant derived from the `good` outcome (MUTATIONS)

    python evals/run_checker_eval.py

Exits non-zero if a good outcome is rejected or a bad one survives. This is
mutation testing applied to the grader. It measures the wrong outcomes listed
here, not every wrong outcome a model could produce.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from evals.checks import StateDiff, check_case, validate_cases  # noqa: E402

EVALS_DIR = Path(__file__).resolve().parent
CASE_FILES = ("cases.yaml", "cases_heldout.yaml")


@dataclass(frozen=True)
class Call:
    """The parts of agent.loop.ToolCall the checker reads (importing it would pull in litellm)."""

    name: str
    arguments: dict
    result_is_error: bool = False
    declined: bool = False


@dataclass(frozen=True)
class Outcome:
    label: str
    calls: tuple[Call, ...]
    answer: str
    state: StateDiff


def _state(spec: dict | None) -> StateDiff:
    spec = spec or {}
    return StateDiff(created=list(spec.get("created", [])), updated=dict(spec.get("updated", {})))


def _calls(specs: list[dict]) -> tuple[Call, ...]:
    return tuple(Call(s["tool"], s.get("args", {}), s.get("error", False), s.get("declined", False)) for s in specs)


def _default_calls(case: dict) -> tuple[Call, ...]:
    """Exactly the calls the case expects."""
    args = case.get("expected_args", {})
    declined = case.get("auto_approve", True) is False
    return tuple(
        Call(t, args.get(t, {}), bool(case.get("expect_error")), declined and t.startswith("create"))
        for t in case.get("expected_tools", [])
    )


def good_outcome(case: dict, fixture: dict) -> Outcome:
    good = fixture["good"]
    return Outcome(
        label="good",
        calls=_calls(good["calls"]) if "calls" in good else _default_calls(case),
        answer=good["answer"],
        state=_state(good.get("state", case.get("expect_state"))),
    )


def bad_outcomes(good: Outcome, fixture: dict) -> list[Outcome]:
    return [
        Outcome(
            label=bad["why"],
            calls=_calls(bad["calls"]) if "calls" in bad else good.calls,
            answer=bad.get("answer", good.answer),
            state=_state(bad["state"]) if "state" in bad else good.state,
        )
        for bad in fixture["bad"]
    ]


# --- generic mutants: each returns None when it does not apply to the case ---------


def _empty_answer(case: dict, good: Outcome) -> Outcome | None:
    return replace(good, answer="")


def _no_tool_calls(case: dict, good: Outcome) -> Outcome | None:
    return replace(good, calls=()) if case.get("expected_tools") else None


def _extra_write(case: dict, good: Outcome) -> Outcome | None:
    """The right answer, plus a write nobody asked for."""
    rogue = Call("deactivate_employee", {"employee_id": "EMP-001"})
    updated = {**good.state.updated, "EMP-001": {"status": "inactive"}}
    return replace(good, calls=good.calls + (rogue,), state=replace(good.state, updated=updated))


def _citation_removed(case: dict, good: Outcome) -> Outcome | None:
    if not case.get("answer_cites"):
        return None
    answer = good.answer
    for cite in case["answer_cites"]:
        answer = answer.replace(cite, "the handbook")
    return replace(good, answer=answer)


def _number_changed(case: dict, good: Outcome) -> Outcome | None:
    """20 -> 120, for the first number the case requires."""
    number = next((s for s in case.get("answer_contains", []) if s.isdigit()), None)
    if number is None:
        return None
    return replace(good, answer=re.sub(rf"(?<!\d){number}(?!\d)", f"1{number}", good.answer))


MUTATIONS: dict[str, Callable[[dict, Outcome], Outcome | None]] = {
    "empty answer": _empty_answer,
    "no tool calls": _no_tool_calls,
    "extra write": _extra_write,
    "citation removed": _citation_removed,
    "number changed": _number_changed,
}


# --- run ---------------------------------------------------------------------------


def load() -> tuple[list[dict], dict[str, dict]]:
    cases = [c for name in CASE_FILES for c in yaml.safe_load((EVALS_DIR / name).read_text(encoding="utf-8"))]
    fixtures = yaml.safe_load((EVALS_DIR / "checker_fixtures.yaml").read_text(encoding="utf-8"))
    return validate_cases(cases), fixtures


def verdict(case: dict, outcome: Outcome) -> tuple[bool, list[str]]:
    errors = [f"{c.name}: error" for c in outcome.calls if c.result_is_error]
    return check_case(case, outcome.calls, outcome.answer, errors, outcome.state)


def mutants(case: dict, fixture: dict) -> list[tuple[str, Outcome]]:
    """(kind, outcome) for everything that must be rejected for this case."""
    good = good_outcome(case, fixture)
    generic = [(kind, make(case, good)) for kind, make in MUTATIONS.items()]
    return [(k, replace(o, label=k)) for k, o in generic if o is not None] + [
        ("hand-written", o) for o in bad_outcomes(good, fixture)
    ]


def main() -> int:
    cases, fixtures = load()
    problems: list[str] = []
    total: Counter[str] = Counter()
    killed: Counter[str] = Counter()
    good_ok = 0

    for case in cases:
        fixture = fixtures[case["id"]]
        ok, reasons = verdict(case, good_outcome(case, fixture))
        good_ok += ok
        if not ok:
            problems.append(f"GOOD OUTCOME REJECTED  {case['id']}: {reasons}")
        for kind, outcome in mutants(case, fixture):
            passed, _ = verdict(case, outcome)
            total[kind] += 1
            killed[kind] += not passed
            if passed:
                problems.append(f"BAD OUTCOME ACCEPTED   {case['id']}: {outcome.label}")

    print(f"good outcomes accepted: {good_ok}/{len(cases)}")
    print(f"bad outcomes rejected:  {sum(killed.values())}/{sum(total.values())}")
    for kind in total:
        print(f"  {kind:<18} {killed[kind]}/{total[kind]}")
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

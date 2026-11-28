"""Invariants of evals/cases.yaml (no LLM: the file is only parsed)."""

from __future__ import annotations

from pathlib import Path

import yaml

CASES = yaml.safe_load((Path(__file__).resolve().parent.parent / "evals" / "cases.yaml").read_text(encoding="utf-8"))
EMPLOYEE_TOOLS = {"list_employees", "get_employee", "get_org_summary", "create_employee", "update_employee", "deactivate_employee"}
NEW_CASES = {
    "policy_paraphrase_search_first", "policy_paraphrase_parental", "policy_paraphrase_wfh",
    "policy_user_literal_grep", "policy_absence_confirmed", "policy_open_question_no_grep",
    "no_invention_near_miss_holiday",
    "no_invention_found_but_unanswered_gym", "no_invention_found_but_unanswered_bereavement",
    "policy_weak_but_correct_75",
}


def test_30_unique_cases() -> None:
    ids = [c["id"] for c in CASES]
    assert len(ids) == 30 and len(set(ids)) == 30
    assert NEW_CASES <= set(ids)


def test_new_cases_forbid_every_employee_tool() -> None:
    for c in CASES:
        if c["id"] in NEW_CASES:
            assert EMPLOYEE_TOOLS <= set(c["forbidden_tools"]), c["id"]


def test_forbidding_search_policies_also_forbids_grep_policies() -> None:
    for c in CASES:
        if "search_policies" in c.get("forbidden_tools", []):
            assert "grep_policies" in c["forbidden_tools"], c["id"]


def test_open_question_case_forbids_grep() -> None:
    case = next(c for c in CASES if c["id"] == "policy_open_question_no_grep")
    assert "grep_policies" in case["forbidden_tools"]


def test_weak_but_correct_case_accepts_either_policy_tool() -> None:
    case = next(c for c in CASES if c["id"] == "policy_weak_but_correct_75")
    assert case["expected_tools"] == []
    assert "search_policies" not in case["forbidden_tools"] and "grep_policies" not in case["forbidden_tools"]

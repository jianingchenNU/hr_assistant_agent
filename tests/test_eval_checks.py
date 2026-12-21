"""evals/checks.py and the checker eval that measures it. No LLM, no MCP."""

from __future__ import annotations

import json
import re

import pytest

from evals import checks
from evals import run_checker_eval as checker_eval
from evals.checks import StateDiff, check_answer, check_state, contains, diff_state, load_records, validate_cases

SEED = {
    "EMP-001": {"employee_id": "EMP-001", "title": "VP", "manager_id": None, "skills": [], "updated_at": "t0"},
    "EMP-002": {"employee_id": "EMP-002", "title": "COO", "manager_id": "EMP-001", "skills": ["ops"], "updated_at": "t0"},
}


# --- the checker eval itself -----------------------------------------------------


def test_every_case_has_a_good_and_a_bad_outcome() -> None:
    cases, fixtures = checker_eval.load()
    assert set(fixtures) == {c["id"] for c in cases}
    assert all(f["good"] and f["bad"] for f in fixtures.values())


def test_checker_accepts_every_good_and_rejects_every_bad_outcome(capsys) -> None:
    assert checker_eval.main() == 0, capsys.readouterr().out


@pytest.mark.parametrize("layer", ["check_trajectory", "check_state", "check_answer"])
def test_checker_eval_fails_when_a_layer_is_switched_off(monkeypatch, layer) -> None:
    """The checker eval must be able to fail, or 100% means nothing."""
    monkeypatch.setattr(checks, layer, lambda *a, **k: [])
    assert checker_eval.main() == 1


# --- end state -------------------------------------------------------------------


def test_unchanged_file_is_an_empty_diff(tmp_path) -> None:
    path = tmp_path / "employees.json"
    path.write_text(json.dumps(list(SEED.values())), encoding="utf-8")
    assert not diff_state(SEED, load_records(path))


def test_diff_reports_changes_and_ignores_server_fields() -> None:
    after = {
        "EMP-001": {**SEED["EMP-001"], "title": "CTO", "updated_at": "t1"},
        "EMP-002": {**SEED["EMP-002"], "manager_id": None, "skills": [], "updated_at": "t1"},
        "EMP-003": {"employee_id": "EMP-003", "title": "New", "location": None, "created_at": "t1", "updated_at": "t1"},
    }
    diff = diff_state(SEED, after)
    assert diff.updated == {"EMP-001": {"title": "CTO"}, "EMP-002": {"manager_id": None, "skills": None}}
    assert diff.created == [{"title": "New"}]
    assert diff.removed == []


def test_a_case_without_expect_state_forbids_any_change() -> None:
    assert check_state({}, StateDiff()) == []
    assert check_state({}, StateDiff(updated={"EMP-001": {"status": "inactive"}}))
    assert check_state({}, StateDiff(removed=["EMP-001"]))


def test_creating_the_expected_record_twice_fails() -> None:
    record = {"full_name": "A"}
    case = {"expect_state": {"created": [record]}}
    assert check_state(case, StateDiff(created=[record])) == []
    assert check_state(case, StateDiff(created=[record, record]))


# --- final answer ----------------------------------------------------------------


@pytest.mark.parametrize("text", ["20 days", "(20)", "**20**", "20.", "up to 20, then"])
def test_a_number_matches_as_a_whole_number(text) -> None:
    assert contains(text, "20")


@pytest.mark.parametrize("text", ["120 days", "2026", "20,000", "1.20", "20.5", "3,20"])
def test_a_number_does_not_match_inside_another(text) -> None:
    assert not contains(text, "20")


def test_words_still_match_as_substrings() -> None:
    assert contains("Business travel Meals", "meal")


def test_citation_must_be_exact_but_may_carry_markdown() -> None:
    case = {"answer_cites": ["expenses.md § 4. Travel"]}
    assert check_answer(case, "$75 (**expenses.md**  § 4. Travel)") == []
    assert check_answer(case, "$75 (expenses.md)")
    assert check_answer(case, "$75 (expenses.md § 5. Non-Reimbursable Items)")


SAYS = {
    "not_covered": [
        "The handbook doesn't cover bereavement leave.",
        "Pets are not mentioned anywhere in the employee handbook.",
        "I couldn't find anything about gym memberships in the handbook.",
        "The Acme handbook does not have a policy regarding tuition.",
        "Unfortunately, the handbook is silent on holidays.",
        "The handbook doesn’t say anything about bereavement.",
        "The handbook does not explicitly state how much notice you must give.",
        "None of the passages answer this question.",
    ],
    "no_such_employee": [
        "There are no employees matching that name.",
        "I was unable to find a profile for Owen Castillo.",
        "Zara Ahmed was not found in the employee system.",
        "EMP-999 doesn't exist in the system.",
        "I don't have any record of an employee named Owen Castillo.",
    ],
    "not_on_record": [
        "Phone numbers are not tracked in the system.",
        "There's no phone number on file for Asha Reddy.",
        "Emergency contact information is not part of the employee record.",
    ],
    "email_taken": [
        "A record with that email already exists.",
        "That address is already being used by another active employee.",
        "I couldn't create this record because the email belongs to another active employee.",
    ],
}
DOES_NOT_SAY = {
    "not_covered": ["You get 5 bereavement days. This does not count against PTO.", "Pets are fine, no problem."],
    "no_such_employee": ["Zara Ahmed is a Recruiter in HR."],
    "not_on_record": ["Her emergency contact is Imran Khan."],
    "email_taken": ["Done, the record is in place."],
}


@pytest.mark.parametrize("name, text", [(n, t) for n, texts in SAYS.items() for t in texts])
def test_statement_accepts_different_wordings(name, text) -> None:
    assert re.search(checks.STATEMENTS[name], text, re.IGNORECASE)


@pytest.mark.parametrize("name, text", [(n, t) for n, texts in DOES_NOT_SAY.items() for t in texts])
def test_statement_rejects_unrelated_text(name, text) -> None:
    assert not re.search(checks.STATEMENTS[name], text, re.IGNORECASE)


# --- case file validation --------------------------------------------------------


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"answer_contain": ["20"]}, "unknown field"),
        ({"expect_state": {"create": []}}, "unknown expect_state key"),
        ({"answer_says": ["not_coverd"]}, "unknown answer_says"),
        ({"answer_not_matches": ["("]}, "bad answer_not_matches regex"),
    ],
)
def test_a_typo_in_a_case_is_an_error_not_a_skipped_check(bad, message) -> None:
    with pytest.raises(ValueError, match=message):
        validate_cases([{"id": "x", **bad}])


def test_duplicate_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate case id"):
        validate_cases([{"id": "x"}, {"id": "x"}])

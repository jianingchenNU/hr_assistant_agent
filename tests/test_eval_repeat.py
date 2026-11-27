"""evals/run_evals.py --repeat aggregation (finding 8). Pure functions only:
no LLM call, no MCP subprocess, no case is ever executed."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parent.parent / "evals" / "run_evals.py"
_spec = importlib.util.spec_from_file_location("run_evals_under_test", _PATH)
run_evals = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run_evals  # @dataclass resolves annotations via sys.modules
_spec.loader.exec_module(run_evals)


def _r(case_id: str, passed: bool, reason: str = "boom") -> "run_evals.CaseResult":
    return run_evals.CaseResult(
        case_id=case_id, passed=passed, reasons=[] if passed else [reason], expected_tools=[], actual_tools=[]
    )


def test_all_runs_pass_exits_zero() -> None:
    summaries = run_evals.summarize_repeats(
        {"a": [_r("a", True)] * 3, "b": [_r("b", True)] * 3}
    )
    assert [(s.case_id, s.passes, s.runs) for s in summaries] == [("a", 3, 3), ("b", 3, 3)]
    assert run_evals.repeat_exit_code(summaries) == 0
    assert "passed 3/3" in run_evals._render_repeat_table(summaries)


def test_one_flaky_run_fails_the_gate() -> None:
    summaries = run_evals.summarize_repeats(
        {
            "stable": [_r("stable", True)] * 3,
            "flaky": [_r("flaky", True), _r("flaky", False, "expected tools ['x'] not called"), _r("flaky", True)],
        }
    )
    flaky = summaries[1]
    assert (flaky.passes, flaky.runs, flaky.all_passed) == (2, 3, False)
    assert flaky.failed_runs == [(2, ["expected tools ['x'] not called"])]
    assert run_evals.repeat_exit_code(summaries) == 1  # pass^k, not majority vote

    table = run_evals._render_repeat_table(summaries)
    assert "passed 2/3" in table
    assert "run 2: expected tools ['x'] not called" in table
    assert "1/2 cases passed all 3 runs" in table


def test_no_cases_is_not_a_pass() -> None:
    assert run_evals.repeat_exit_code([]) == 1


def test_repeat_flag_defaults_to_one_and_rejects_zero(capsys) -> None:
    assert run_evals._parse_args([]).repeat == 1
    assert run_evals._parse_args(["--repeat", "5"]).repeat == 5
    assert run_evals._parse_args(["--dry-run"]).dry_run is True
    with pytest.raises(SystemExit):
        run_evals._parse_args(["--repeat", "0"])
    assert "--repeat must be >= 1" in capsys.readouterr().err

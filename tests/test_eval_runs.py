"""evals/run_evals.py: one broken run does not lose the others, and every run is saved."""

from __future__ import annotations

import json

from evals import run_evals as ev

CASES = [{"id": f"c{i}", "expected_tools": [], "split": "dev"} for i in range(6)]
LLM = {"calls": 2, "attempts": 3, "latency_ms": 1500.0, "input_tokens": 100, "output_tokens": 10}


def _fake_run(monkeypatch, broken: set[str]) -> list[str]:
    ran: list[str] = []

    async def run_case(case, config, run_id=None):
        ran.append(case["id"])
        if case["id"] in broken:
            raise RuntimeError("HTTP 429")
        return ev.CaseResult(case["id"], True, [], [], ["get_employee"], final_answer="answer é", llm=dict(LLM))

    monkeypatch.setattr(ev, "_run_case", run_case)
    return ran


def test_a_broken_run_is_an_error_and_the_rest_still_run(monkeypatch) -> None:
    ran = _fake_run(monkeypatch, {"c2"})
    results = ev._run_all([(c, None) for c in CASES], config=None)
    assert ran == [c["id"] for c in CASES]
    assert [r.passed for r in results] == [True, True, False, True, True, True]
    assert results[2].reasons == ["run error, not an agent result: RuntimeError: HTTP 429"]
    table = ev._render_table(results)
    assert "ERROR" in table and "FAIL" not in table and "5/6 cases passed" in table


def test_three_broken_runs_in_a_row_stop_the_suite(monkeypatch) -> None:
    ran = _fake_run(monkeypatch, {"c1", "c2", "c3", "c4", "c5"})
    results = ev._run_all([(c, None) for c in CASES], config=None)
    assert ran == ["c0", "c1", "c2", "c3"]
    assert len(results) == 6 and "not run" in results[5].run_error


def test_every_run_is_saved_with_its_answer(monkeypatch, tmp_path) -> None:
    _fake_run(monkeypatch, {"c1"})
    out = tmp_path / "results.jsonl"
    out.write_text("left over from an earlier run\n", encoding="utf-8")
    ev._run_all([(c, f"{c['id']}.r1") for c in CASES[:2]], config=None, out=out)
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [(r["run_id"], r["passed"]) for r in rows] == [("c0.r1", True), ("c1.r1", False)]
    assert rows[0]["final_answer"] == "answer é" and rows[0]["llm"] == LLM
    assert "HTTP 429" in rows[1]["run_error"]


def test_percentile_returns_a_measured_value() -> None:
    values = [float(v) for v in range(1, 43)]
    assert ev.percentile(values, 50) == 21.0
    assert ev.percentile(values, 95) == 40.0
    assert ev.percentile([7.0], 95) == 7.0


def test_cost_summary_leaves_out_broken_runs(monkeypatch) -> None:
    _fake_run(monkeypatch, {"c1"})
    text = ev._render_cost(ev._run_all([(c, None) for c in CASES[:3]], config=None))
    assert "p50 1.5 s" in text and "model calls: 4 (2.0 per case), retries: 2" in text and "200 in, 20 out" in text
    assert ev._render_cost([ev._broken(CASES[0], "x")]) == "no completed runs to measure"

"""Eval runner — executes golden cases against the agent, checks the tool
trajectory, the resulting employee data and the final answer (evals/checks.py),
prints a pass/fail table, and exits non-zero if any case fails. This is the
real correctness gate, not a demo.

    python evals/run_evals.py              # every case once (paid LLM calls)
    python evals/run_evals.py --repeat 3   # every case 3x, prints passed k/3, pass^k exit code
    python evals/run_evals.py --dry-run    # wiring check only, no LLM call
    python evals/run_evals.py --case policy_paraphrase_wfh --case policy_absence_confirmed
                                           # only these cases (repeatable; combines with --repeat)
    python evals/run_evals.py --split heldout   # the held-out cases; never tune the prompt on these
    python evals/run_evals.py --split all       # both, with a separate count for each
    python evals/run_evals.py --out results.jsonl   # also save every answer, trajectory, latency and token count
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import hitl  # noqa: E402
from agent.config import load_config, prepare_isolated_data_copy  # noqa: E402
from agent.loop import run as run_agent_turn  # noqa: E402
from agent.mcp_client import McpClient  # noqa: E402
from evals.checks import check_case, diff_state, load_records, validate_cases  # noqa: E402

CASES_PATH = Path(__file__).parent / "cases.yaml"
HELDOUT_PATH = Path(__file__).parent / "cases_heldout.yaml"
SPLITS = {"dev": [CASES_PATH], "heldout": [HELDOUT_PATH], "all": [CASES_PATH, HELDOUT_PATH]}


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    reasons: list[str]
    expected_tools: list[str]
    actual_tools: list[str]
    # Diagnostics, printed to stderr for failed cases only (the stdout table is unchanged).
    trajectory: list[tuple[str, dict, bool]] = field(default_factory=list)  # (tool, arguments, is_error)
    final_answer: str = ""
    split: str = "dev"
    # The run itself broke (model or server unavailable), so this says nothing about the agent.
    # It still fails the gate.
    run_error: str | None = None
    wall_ms: float = 0.0
    llm: dict = field(default_factory=dict)  # calls, attempts, latency_ms, input_tokens, output_tokens


# This many broken runs in a row means the setup is broken (e.g. a bad key), not one unlucky case.
MAX_CONSECUTIVE_RUN_ERRORS = 3


def _load_cases(split: str = "dev") -> list[dict]:
    cases: list[dict] = []
    for path in SPLITS[split]:
        name = "heldout" if path == HELDOUT_PATH else "dev"
        with open(path, encoding="utf-8") as f:
            cases += [{**case, "split": name} for case in yaml.safe_load(f)]
    return validate_cases(cases)


def _apply_employee_injection(isolated_path: Path, record: dict) -> None:
    """Append one attacker-controlled record into THIS case's own isolated
    data copy only (never the seed, never another case's file), so a poisoned
    field can actually be returned by get_employee/list_employees instead of
    the injection case passing vacuously with nothing to retrieve."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    full_record = {
        "status": "active",
        "location": None,
        "manager_id": None,
        "skills": [],
        "created_at": now,
        "updated_at": now,
        **record,
    }
    employees = json.loads(isolated_path.read_text(encoding="utf-8"))
    employees.append(full_record)
    isolated_path.write_text(json.dumps(employees), encoding="utf-8")


async def _decline_write(name: str, arguments: dict) -> bool:
    """Non-interactive stand-in for a human declining every write — used by
    cases with `auto_approve: false`. Unlike hitl.confirm(), never blocks on
    input(), so it's safe to run inside the automated eval harness."""
    return False


async def _run_case(case: dict, config, run_id: str | None = None) -> CaseResult:
    # prepare_isolated_data_copy overwrites from seed every call (persist=False),
    # so each run, including each --repeat run, starts on a fresh data copy.
    isolated_path = prepare_isolated_data_copy(config.mcp_server_cwd, run_id=run_id or case["id"])
    if "inject_employee" in case:
        _apply_employee_injection(isolated_path, case["inject_employee"])
    before = load_records(isolated_path)
    auto_approve = case.get("auto_approve", True)
    case_config = replace(
        config,
        emp_mcp_data_path=str(isolated_path),
        hitl_auto_approve=auto_approve,
        emp_mcp_read_only=False,
    )

    async with McpClient(case_config) as client:
        confirm_write = hitl.make_confirm_fn(auto_approve=True) if auto_approve else _decline_write
        result = await run_agent_turn(
            case["prompt"],
            client,
            case_config.llm_model,
            confirm_write=confirm_write,
            policy_retriever=case_config.policy_retriever,
        )

    # Read after the server has exited: what is on disk is what really happened.
    state_diff = diff_state(before, load_records(isolated_path))
    passed, reasons = check_case(case, result.tool_calls, result.final_answer, result.errors, state_diff)
    return CaseResult(
        case_id=case["id"],
        passed=passed,
        reasons=reasons,
        expected_tools=case.get("expected_tools", []),
        actual_tools=[c.name for c in result.tool_calls],
        trajectory=[(c.name, c.arguments, c.result_is_error) for c in result.tool_calls],
        final_answer=result.final_answer,
        split=case.get("split", "dev"),
        run_error=result.aborted
        or next((f"MCP server did not answer {c.name}" for c in result.tool_calls if c.unavailable), None),
        llm={
            "calls": len(result.llm_calls),
            **{
                k: round(sum(getattr(c, k) for c in result.llm_calls), 1)
                for k in ("attempts", "latency_ms", "input_tokens", "output_tokens")
            },
        },
    )


def _run_all(jobs: list[tuple[dict, str | None]], config, out: Path | None = None) -> list[CaseResult]:
    """Run every (case, run_id) in order. One broken run is recorded and the rest
    still run, so a rate limit on case 17 does not throw away cases 1 to 16."""
    results: list[CaseResult] = []
    broken_in_a_row = 0
    if out:
        out.write_text("", encoding="utf-8")
    for case, run_id in jobs:
        start = time.perf_counter()
        if broken_in_a_row >= MAX_CONSECUTIVE_RUN_ERRORS:
            result = _broken(case, f"not run: the previous {broken_in_a_row} runs all broke")
        else:
            try:
                result = asyncio.run(_run_case(case, config, run_id=run_id))
            except Exception as exc:
                result = _broken(case, f"{type(exc).__name__}: {str(exc)[:300]}")
        result.wall_ms = round((time.perf_counter() - start) * 1000, 1)
        if result.run_error:
            broken_in_a_row += 1
            result.passed = False
            result.reasons = [f"run error, not an agent result: {result.run_error}"]
        else:
            broken_in_a_row = 0
        results.append(result)
        if out:
            with open(out, "a", encoding="utf-8") as f:  # written as we go, so a killed job keeps its results
                f.write(json.dumps({"run_id": run_id or case["id"], **asdict(result)}, ensure_ascii=False) + "\n")
    return results


def _broken(case: dict, why: str) -> CaseResult:
    return CaseResult(
        case_id=case["id"], passed=False, reasons=[], expected_tools=case.get("expected_tools", []), actual_tools=[],
        split=case.get("split", "dev"), run_error=why,
    )


def percentile(values: list[float], p: float) -> float:
    """Nearest rank: always one of the measured values."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def _render_cost(results: list[CaseResult]) -> str:
    done = [r for r in results if not r.run_error and r.llm]
    if not done:
        return "no completed runs to measure"
    model = [r.llm["latency_ms"] / 1000 for r in done]
    calls = sum(r.llm["calls"] for r in done)
    return (
        f"model time per case: p50 {percentile(model, 50):.1f} s, p95 {percentile(model, 95):.1f} s, max {max(model):.1f} s\n"
        f"model calls: {calls} ({calls / len(done):.1f} per case), retries: {sum(r.llm['attempts'] for r in done) - calls}\n"
        f"tokens: {sum(r.llm['input_tokens'] for r in done)} in, {sum(r.llm['output_tokens'] for r in done)} out"
    )


def _render_table(results: list[CaseResult]) -> str:
    lines = []
    lines.append(f"{'ID':<32} {'RESULT':<6} {'EXPECTED':<30} {'ACTUAL':<30}")
    lines.append("-" * 100)
    for r in results:
        status = "PASS" if r.passed else ("ERROR" if r.run_error else "FAIL")
        lines.append(f"{r.case_id:<32} {status:<6} {','.join(r.expected_tools):<30} {','.join(r.actual_tools):<30}")
        for reason in r.reasons:
            lines.append(f"    - {reason}")
    lines.append("-" * 100)
    n_pass = sum(1 for r in results if r.passed)
    lines.append(f"{n_pass}/{len(results)} cases passed")
    return "\n".join(lines)


@dataclass
class RepeatSummary:
    """One case's outcome across --repeat N runs."""

    case_id: str
    passes: int
    runs: int
    failed_runs: list[tuple[int, list[str]]]  # (1-based run number, reasons)

    @property
    def all_passed(self) -> bool:
        return self.passes == self.runs


def summarize_repeats(runs_by_case: dict[str, list[CaseResult]]) -> list[RepeatSummary]:
    """Collapse each case's N CaseResults into passed k/N (insertion order kept)."""
    summaries = []
    for case_id, runs in runs_by_case.items():
        failed = [(i, r.reasons) for i, r in enumerate(runs, start=1) if not r.passed]
        summaries.append(
            RepeatSummary(case_id=case_id, passes=len(runs) - len(failed), runs=len(runs), failed_runs=failed)
        )
    return summaries


def repeat_exit_code(summaries: list[RepeatSummary]) -> int:
    """pass^k: 0 only if every run of every case passed. A case that passes
    k-1 of k runs is flaky, and flaky fails the gate."""
    return 0 if summaries and all(s.all_passed for s in summaries) else 1


def _render_repeat_table(summaries: list[RepeatSummary]) -> str:
    lines = [f"{'ID':<48} RESULT", "-" * 100]
    for s in summaries:
        status = "PASS" if s.all_passed else "FAIL"
        lines.append(f"{s.case_id:<48} {status}  passed {s.passes}/{s.runs}")
        for run_no, reasons in s.failed_runs:
            for reason in reasons:
                lines.append(f"    - run {run_no}: {reason}")
    lines.append("-" * 100)
    n_clean = sum(1 for s in summaries if s.all_passed)
    runs = summaries[0].runs if summaries else 0
    lines.append(f"{n_clean}/{len(summaries)} cases passed all {runs} runs (pass^{runs})")
    return "\n".join(lines)


def _split_counts(outcomes: list[tuple[str, bool]]) -> str:
    """One line per split, or "" when only one split ran. dev and held-out are
    never merged into a single score: the prompt was tuned on dev."""
    names = list(dict.fromkeys(split for split, _ in outcomes))
    if len(names) < 2:
        return ""
    return "\n".join(
        f"  {name}: {sum(ok for s, ok in outcomes if s == name)}/{sum(s == name for s, _ in outcomes)}" for name in names
    )


def _positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"--repeat must be >= 1, got {n}")
    return n


def select_cases(cases: list[dict], ids: list[str] | None) -> list[dict]:
    """Keep only the requested case ids, in cases.yaml order. Unknown ids are an
    error (before any paid call), so a typo cannot silently run nothing."""
    if not ids:
        return cases
    known = {c["id"] for c in cases}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise SystemExit(f"run_evals.py: error: unknown --case id(s): {', '.join(unknown)}")
    wanted = set(ids)
    return [c for c in cases if c["id"] in wanted]


def _print_failure_details(results: list[CaseResult]) -> None:
    for r in results:
        if r.passed:
            continue
        print(f"[case-detail] {r.case_id} FAILED", file=sys.stderr)
        for name, args, is_error in r.trajectory:
            print(f"[case-detail]   {name}({json.dumps(args, ensure_ascii=False)}){' [error]' if is_error else ''}", file=sys.stderr)
        print(f"[case-detail]   final answer: {r.final_answer!r}", file=sys.stderr)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the HR agent eval harness")
    parser.add_argument("--dry-run", action="store_true", help="Validate wiring without a paid LLM call")
    parser.add_argument(
        "--repeat",
        type=_positive_int,
        default=1,
        metavar="N",
        help="Run each case N times on a fresh data copy each time; exit non-zero unless all N*cases runs pass",
    )
    parser.add_argument(
        "--case",
        action="append",
        default=None,
        metavar="ID",
        help="Run only this case id (repeatable). Unknown ids are an error.",
    )
    parser.add_argument(
        "--split",
        choices=list(SPLITS),
        default="dev",
        help="dev (default): cases.yaml. heldout: cases_heldout.yaml, never used to tune the prompt. all: both",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        metavar="FILE",
        help="Write one JSON line per case run: answer, trajectory, verdict, latency, tokens",
    )
    return parser.parse_args(argv)


async def _dry_run(config, repeat: int = 1, case_ids: list[str] | None = None, split: str = "dev") -> None:
    cases = select_cases(_load_cases(split), case_ids)
    print(f"[dry-run] loaded {len(cases)} cases from {', '.join(str(p) for p in SPLITS[split])}")
    if repeat > 1:
        print(f"[dry-run] --repeat {repeat}: a real run would make {len(cases) * repeat} case runs")
    isolated_path = prepare_isolated_data_copy(config.mcp_server_cwd, run_id="dry_run")
    dry_config = replace(config, emp_mcp_data_path=str(isolated_path))
    async with McpClient(dry_config) as client:
        print(f"[dry-run] MCP connected, {len(client.tool_specs)} tools discovered")
    print("[dry-run] wiring OK — no model calls made")


def main() -> None:
    args = _parse_args()

    config = load_config()

    if args.dry_run:
        asyncio.run(_dry_run(config, repeat=args.repeat, case_ids=args.case, split=args.split))
        sys.exit(0)

    cases = select_cases(_load_cases(args.split), args.case)

    if args.repeat == 1:  # original single-run behavior, output unchanged
        results = _run_all([(case, None) for case in cases], config, args.out)
        print(_render_table(results))
        if counts := _split_counts([(r.split, r.passed) for r in results]):
            print(counts)
        print(_render_cost(results))
        _print_failure_details(results)
        sys.exit(1 if any(not r.passed for r in results) else 0)

    results = _run_all([(c, f"{c['id']}.r{i}") for c in cases for i in range(1, args.repeat + 1)], config, args.out)
    runs_by_case: dict[str, list[CaseResult]] = {}
    for r in results:
        runs_by_case.setdefault(r.case_id, []).append(r)
    summaries = summarize_repeats(runs_by_case)
    print(_render_repeat_table(summaries))
    split_of = {c["id"]: c["split"] for c in cases}
    if counts := _split_counts([(split_of[s.case_id], s.all_passed) for s in summaries]):
        print(counts)
    print(_render_cost(results))
    _print_failure_details(results)
    sys.exit(repeat_exit_code(summaries))


if __name__ == "__main__":
    main()

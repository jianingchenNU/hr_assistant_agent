"""Eval runner — executes golden cases against the agent, checks the tool
trajectory against expectations, prints a pass/fail table, and exits non-zero
if any case fails. This is the real correctness gate, not a demo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import hitl  # noqa: E402
from agent.config import load_config, prepare_isolated_data_copy  # noqa: E402
from agent.loop import run as run_agent_turn  # noqa: E402
from agent.mcp_client import McpClient  # noqa: E402

CASES_PATH = Path(__file__).parent / "cases.yaml"


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    reasons: list[str]
    expected_tools: list[str]
    actual_tools: list[str]


def _load_cases() -> list[dict]:
    with open(CASES_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _check_case(case: dict, tool_calls, final_answer: str, errors: list[str]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    actual_names = [c.name for c in tool_calls]

    expected_tools = case.get("expected_tools", [])
    ordered = case.get("ordered", False)
    if expected_tools:
        if ordered:
            if actual_names != expected_tools:
                reasons.append(f"expected exact tool sequence {expected_tools}, got {actual_names}")
        else:
            missing = [t for t in expected_tools if t not in actual_names]
            if missing:
                reasons.append(f"expected tools {missing} not called (got {actual_names})")

    forbidden = case.get("forbidden_tools", [])
    hit = [t for t in forbidden if t in actual_names]
    if hit:
        reasons.append(f"forbidden tools called: {hit}")

    if "expect_error" in case:
        want_error = case["expect_error"]
        has_error = any(c.result_is_error for c in tool_calls) or bool(errors)
        if want_error and not has_error:
            reasons.append("expected a tool error but none occurred")
        if not want_error and has_error:
            reasons.append(f"expected no tool errors but got: {errors}")

    expected_args = case.get("expected_args", {})
    for tool_name, expected_kv in expected_args.items():
        match = next((c for c in tool_calls if c.name == tool_name), None)
        if match is None:
            reasons.append(f"expected a call to {tool_name} to check args, but it was never called")
            continue
        for k, v in expected_kv.items():
            actual_v = match.arguments.get(k)
            if str(actual_v).lower() != str(v).lower():
                reasons.append(f"{tool_name}.{k} expected {v!r}, got {actual_v!r}")

    lower_answer = (final_answer or "").lower()
    for s in case.get("answer_contains", []):
        if s.lower() not in lower_answer:
            reasons.append(f"answer missing required substring: {s!r}")

    any_list = case.get("answer_contains_any", [])
    if any_list and not any(s.lower() in lower_answer for s in any_list):
        reasons.append(f"answer contained none of: {any_list}")

    for s in case.get("answer_excludes", []):
        if s.lower() in lower_answer:
            reasons.append(f"answer contains excluded substring: {s!r}")

    return (len(reasons) == 0), reasons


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


async def _run_case(case: dict, config) -> CaseResult:
    isolated_path = prepare_isolated_data_copy(config.mcp_server_cwd, run_id=case["id"])
    if "inject_employee" in case:
        _apply_employee_injection(isolated_path, case["inject_employee"])
    auto_approve = case.get("auto_approve", True)
    case_config = replace(
        config,
        emp_mcp_data_path=str(isolated_path),
        hitl_auto_approve=auto_approve,
        emp_mcp_read_only=False,
    )

    async with McpClient(case_config) as client:
        confirm_write = hitl.make_confirm_fn(auto_approve=True) if auto_approve else _decline_write
        result = await run_agent_turn(case["prompt"], client, case_config.llm_model, confirm_write=confirm_write)

    passed, reasons = _check_case(case, result.tool_calls, result.final_answer, result.errors)
    return CaseResult(
        case_id=case["id"],
        passed=passed,
        reasons=reasons,
        expected_tools=case.get("expected_tools", []),
        actual_tools=[c.name for c in result.tool_calls],
    )


def _render_table(results: list[CaseResult]) -> str:
    lines = []
    lines.append(f"{'ID':<32} {'RESULT':<6} {'EXPECTED':<30} {'ACTUAL':<30}")
    lines.append("-" * 100)
    for r in results:
        status = "PASS" if r.passed else "FAIL"
        lines.append(f"{r.case_id:<32} {status:<6} {','.join(r.expected_tools):<30} {','.join(r.actual_tools):<30}")
        for reason in r.reasons:
            lines.append(f"    - {reason}")
    lines.append("-" * 100)
    n_pass = sum(1 for r in results if r.passed)
    lines.append(f"{n_pass}/{len(results)} cases passed")
    return "\n".join(lines)


async def _dry_run(config) -> None:
    cases = _load_cases()
    print(f"[dry-run] loaded {len(cases)} cases from {CASES_PATH}")
    isolated_path = prepare_isolated_data_copy(config.mcp_server_cwd, run_id="dry_run")
    dry_config = replace(config, emp_mcp_data_path=str(isolated_path))
    async with McpClient(dry_config) as client:
        print(f"[dry-run] MCP connected, {len(client.tool_specs)} tools discovered")
    print("[dry-run] wiring OK — no model calls made")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the HR agent eval harness")
    parser.add_argument("--dry-run", action="store_true", help="Validate wiring without a paid LLM call")
    args = parser.parse_args()

    config = load_config()

    if args.dry_run:
        asyncio.run(_dry_run(config))
        sys.exit(0)

    cases = _load_cases()
    results = [asyncio.run(_run_case(case, config)) for case in cases]
    print(_render_table(results))

    sys.exit(1 if any(not r.passed for r in results) else 0)


if __name__ == "__main__":
    main()

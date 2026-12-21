"""Interactive entrypoint: `python cli.py "List active Engineering employees"`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import replace

from agent import hitl
from agent.config import load_config, prepare_isolated_data_copy
from agent.loop import run as run_agent_turn
from agent.mcp_client import McpClient

logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HR Assistant Agent CLI")
    parser.add_argument("prompt", help="Natural language HR request")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="DANGEROUS: auto-approve all writes without a confirmation prompt (for evals/scripted demos only)",
    )
    parser.add_argument(
        "--data",
        dest="data_path",
        default=None,
        help="Reuse an existing isolated data copy instead of creating a fresh one from employees.seed.json",
    )
    return parser.parse_args()


async def _run_once(prompt: str, *, auto_approve: bool, data_path: str | None) -> str:
    config = load_config()
    isolated_path = data_path or str(
        prepare_isolated_data_copy(config.mcp_server_cwd, run_id="default", persist=True)
    )
    auto_approve = auto_approve or config.hitl_auto_approve
    config = replace(config, emp_mcp_data_path=isolated_path)
    note = "" if data_path else " (persists across runs — delete this file to reset to seed data)"
    print(f"[cli] using data copy: {isolated_path}{note}", file=sys.stderr)

    async with McpClient(config) as client:
        confirm_write = hitl.make_confirm_fn(auto_approve)
        result = await run_agent_turn(
            prompt, client, config.llm_model, confirm_write=confirm_write, policy_retriever=config.policy_retriever
        )
        for call in result.tool_calls:
            status = "declined" if call.declined else ("error" if call.result_is_error else "ok")
            print(f"[cli] tool call: {call.name}({call.arguments}) [{status}]", file=sys.stderr)
        tokens = sum(c.input_tokens + c.output_tokens for c in result.llm_calls)
        seconds = sum(c.latency_ms for c in result.llm_calls) / 1000
        print(f"[cli] {len(result.llm_calls)} model calls, {seconds:.1f} s, {tokens} tokens", file=sys.stderr)
        if result.aborted:
            print(f"[cli] stopped early: {result.aborted}", file=sys.stderr)
        return result.final_answer


def main() -> None:
    args = parse_args()
    answer = asyncio.run(_run_once(args.prompt, auto_approve=args.yes, data_path=args.data_path))
    print(answer)


if __name__ == "__main__":
    main()

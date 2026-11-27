"""Agent turn — a hand-written tool-calling loop.

Send the user message + tool specs to the LLM; if it requests a tool, route
it through the HITL gate (anything not on the read allow-list), execute via
the MCP client, feed the result back; repeat until a final answer or the step
cap is hit. Returns the trajectory (ordered tool calls) alongside the final
answer so evals can inspect what actually happened, not just what was said.

The write gate fails closed, in two ways:
  - Allow-list, not deny-list: only tools named in READ_TOOLS skip
    confirmation. Any other MCP tool, including one the server adds later,
    is treated as a write and needs confirm_write to approve it.
  - No callback means no write: if confirm_write is None, every gated call
    is declined (declined=True, zero MCP calls) with HARNESS_BLOCKED_PAYLOAD,
    which says cancelled_by="harness" so it can't be mistaken for a human
    decline (USER_DECLINED_PAYLOAD, cancelled_by="user").
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import litellm

from . import rag
from .mcp_client import McpClient
from .prompts import SYSTEM_PROMPT

# Read allow-list. Every MCP tool NOT listed here goes through the HITL gate.
READ_TOOLS = frozenset({"list_employees", "get_employee", "get_org_summary"})

ConfirmFn = Callable[[str, dict], Awaitable[bool]]

# Fed back to the model when a human declines a gated call at the prompt.
USER_DECLINED_PAYLOAD = {
    "cancelled": True,
    "cancelled_by": "user",
    "reason": (
        "The user was shown a confirmation prompt for this write and chose not to "
        "proceed. This is a deliberate decision, not an error, validation failure, "
        "or system restriction. No MCP call was made and no record was changed. "
        "Do not retry, do not treat this as a failure to diagnose."
    ),
}

# Fed back when no confirm_write callback is configured (fail-closed default).
HARNESS_BLOCKED_PAYLOAD = {
    "cancelled": True,
    "cancelled_by": "harness",
    "reason": (
        "No confirmation channel is configured, so this write was blocked by default. "
        "No MCP call was made and no record was changed. "
        "This is not an error; do not retry."
    ),
}

MAX_STEPS = 6


@dataclass
class ToolCall:
    name: str
    arguments: dict
    result_is_error: bool
    declined: bool = False


@dataclass
class AgentResult:
    final_answer: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _tool_result_message(call_id: str, result: dict | str) -> dict:
    content = result if isinstance(result, str) else json.dumps(result)
    return {"role": "tool", "tool_call_id": call_id, "content": content}


async def run(
    prompt: str,
    client: McpClient,
    model: str,
    confirm_write: ConfirmFn | None = None,
    max_steps: int = MAX_STEPS,
    policy_index: rag.Index | None = None,
    policy_retriever: str = rag.DEFAULT_RETRIEVER,
    policy_top_k: int = rag.DEFAULT_TOP_K,
    policy_min_score: float = rag.MIN_SCORE,
) -> AgentResult:
    if policy_index is None:
        policy_index = rag.load_policy_index(policy_retriever)

    tool_specs = client.tool_specs + [rag.SEARCH_POLICIES_TOOL_SPEC]

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    trajectory: list[ToolCall] = []
    errors: list[str] = []

    for _ in range(max_steps):
        response = await litellm.acompletion(model=model, messages=messages, tools=tool_specs, temperature=0)
        message = response.choices[0].message
        calls = message.tool_calls or []

        if not calls:
            return AgentResult(final_answer=message.content or "", tool_calls=trajectory, errors=errors)

        messages.append(message.model_dump())

        for call in calls:
            name = call.function.name
            detail = None
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError as exc:
                detail = f"{exc.msg} at char {exc.pos}"
            else:
                if not isinstance(args, dict):
                    detail = f"arguments must be a JSON object, got {type(args).__name__}"
            if detail is not None:
                # Never guess arguments: no tool call, no confirm prompt. Hand the
                # error back so the model can re-issue the call.
                trajectory.append(ToolCall(name=name, arguments={}, result_is_error=True))
                errors.append(f"{name}: INVALID_ARGUMENTS_JSON: {detail}")
                messages.append(
                    _tool_result_message(
                        call.id,
                        {
                            "error": "INVALID_ARGUMENTS_JSON",
                            "detail": detail,
                            "instruction": "Re-issue the call with valid JSON arguments.",
                        },
                    )
                )
                continue

            if name == "search_policies":
                result = rag.search_policies_tool_result(
                    args.get("query", ""), policy_index, k=policy_top_k, min_score=policy_min_score
                )
                trajectory.append(ToolCall(name=name, arguments=args, result_is_error=False))
                messages.append(_tool_result_message(call.id, result))
                continue

            if name not in READ_TOOLS:
                if confirm_write is None:
                    decline_payload = HARNESS_BLOCKED_PAYLOAD
                elif not await confirm_write(name, args):
                    decline_payload = USER_DECLINED_PAYLOAD
                else:
                    decline_payload = None
                if decline_payload is not None:
                    trajectory.append(ToolCall(name=name, arguments=args, result_is_error=False, declined=True))
                    messages.append(_tool_result_message(call.id, decline_payload))
                    continue

            result, is_error = await client.call_tool(name, args)
            trajectory.append(ToolCall(name=name, arguments=args, result_is_error=is_error))
            if is_error:
                errors.append(f"{name}: {result}")
            messages.append(_tool_result_message(call.id, result))

    return AgentResult(
        final_answer="(max tool-call steps reached without a final answer)",
        tool_calls=trajectory,
        errors=errors + ["max_steps_exceeded"],
    )

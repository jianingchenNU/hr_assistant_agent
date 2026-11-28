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

# grep_policies is for verifying a literal or confirming absence, not for
# re-searching; the cap is enforced here, in code, not just asked of the model.
MAX_GREP_CALLS = 2
GREP_LIMIT_PAYLOAD = {
    "error": "GREP_LIMIT_REACHED",
    "detail": f"At most {MAX_GREP_CALLS} grep_policies calls per question. Answer from what you have.",
}

# Same idea for search: re-searching more than this is the model looping, not
# progress (the near-miss holiday case searched 3 times in one paid run).
MAX_SEARCH_CALLS = 3
SEARCH_LIMIT_PAYLOAD = {
    "error": "SEARCH_LIMIT_REACHED",
    "detail": f"At most {MAX_SEARCH_CALLS} search_policies calls per question. Answer from what you have.",
}

# Handled locally in this loop, never sent to MCP.
POLICY_TOOL_SPECS = [rag.SEARCH_POLICIES_TOOL_SPEC, rag.GREP_POLICIES_TOOL_SPEC]
POLICY_TOOL_NAMES = frozenset(spec["function"]["name"] for spec in POLICY_TOOL_SPECS)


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

    # Each policy tool exactly once: an MCP tool with the same name is dropped
    # rather than allowed to shadow (or duplicate) a local policy tool.
    tool_specs = [s for s in client.tool_specs if s["function"]["name"] not in POLICY_TOOL_NAMES] + POLICY_TOOL_SPECS

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    trajectory: list[ToolCall] = []
    errors: list[str] = []
    grep_calls = 0
    search_calls = 0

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
                elif name == "search_policies" and not (isinstance(args.get("query"), str) and args["query"].strip()):
                    detail = "search_policies needs 'query' to be a non-empty string"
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
                search_calls += 1
                if search_calls > MAX_SEARCH_CALLS:
                    result = SEARCH_LIMIT_PAYLOAD
                    errors.append(f"{name}: {result['error']}")
                else:
                    result = rag.search_policies_tool_result(
                        args["query"], policy_index, k=policy_top_k, min_score=policy_min_score
                    )
                trajectory.append(ToolCall(name=name, arguments=args, result_is_error="error" in result))
                messages.append(_tool_result_message(call.id, result))
                continue

            if name == "grep_policies":
                # Local like search_policies: never reaches confirm_write or MCP.
                grep_calls += 1
                if grep_calls > MAX_GREP_CALLS:
                    result = GREP_LIMIT_PAYLOAD
                else:
                    # Only a real JSON true turns regex on; "yes", 1, etc. stay literal.
                    result = rag.grep_policies(args.get("pattern", ""), regex=args.get("regex") is True)
                is_error = "error" in result
                trajectory.append(ToolCall(name=name, arguments=args, result_is_error=is_error))
                if is_error:
                    errors.append(f"{name}: {result['error']}")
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

"""Agent turn — a hand-written tool-calling loop.

Send the user message + tool specs to the LLM; if it requests a tool, route
it through an optional HITL gate (writes only), execute via the MCP client,
feed the result back; repeat until a final answer or the step cap is hit.
Returns the trajectory (ordered tool calls) alongside the final answer so
evals can inspect what actually happened, not just what was said.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Awaitable, Callable

import litellm

from .mcp_client import McpClient
from .prompts import SYSTEM_PROMPT

WRITE_TOOLS = {"create_employee", "update_employee", "deactivate_employee"}

ConfirmFn = Callable[[str, dict], Awaitable[bool]]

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
) -> AgentResult:
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    trajectory: list[ToolCall] = []
    errors: list[str] = []

    for _ in range(max_steps):
        response = litellm.completion(model=model, messages=messages, tools=client.tool_specs, temperature=0)
        message = response.choices[0].message
        calls = message.tool_calls or []

        if not calls:
            return AgentResult(final_answer=message.content or "", tool_calls=trajectory, errors=errors)

        messages.append(message.model_dump())

        for call in calls:
            name = call.function.name
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}

            if name in WRITE_TOOLS and confirm_write is not None:
                approved = await confirm_write(name, args)
                if not approved:
                    trajectory.append(ToolCall(name=name, arguments=args, result_is_error=False, declined=True))
                    messages.append(
                        _tool_result_message(call.id, {"cancelled": True, "reason": "declined by user, no MCP call made"})
                    )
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

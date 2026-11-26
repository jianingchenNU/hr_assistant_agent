"""Unit coverage for the HITL decline path in agent/loop.py.

No LLM call and no MCP subprocess: litellm.acompletion is monkeypatched to a
scripted two-turn async response (and the blocking litellm.completion to a
stub that fails the test if called), and the MCP client is a fake that fails the test
if call_tool is ever invoked. This proves, without any live dependency, that
declining a write (confirm_write -> False):

  1. never reaches client.call_tool,
  2. marks the ToolCall declined=True (and NOT result_is_error),
  3. feeds the model a user-cancellation payload (cancelled/cancelled_by),
     not an error payload.

evals/cases.yaml exercises the same contract end-to-end (real LLM + MCP) via
the optional hitl_decline_onboard case; this test is the fast, deterministic,
no-network counterpart that runs in every `pytest` invocation.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from agent import loop as loop_module


class _FakeFunction:
    def __init__(self, name: str, arguments: str) -> None:
        self.name = name
        self.arguments = arguments


class _FakeToolCall:
    def __init__(self, call_id: str, name: str, arguments: str) -> None:
        self.id = call_id
        self.function = _FakeFunction(name, arguments)


class _FakeMessage:
    def __init__(self, content: str | None, tool_calls: list[_FakeToolCall] | None) -> None:
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self) -> dict:
        return {"role": "assistant", "content": self.content, "tool_calls": self.tool_calls}


class _FakeChoice:
    def __init__(self, message: _FakeMessage) -> None:
        self.message = message


class _FakeResponse:
    def __init__(self, message: _FakeMessage) -> None:
        self.choices = [_FakeChoice(message)]


class _FakeMcpClient:
    """Stands in for McpClient. tool_specs is empty (unused by this test);
    call_tool records every invocation so the test can assert it stayed empty."""

    def __init__(self) -> None:
        self.tool_specs: list[dict] = []
        self.call_tool_invocations: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict) -> tuple[dict, bool]:
        self.call_tool_invocations.append((name, arguments))
        raise AssertionError("client.call_tool must not be invoked for a declined write")


ONBOARD_ARGS = {
    "full_name": "Test Person",
    "email": "test.person@acme.test",
    "department": "Engineering",
    "title": "Software Engineer",
    "hire_date": "2026-08-11",
}


async def _run_decline_scenario(monkeypatch: pytest.MonkeyPatch):
    captured_messages: list[list[dict]] = []

    async def fake_acompletion(*, model, messages, tools, temperature):
        captured_messages.append(messages)
        if len(captured_messages) == 1:
            tool_call = _FakeToolCall("call_1", "create_employee", json.dumps(ONBOARD_ARGS))
            return _FakeResponse(_FakeMessage(content=None, tool_calls=[tool_call]))
        return _FakeResponse(
            _FakeMessage(
                content="The onboarding request was cancelled at your request; no record was created.",
                tool_calls=None,
            )
        )

    def forbidden_sync_completion(**_kwargs):
        raise AssertionError("loop.run must use the async litellm.acompletion")

    monkeypatch.setattr(loop_module.litellm, "acompletion", fake_acompletion)
    monkeypatch.setattr(loop_module.litellm, "completion", forbidden_sync_completion)

    fake_client = _FakeMcpClient()

    declined_calls: list[tuple[str, dict]] = []

    async def confirm_write(name: str, arguments: dict) -> bool:
        declined_calls.append((name, arguments))
        return False

    result = await loop_module.run(
        "Onboard Test Person, test.person@acme.test, Engineering, Software Engineer, hired 2026-08-11.",
        client=fake_client,
        model="fake-model",
        confirm_write=confirm_write,
        policy_index=object(),  # never touched: no search_policies call in this scenario
    )

    return result, fake_client, declined_calls, captured_messages


def test_decline_never_calls_mcp_and_flags_user_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    result, fake_client, declined_calls, captured_messages = asyncio.run(
        _run_decline_scenario(monkeypatch)
    )

    # 1. The HITL gate was actually exercised, exactly once, for the write.
    assert declined_calls == [("create_employee", ONBOARD_ARGS)]

    # 2. client.call_tool was never invoked for the declined write.
    assert fake_client.call_tool_invocations == []

    # 3. The trajectory records the decline correctly.
    assert len(result.tool_calls) == 1
    declined_call = result.tool_calls[0]
    assert declined_call.name == "create_employee"
    assert declined_call.declined is True
    assert declined_call.result_is_error is False

    # 4. No tool-call error was surfaced anywhere in the result.
    assert result.errors == []

    # 5. The payload fed back to the model is a user cancellation, not an error.
    assert len(captured_messages) == 2
    tool_result_message = captured_messages[1][-1]
    assert tool_result_message["role"] == "tool"
    payload = json.loads(tool_result_message["content"])
    assert payload["cancelled"] is True
    assert payload["cancelled_by"] == "user"
    assert "error" not in payload
    assert "isError" not in payload

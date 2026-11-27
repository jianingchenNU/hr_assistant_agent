"""Shared no-LLM, no-subprocess fakes for agent/loop.py unit tests.

- ScriptedLLM replaces litellm.acompletion with an async fake that plays a
  fixed list of turns and records the messages it was sent each turn. It
  also makes the blocking litellm.completion raise, so a regression to the
  sync call fails the test.
- StrictMcpClient stands in for McpClient. call_tool raises AssertionError
  for any tool not in `allowed`, so a path that must not reach MCP fails the
  test loudly instead of passing silently.
"""

from __future__ import annotations

import json

import pytest

from agent import loop as loop_module


class FakeFunction:
    def __init__(self, name: str, arguments: str) -> None:
        self.name = name
        self.arguments = arguments


class FakeToolCall:
    def __init__(self, call_id: str, name: str, arguments: str) -> None:
        self.id = call_id
        self.function = FakeFunction(name, arguments)


class FakeMessage:
    def __init__(self, content: str | None, tool_calls: list[FakeToolCall] | None) -> None:
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self) -> dict:
        return {"role": "assistant", "content": self.content, "tool_calls": self.tool_calls}


class FakeChoice:
    def __init__(self, message: FakeMessage) -> None:
        self.message = message


class FakeResponse:
    def __init__(self, message: FakeMessage) -> None:
        self.choices = [FakeChoice(message)]


def tool_turn(name: str, arguments: dict | str, call_id: str = "call_1") -> FakeResponse:
    """A model turn that requests one tool. A str `arguments` is sent raw, so
    tests can feed malformed JSON."""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return FakeResponse(FakeMessage(content=None, tool_calls=[FakeToolCall(call_id, name, raw)]))


def final_turn(content: str = "done") -> FakeResponse:
    return FakeResponse(FakeMessage(content=content, tool_calls=None))


class ScriptedLLM:
    def __init__(self, turns: list[FakeResponse]) -> None:
        self._turns = list(turns)
        self.calls: list[list[dict]] = []
        self.tools_seen: list[list[dict]] = []  # the tool specs offered on each turn

    async def __call__(self, *, model, messages, tools, temperature):
        assert temperature == 0
        # Snapshot: the loop keeps appending to the same list object.
        self.calls.append(list(messages))
        self.tools_seen.append(list(tools))
        if not self._turns:
            raise AssertionError("ScriptedLLM ran out of scripted turns")
        return self._turns.pop(0)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "ScriptedLLM":
        monkeypatch.setattr(loop_module.litellm, "acompletion", self)
        monkeypatch.setattr(loop_module.litellm, "completion", _sync_completion_forbidden)
        return self


def _sync_completion_forbidden(**_kwargs):
    raise AssertionError("loop.run must use the async litellm.acompletion, not the blocking completion")


class StrictMcpClient:
    def __init__(self, allowed: dict[str, dict] | None = None) -> None:
        """allowed maps tool name -> the result dict call_tool returns for it."""
        self.tool_specs: list[dict] = []
        self.allowed = allowed or {}
        self.invocations: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict) -> tuple[dict, bool]:
        self.invocations.append((name, arguments))
        if name not in self.allowed:
            raise AssertionError(f"client.call_tool must not be invoked for {name!r} on this path")
        return self.allowed[name], False


class RecordingConfirm:
    """confirm_write stand-in that records calls and returns a fixed answer."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict]] = []

    async def __call__(self, name: str, arguments: dict) -> bool:
        self.calls.append((name, arguments))
        return self.answer


def last_tool_payload(llm: ScriptedLLM) -> dict:
    """The JSON payload of the tool-result message the model saw on its last turn."""
    msg = llm.calls[-1][-1]
    assert msg["role"] == "tool"
    return json.loads(msg["content"])

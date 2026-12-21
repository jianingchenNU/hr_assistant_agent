"""What the user is told when the model or the MCP server stops answering."""

from __future__ import annotations

import asyncio

import pytest

from agent import llm
from agent import loop as loop_module
from agent.mcp_client import ToolUnavailableError
from fakes import RecordingConfirm, ScriptedLLM, StrictMcpClient, final_turn, last_tool_payload, tool_turn


class BadKey(Exception):
    status_code = 401


class LLMThenDown(ScriptedLLM):
    """Plays its turns, then fails for good."""

    async def __call__(self, **request):
        if not self._turns:
            raise BadKey("model is gone")
        return await super().__call__(**request)


class SilentMcp(StrictMcpClient):
    """Accepts every call and never answers."""

    async def call_tool(self, name, arguments):
        self.invocations.append((name, arguments))
        raise ToolUnavailableError("no answer from the MCP server within 30 s")


def _run(client, approve: bool = True):
    confirm = RecordingConfirm(answer=approve)
    return asyncio.run(loop_module.run("x", client=client, model="m", confirm_write=confirm, policy_index=object()))


CREATE = tool_turn("create_employee", {"full_name": "Ann Lee"})


def test_a_saved_write_is_reported_when_the_model_then_fails(monkeypatch) -> None:
    LLMThenDown([CREATE]).install(monkeypatch)
    result = _run(StrictMcpClient({"create_employee": {"employee_id": "EMP-015"}}))
    assert "model is gone" in result.aborted
    assert [c.name for c in result.tool_calls] == ["create_employee"]
    assert "Saved: create_employee({'full_name': 'Ann Lee'})" in result.final_answer
    assert "No employee record was changed" not in result.final_answer


def test_a_declined_write_is_not_reported_as_saved(monkeypatch) -> None:
    LLMThenDown([CREATE]).install(monkeypatch)
    result = _run(StrictMcpClient(), approve=False)
    assert "Saved" not in result.final_answer
    assert "No employee record was changed." in result.final_answer


def test_a_failure_before_any_tool_call_is_raised(monkeypatch) -> None:
    LLMThenDown([]).install(monkeypatch)
    with pytest.raises(llm.LlmError, match="model is gone"):
        _run(StrictMcpClient())


def test_an_unanswered_write_is_unknown_and_not_retried(monkeypatch) -> None:
    scripted = ScriptedLLM([CREATE, final_turn("I could not confirm the change.")]).install(monkeypatch)
    client = SilentMcp()
    result = _run(client)
    assert client.invocations == [("create_employee", {"full_name": "Ann Lee"})]  # the harness did not call again
    payload = last_tool_payload(scripted)
    assert payload["error"] == "WRITE_OUTCOME_UNKNOWN"
    assert "Do not call this tool again" in payload["detail"]
    assert result.tool_calls[0].unavailable and result.tool_calls[0].result_is_error


def test_an_unanswered_write_is_listed_when_the_model_also_fails(monkeypatch) -> None:
    LLMThenDown([CREATE]).install(monkeypatch)
    answer = _run(SilentMcp()).final_answer
    assert "Unknown, please check the record: create_employee" in answer
    assert "Saved" not in answer and "No employee record was changed" not in answer


def test_an_unanswered_read_may_be_asked_again(monkeypatch) -> None:
    scripted = ScriptedLLM([tool_turn("get_employee", {"employee_id": "EMP-001"}), final_turn()]).install(monkeypatch)
    _run(SilentMcp())
    payload = last_tool_payload(scripted)
    assert payload["error"] == "TOOL_UNAVAILABLE"
    assert "not call" not in payload["detail"]


def test_model_calls_are_recorded(monkeypatch) -> None:
    ScriptedLLM([tool_turn("get_employee", {"employee_id": "EMP-001"}), final_turn()]).install(monkeypatch)
    result = _run(StrictMcpClient({"get_employee": {}}))
    assert [c.attempts for c in result.llm_calls] == [1, 1]
    assert result.aborted is None

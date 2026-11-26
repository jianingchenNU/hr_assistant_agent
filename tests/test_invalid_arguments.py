"""Malformed tool-call arguments in agent/loop.py (finding 4).

When the model sends arguments that are not valid JSON, the loop must not
guess ({}), must not call the tool, and must not ask for confirmation. It
feeds back an INVALID_ARGUMENTS_JSON error and keeps looping so the model
can self-correct.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from agent import loop as loop_module
from fakes import RecordingConfirm, ScriptedLLM, StrictMcpClient, final_turn, tool_turn

BAD_JSON = '{"employee_id": "EMP-001",'  # truncated: JSONDecodeError


def _run(client, confirm_write):
    return asyncio.run(
        loop_module.run(
            "test prompt",
            client=client,
            model="fake-model",
            confirm_write=confirm_write,
            policy_index=object(),
        )
    )


def _assert_invalid_args_payload(llm: ScriptedLLM) -> None:
    msg = llm.calls[1][-1]
    assert msg["role"] == "tool"
    payload = json.loads(msg["content"])
    assert payload["error"] == "INVALID_ARGUMENTS_JSON"
    assert payload["detail"]
    assert payload["instruction"] == "Re-issue the call with valid JSON arguments."


def test_malformed_json_on_read_tool_is_not_executed(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM([tool_turn("get_employee", BAD_JSON), final_turn()]).install(monkeypatch)
    client = StrictMcpClient()  # get_employee NOT allowed: any call fails the test

    result = _run(client, confirm_write=RecordingConfirm(answer=True))

    assert client.invocations == []
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "get_employee"
    assert result.tool_calls[0].result_is_error is True
    assert result.tool_calls[0].declined is False
    assert len(result.errors) == 1
    assert result.errors[0].startswith("get_employee: INVALID_ARGUMENTS_JSON")
    # The loop continued: the model got a second turn and saw the error.
    assert len(llm.calls) == 2
    _assert_invalid_args_payload(llm)


def test_malformed_json_on_write_tool_skips_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM([tool_turn("create_employee", BAD_JSON), final_turn()]).install(monkeypatch)
    client = StrictMcpClient()
    confirm = RecordingConfirm(answer=True)  # would approve, if it were (wrongly) asked

    result = _run(client, confirm_write=confirm)

    assert confirm.calls == []
    assert client.invocations == []
    assert result.tool_calls[0].result_is_error is True
    _assert_invalid_args_payload(llm)


def test_non_object_json_on_search_policies_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM([tool_turn("search_policies", "[1]"), final_turn()]).install(monkeypatch)
    client = StrictMcpClient()
    confirm = RecordingConfirm(answer=True)

    # policy_index=object(): retrieval would crash on it, so reaching
    # rag.search_policies_tool_result at all fails this test.
    result = _run(client, confirm_write=confirm)

    assert client.invocations == []
    assert confirm.calls == []
    assert result.tool_calls[0].name == "search_policies"
    assert result.tool_calls[0].result_is_error is True
    assert result.errors == ["search_policies: INVALID_ARGUMENTS_JSON: arguments must be a JSON object, got list"]
    _assert_invalid_args_payload(llm)
    assert json.loads(llm.calls[1][-1]["content"])["detail"] == "arguments must be a JSON object, got list"


def test_model_can_self_correct_after_malformed_json(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM(
        [
            tool_turn("get_employee", BAD_JSON, call_id="call_1"),
            tool_turn("get_employee", {"employee_id": "EMP-001"}, call_id="call_2"),
            final_turn("EMP-001 found"),
        ]
    ).install(monkeypatch)
    client = StrictMcpClient(allowed={"get_employee": {"employee_id": "EMP-001"}})

    result = _run(client, confirm_write=None)

    assert client.invocations == [("get_employee", {"employee_id": "EMP-001"})]
    assert [c.result_is_error for c in result.tool_calls] == [True, False]
    assert result.final_answer == "EMP-001 found"
    assert len(llm.calls) == 3

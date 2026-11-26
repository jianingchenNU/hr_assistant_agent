"""Write gate in agent/loop.py fails closed (findings 1 and 2).

1. No confirm_write callback: gated tools are declined, never executed.
2. Read allow-list: any tool not in READ_TOOLS (even one the loop has never
   heard of) goes through confirm_write; reads skip it.
"""

from __future__ import annotations

import asyncio

import pytest

from agent import loop as loop_module
from fakes import RecordingConfirm, ScriptedLLM, StrictMcpClient, final_turn, last_tool_payload, tool_turn

ONBOARD_ARGS = {
    "full_name": "Test Person",
    "email": "test.person@acme.test",
    "department": "Engineering",
    "title": "Software Engineer",
    "hire_date": "2026-08-11",
}


def _run(client, confirm_write):
    return asyncio.run(
        loop_module.run(
            "test prompt",
            client=client,
            model="fake-model",
            confirm_write=confirm_write,
            policy_index=object(),  # never touched: no search_policies call
        )
    )


def test_no_confirm_callback_declines_write(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM([tool_turn("create_employee", ONBOARD_ARGS), final_turn()]).install(monkeypatch)
    client = StrictMcpClient()

    result = _run(client, confirm_write=None)

    assert client.invocations == []
    assert len(result.tool_calls) == 1
    call = result.tool_calls[0]
    assert call.name == "create_employee"
    assert call.declined is True
    assert call.result_is_error is False
    assert result.errors == []
    payload = last_tool_payload(llm)
    assert payload["cancelled"] is True
    assert payload["cancelled_by"] == "harness"
    assert "No confirmation channel is configured" in payload["reason"]
    assert "No MCP call was made" in payload["reason"]
    assert "error" not in payload
    assert payload == loop_module.HARNESS_BLOCKED_PAYLOAD


def test_unknown_tool_is_gated_and_decline_makes_no_mcp_call(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = ScriptedLLM([tool_turn("purge_employees", {"all": True}), final_turn()]).install(monkeypatch)
    client = StrictMcpClient()
    confirm = RecordingConfirm(answer=False)

    result = _run(client, confirm_write=confirm)

    assert confirm.calls == [("purge_employees", {"all": True})]
    assert client.invocations == []
    assert result.tool_calls[0].declined is True
    assert last_tool_payload(llm) == loop_module.USER_DECLINED_PAYLOAD


def test_read_tool_skips_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    ScriptedLLM([tool_turn("get_employee", {"employee_id": "EMP-001"}), final_turn()]).install(monkeypatch)
    client = StrictMcpClient(allowed={"get_employee": {"employee_id": "EMP-001"}})
    confirm = RecordingConfirm(answer=False)

    result = _run(client, confirm_write=confirm)

    assert confirm.calls == []
    assert client.invocations == [("get_employee", {"employee_id": "EMP-001"})]
    assert result.tool_calls[0].declined is False
    assert result.tool_calls[0].result_is_error is False


def test_read_allow_list_is_exactly_the_three_server_reads() -> None:
    assert loop_module.READ_TOOLS == {"list_employees", "get_employee", "get_org_summary"}
    assert not hasattr(loop_module, "WRITE_TOOLS")

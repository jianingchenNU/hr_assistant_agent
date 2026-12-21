"""agent/mcp_client.py: env passthrough (finding 5) and content-block joining
(finding 6). No subprocess: _mcp_env is a pure function, and call_tool runs
against a fake session."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from mcp.client.stdio import get_default_environment

from agent import mcp_client
from agent.config import Config
from agent.mcp_client import McpClient, _mcp_env

CONFIG = Config(
    llm_model="fake-model",
    mcp_python="python",
    mcp_server_cwd=".",
    emp_mcp_data_path="./_run_data/employees.test.json",
    emp_mcp_audit_path="./_run_data/audit.test.log",
    emp_mcp_read_only=True,
    emp_mcp_debug=False,
    hitl_auto_approve=False,
)


# --- finding 5: env passthrough ---------------------------------------------


def test_mcp_env_excludes_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-value-must-not-leak")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai-value-must-not-leak")

    env = _mcp_env(CONFIG)

    assert "ANTHROPIC_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env
    assert env == {
        "EMP_MCP_DATA_PATH": "./_run_data/employees.test.json",
        "EMP_MCP_AUDIT_PATH": "./_run_data/audit.test.log",
        "EMP_MCP_READ_ONLY": "true",
        "EMP_MCP_DEBUG": "false",
    }


def test_effective_child_env_has_os_vars_but_no_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reproduces the merge stdio_client does ({**get_default_environment(), **env})
    so the test fails if a future SDK starts inheriting secrets or drops PATH."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-value-must-not-leak")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai-value-must-not-leak")

    child_env = {**get_default_environment(), **_mcp_env(CONFIG)}

    assert "ANTHROPIC_API_KEY" not in child_env
    assert "OPENAI_API_KEY" not in child_env
    assert "PATH" in child_env
    assert child_env["EMP_MCP_READ_ONLY"] == "true"


# --- finding 6: content blocks -----------------------------------------------


class _FakeSession:
    def __init__(self, content: list, is_error: bool = False) -> None:
        self._result = SimpleNamespace(content=content, isError=is_error)

    async def call_tool(self, name: str, arguments: dict):
        return self._result


def _text(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


def _image() -> SimpleNamespace:
    return SimpleNamespace(type="image", data="aGk=", mimeType="image/png")


def _client_with(session: _FakeSession) -> McpClient:
    client = McpClient(CONFIG)
    client._session = session
    return client


def test_call_tool_joins_all_text_blocks() -> None:
    client = _client_with(_FakeSession([_text("first part"), _image(), _text("second part")]))

    result, is_error = asyncio.run(client.call_tool("list_employees", {}))

    assert is_error is False
    assert result == "first part\nsecond part"  # not JSON: raw-text fallback


def test_call_tool_parses_json_across_blocks() -> None:
    client = _client_with(_FakeSession([_text('{"count": 2,'), _text('"items": []}')]))

    result, is_error = asyncio.run(client.call_tool("list_employees", {}))

    assert is_error is False
    assert result == {"count": 2, "items": []}


def test_call_tool_error_text_joins_blocks() -> None:
    client = _client_with(_FakeSession([_text("NOT_FOUND"), _text("EMP-999 does not exist")], is_error=True))

    result, is_error = asyncio.run(client.call_tool("get_employee", {"employee_id": "EMP-999"}))

    assert is_error is True
    assert result == "NOT_FOUND\nEMP-999 does not exist"


def test_call_tool_no_content() -> None:
    client = _client_with(_FakeSession([]))
    assert asyncio.run(client.call_tool("list_employees", {})) == ("", False)


def test_a_server_that_does_not_answer_raises_instead_of_hanging(monkeypatch) -> None:
    class Hanging:
        async def call_tool(self, name, arguments):
            await asyncio.Event().wait()

    monkeypatch.setattr(mcp_client, "TOOL_TIMEOUT_S", 0.01)
    with pytest.raises(mcp_client.ToolUnavailableError, match="no answer from the MCP server within"):
        asyncio.run(_client_with(Hanging()).call_tool("get_employee", {}))


def test_a_closed_connection_raises_the_same_error() -> None:
    class Closed:
        async def call_tool(self, name, arguments):
            raise ConnectionError("closed")

    with pytest.raises(mcp_client.ToolUnavailableError, match="ConnectionError: closed"):
        asyncio.run(_client_with(Closed()).call_tool("get_employee", {}))

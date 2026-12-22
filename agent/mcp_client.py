"""MCP wiring — launch the Employee MCP server over stdio, discover its tools,
and expose a minimal call surface the agent loop can drive.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import Config

logger = logging.getLogger("hr_agent.mcp_client")

TOOL_TIMEOUT_S = 30.0


class ToolUnavailableError(RuntimeError):
    """No answer from the MCP server: it timed out, crashed, or closed the
    connection. Unlike a tool error, this does not say whether the call ran."""


def _mcp_env(config: Config) -> dict[str, str]:
    """Only the four EMP_MCP_* vars the server reads. Never os.environ: that
    would hand LLM API keys and everything else in .env to the subprocess.

    The MCP SDK's stdio_client merges this dict over its own
    get_default_environment() (mcp/client/stdio/__init__.py, mcp 1.25.0),
    which keeps a fixed allow-list of OS vars (PATH, SYSTEMROOT, TEMP, ...
    on Windows), so the child still starts normally.
    """
    return {
        "EMP_MCP_DATA_PATH": config.emp_mcp_data_path,
        "EMP_MCP_AUDIT_PATH": config.emp_mcp_audit_path,
        "EMP_MCP_READ_ONLY": "true" if config.emp_mcp_read_only else "false",
        "EMP_MCP_DEBUG": "true" if config.emp_mcp_debug else "false",
    }


def mcp_tool_to_llm_spec(tool: Any) -> dict:
    """Convert one MCP Tool (name/description/inputSchema) to the OpenAI-style
    function-calling spec that LiteLLM expects across providers."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.inputSchema,
        },
    }


class McpClient:
    """Async context manager wrapping one Employee MCP stdio session.

    Usage:
        async with McpClient(config) as client:
            specs = client.tool_specs
            result = await client.call_tool("list_employees", {})
    """

    def __init__(self, config: Config) -> None:
        self._config = config
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None
        self.tool_specs: list[dict] = []

    async def __aenter__(self) -> "McpClient":
        params = StdioServerParameters(
            command=self._config.mcp_python,
            args=["-m", "employee_mcp.server"],
            cwd=self._config.mcp_server_cwd,
            env=_mcp_env(self._config),
        )
        read, write = await self._stack.enter_async_context(stdio_client(params))
        session = await self._stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        self._session = session

        tools = await session.list_tools()
        self.tool_specs = [mcp_tool_to_llm_spec(t) for t in tools.tools]
        names = [t.name for t in tools.tools]
        logger.info("Discovered %d MCP tools: %s", len(names), ", ".join(names))
        print(f"[mcp_client] discovered {len(names)} tools: {', '.join(names)}", file=sys.stderr)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self._stack.aclose()

    async def call_tool(self, name: str, arguments: dict) -> tuple[dict | str, bool]:
        """Call an MCP tool. Returns (result, is_error).

        The text of every text-type content block is joined with "\\n";
        non-text blocks (images, resources) are ignored. On success, result
        is that text parsed as JSON, or the raw text if it is not JSON. On a
        domain error (isError: true), result is the error text. Raises
        ToolUnavailableError if the server does not answer.
        """
        assert self._session is not None, "McpClient used outside its context"
        try:
            result = await asyncio.wait_for(self._session.call_tool(name, arguments), TOOL_TIMEOUT_S)
        except asyncio.TimeoutError as exc:
            raise ToolUnavailableError(f"no answer from the MCP server within {TOOL_TIMEOUT_S:g} s") from exc
        except Exception as exc:
            raise ToolUnavailableError(f"MCP connection failed: {type(exc).__name__}: {exc}") from exc
        text = "\n".join(
            block.text for block in (result.content or []) if getattr(block, "type", None) == "text"
        )
        if result.isError:
            return text, True
        try:
            return json.loads(text), False
        except json.JSONDecodeError:
            return text, False

"""End-to-end MCP protocol smoke tests."""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@asynccontextmanager
async def _stdio_session(tmp_path: Path) -> AsyncIterator[ClientSession]:
    """Exercise the SDK's real dispatch path with fresh default preferences."""
    env = os.environ.copy()
    env["HOME"] = env["XDG_CONFIG_HOME"] = str(tmp_path)
    env.pop("YNAB_API_KEY", None)
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_ynab"],
        cwd=tmp_path,
        env=env,
    )

    async with stdio_client(server) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            initialized = await session.initialize()
            assert initialized.server_info.name == "YNAB"
            yield session


@pytest.mark.asyncio
async def test_stdio_server_initializes_and_lists_public_tools(tmp_path: Path) -> None:
    async with _stdio_session(tmp_path) as session:
        listed = await session.list_tools()
        result = await session.call_tool("get_preferences", {})

    names = {tool.name for tool in listed.tools}
    assert {"execute", "search", "ping"}.issubset(names)
    tools = {tool.name: tool for tool in listed.tools}
    assert tools["search"].annotations.read_only_hint is True
    assert tools["execute"].annotations.read_only_hint is False
    assert "ctx" not in tools["execute"].input_schema["properties"]
    assert not result.is_error
    assert result.content


@pytest.mark.asyncio
async def test_code_mode_replace_tools_filters_protocol_tool_list(tmp_path: Path) -> None:
    async with _stdio_session(tmp_path) as session:
        listed = await session.list_tools()

    assert {tool.name for tool in listed.tools} == {
        "search",
        "execute",
        "clear_api_key",
        "get_preferences",
        "ping",
        "set_api_key",
        "set_preference",
        "set_preferred_budget_id",
    }


@pytest.mark.asyncio
async def test_code_mode_replace_tools_rejects_protocol_hidden_tool_calls(tmp_path: Path) -> None:
    async with _stdio_session(tmp_path) as session:
        result = await session.call_tool("get_transactions", {})

    assert result.is_error is True
    assert "code_mode_replace_tools" in result.content[0].text

"""The MCP client both routes share. It lists one server's tools once per process,
calls each tool in a session of its own, and keeps the agent synchronous: each call
runs on an event loop of its own, which it closes.

A tool the server refuses raises a ToolException with the server's answer, and a
call a Gateway refuses raises McpError."""

import asyncio
from collections.abc import Coroutine
from functools import cache
from typing import Any

import httpx
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.sessions import StreamableHttpConnection


def http_client(
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    auth: httpx.Auth | None = None,
) -> httpx.AsyncClient:
    """Return the HTTP client for one MCP session. The tests swap it for one on
    servers in the test process."""
    return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth)


def run[T](work: Coroutine[Any, Any, T]) -> T:
    """Run async work on an event loop of its own and close it, never asyncio.run,
    so the thread's own loop, which Mangum asks for, is left as it was."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(work)
    finally:
        loop.close()


@cache
def tools(url: str, auth: httpx.Auth | None) -> dict[str, BaseTool]:
    """List the tools of the MCP server at url, once per process and server."""
    connection: StreamableHttpConnection = {
        "transport": "streamable_http",
        "url": url,
        "httpx_client_factory": http_client,
    }
    if auth is not None:
        connection["auth"] = auth
    client = MultiServerMCPClient({"server": connection}, handle_tool_errors=False)
    return {tool.name: tool for tool in run(client.get_tools())}


def call(url: str, auth: httpx.Auth | None, name: str, args: dict[str, Any]) -> str:
    """Call one tool of the MCP server at url and return the text of its answer."""
    content = run(tools(url, auth)[name].ainvoke(args))
    return "".join(block["text"] for block in content if block["type"] == "text")

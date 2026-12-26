# Copyright (c) 2026
"""Ordinary MCP calls over a single operator-selected registry grant."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from codex_session_gc._version import __version__
from codex_session_gc.cli.resource_commands import ACTIONS, FAILURES, refusal

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from codex_session_gc.cli.resource_commands import ResourceClient


def _handler(
    client: ResourceClient, action: str
) -> Callable[[dict[str, object]], Awaitable[dict[str, object]]]:
    async def invoke(data: dict[str, object]) -> dict[str, object]:
        try:
            return await asyncio.to_thread(client.request, action, data)
        except FAILURES as error:
            raise ToolError(refusal(error)) from None

    return invoke


def serve(client: ResourceClient) -> None:
    """Advertise the launch grant and verify it again on each call."""
    discovery = client.request("discover", {})
    allowed = discovery["actions"]
    if not isinstance(allowed, list):
        message = "Invalid resource actions"
        raise TypeError(message)
    server = MCPServer(
        "codex-session-gc",
        version=__version__,
        instructions='Call resource_discover with {"data":{}} first. '
        "Pass each request as data. "
        "Use the original request key for registration retries. For a lost cleanup reply, "
        "check resource_status with the original operation_id.",
    )
    for name, action in ACTIONS.items():
        if name in allowed:
            server.add_tool(
                _handler(client, name),
                name=f"resource_{name}",
                description=action.description,
                annotations=ToolAnnotations(
                    read_only_hint=action.read_only,
                    destructive_hint=action.destructive,
                    open_world_hint=False,
                ),
            )
    server.run("stdio")

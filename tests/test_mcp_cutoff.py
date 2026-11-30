# Copyright (c) 2026

"""Exercise UTC cutoff validation through the MCP stdio entry point."""

import asyncio
import json
import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from tests.mcp_native_fixture import CHILD, make_home


def test_stdio_cutoff_validation_and_strict_boundary(tmp_path: Path) -> None:
    """Reject non-UTC timestamps and retain the strict activity boundary."""
    home = tmp_path / "home"
    make_home(home)

    async def scenario() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "codex_session_gc.cli.mcp_server", "--home", str(home)],
            env=dict(os.environ),
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.call_tool("query_catalogue", {})
            snapshot = json.loads(listed.content[0].text)["snapshot_id"]
            for tool, args in (
                ("query_catalogue", {"before": "2026-06-01t01:00:00+03:00"}),
                ("catalogue_summary", {"before": "2026-06-01t01:00:00+03:00"}),
                (
                    "prepare_cleanup",
                    {
                        "snapshot_id": snapshot,
                        "thread_ids": [CHILD],
                        "cutoff": "2026-06-01t01:00:00+03:00",
                    },
                ),
            ):
                if not (await session.call_tool(tool, args)).is_error:
                    pytest.fail(f"{tool} accepted a non-UTC cutoff")
            for cutoff, eligible in (
                ("2026-06-01T00:00:00Z", False),
                ("2026-06-01t00:00:00.001+00:00", True),
            ):
                result = await session.call_tool(
                    "prepare_cleanup",
                    {
                        "snapshot_id": snapshot,
                        "thread_ids": [CHILD],
                        "cutoff": cutoff,
                    },
                )
                if result.is_error:
                    pytest.fail(f"prepare_cleanup refused valid cutoff {cutoff}")
                report = json.loads(result.content[0].text)["report"]
                if (CHILD in report["deletions"]) is not eligible:
                    pytest.fail(f"unexpected selection at cutoff {cutoff}")

    asyncio.run(scenario())
    if list(tmp_path.rglob("*receipt*")):
        pytest.fail("cutoff validation unexpectedly created a receipt")

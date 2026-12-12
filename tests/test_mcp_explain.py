# Copyright (c) 2026
# ruff: noqa: D100, D103, FBT001, S101, TC003

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import TextContent

from codex_session_gc import guidance


@pytest.mark.parametrize("read_only", [False, True])
def test_stdio_explain_without_access_to_home(tmp_path: Path, read_only: bool) -> None:
    home = tmp_path / "home"
    home.mkdir()
    receipts = tmp_path / "receipts"
    state = tmp_path / "state"
    args = [
        "-m",
        "codex_session_gc.cli.mcp_server",
        "--home",
        str(home),
        "--receipt-dir",
        str(receipts),
        "--helper",
        sys.executable,
    ]
    if read_only:
        args.append("--read-only")
    params = StdioServerParameters(
        command=sys.executable,
        args=args,
        env={**os.environ, "XDG_STATE_HOME": str(state)},
    )

    async def check() -> None:
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            initialized = await client.initialize()
            assert "explain" in (initialized.instructions or "")
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert ("reconcile_cleanup" in tools) is not read_only
            tool = tools["explain"]
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.destructive_hint is False
            assert tool.annotations.open_world_hint is False
            assert set(tool.input_schema["properties"]) == {"topic"}
            assert tool.input_schema["properties"]["topic"]["type"] == "string"
            assert tool.input_schema["properties"]["topic"]["default"] == ""
            assert not tool.input_schema.get("required")
            assert tool.description
            assert "recommended_action" in tool.description
            assert "report.retained[].reason" in tool.description
            keys = ", ".join(topic.key for topic in guidance.all_topics())
            assert tool.description.endswith(keys)

            # Server startup needs a home. Looking up help must work even after it disappears.
            await asyncio.to_thread(home.rmdir)
            for topic in guidance.all_topics():
                result = await client.call_tool("explain", {"topic": topic.key})
                assert not result.is_error
                assert isinstance(result.content[0], TextContent)
                assert json.loads(result.content[0].text) == topic.as_dict()
                assert result.structured_content == topic.as_dict()

            private = "/private/receipt"
            for arguments in (
                {},
                {"private": private},
                {private: "unknown"},
                {"topic": ""},
                {"topic": None},
                {"topic": "null"},
                {"topic": f"unknown\n{private}"},
                {"topic": [private]},
                {"topic": {"key": private}},
            ):
                rejected = await client.call_tool("explain", arguments)
                assert rejected.is_error
                assert "Unknown topic" in rejected.model_dump_json()
                assert private not in rejected.model_dump_json()

            # The SDK ignores unrelated arguments. Only the exact public key selects a reply.
            extra = await client.call_tool("explain", {"topic": "unknown", "private": private})
            assert not extra.is_error
            assert extra.structured_content == guidance.lookup("unknown").as_dict()
            assert private not in extra.model_dump_json()

    asyncio.run(asyncio.wait_for(check(), timeout=45))
    assert not home.exists()
    assert not receipts.exists()
    assert not state.exists()

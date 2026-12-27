# Copyright (c) 2026
"""Exercise a finished private job through fresh resource client processes."""

from __future__ import annotations

import asyncio
import json
import sys
import sysconfig
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.types import TextContent

from codex_session_gc._version import __file__ as version_file
from codex_session_gc._version import __version__

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp.types import CallToolResult

type Reply = dict[str, Any]
_OPERATION = {"operation_id": "finished-build"}


def _equal(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, received {actual!r}")


@dataclass(frozen=True)
class _Launch:
    cwd: Path
    command: list[str]
    env: dict[str, str]

    def args(self, action: str, actor: str = "builder") -> list[str]:
        args = [*self.command, "resources", action, "--registry", str(self.cwd / "state/db")]
        if action != "init":
            args.extend(["--actor", actor])
        return args

    async def cli(self, action: str, *options: str, data: object = None) -> Reply:
        child = await asyncio.create_subprocess_exec(
            *self.args(action),
            *options,
            cwd=self.cwd,
            env=self.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        output, _ = await child.communicate(json.dumps(data).encode())
        _equal(child.returncode, 0)
        result: Reply = json.loads(output)
        return result


def _launch(work: Path) -> _Launch:
    home = str(work / "absent")
    env = {"PATH": "", "HOME": home, "CODEX_HOME": home, "PYTHONDONTWRITEBYTECODE": "1"}
    source = Path(__file__).resolve().parents[1] / "src"
    if source.is_dir():
        # The source suite runs the module. The installed suite copies tests alone.
        env["PYTHONPATH"] = str(source)
        return _Launch(work, [sys.executable, "-m", "codex_session_gc"], env)
    site = Path(sysconfig.get_path("purelib")).resolve()
    _equal(Path(version_file).resolve(), site / "codex_session_gc/_version.py")
    _equal(version("codex-session-gc"), __version__)
    binary = Path(sysconfig.get_path("scripts")) / "codex-session-gc"
    return _Launch(work, [str(binary)], env)


@asynccontextmanager
async def _connection(client: _Launch) -> AsyncIterator[ClientSession]:
    args = client.args("mcp")
    params = StdioServerParameters(command=args[0], args=args[1:], env=client.env, cwd=client.cwd)
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write, read_timeout_seconds=60) as session,
    ):
        handshake = await session.initialize()
        _equal(handshake.server_info.version, __version__)
        yield session


async def _request(session: ClientSession, action: str, data: Reply) -> Reply:
    result = await session.call_tool(f"resource_{action}", {"data": data})
    if result.is_error or result.structured_content is None:
        pytest.fail(str(result.content))
    return dict(result.structured_content)


def _unavailable(result: CallToolResult) -> None:
    _equal(result.is_error, expected=True)
    _equal(result.structured_content, None)
    message = "Error executing tool resource_status: Resource unavailable"
    _equal(result.content, [TextContent(type="text", text=message)])


async def _review(session: ClientSession, report: Path, scratch: Path) -> tuple[Reply, str]:
    batch = await _request(
        session,
        "register",
        data={
            "request_key": "first",
            "group": "outputs",
            "task": "build",
            "producer": "compiler",
            "purpose": "review",
            "items": [{"path": str(report)}, {"path": str(scratch)}],
        },
    )
    _equal((batch["complete"], batch["rejected"], batch["unchecked"]), (True, [], 0))
    kept, retired = (entry["version_id"] for entry in batch["accepted"])
    await _request(
        session, "decide", data={"request_key": "protect", "decision": "keep", "version_id": kept}
    )
    query = await _request(
        session, "query", data={"filters": {"protected": True}, "fields": ["path"]}
    )
    _equal(query["items"], [{"path": str(report)}])
    plan = await _request(session, "plan", data={"group_id": batch["group_id"]})
    _equal((plan["total"], plan["eligible"]), (2, 1))
    _equal(
        [row["version_id"] for row in plan["items"] if row["decision"] == "candidate"], [retired]
    )
    _equal(await asyncio.to_thread(scratch.read_text), "temporary")
    approval = {**_OPERATION, "confirm": True, "plan_id": plan["plan_id"], "digest": plan["digest"]}
    return approval, retired


async def _exercise(client: _Launch, report: Path, scratch: Path) -> None:
    _equal(await client.cli("init"), {"initialized": True})
    grant = ["--project", "atlas", "--root", str(report.parent), "--right", "observe"]
    rights = ("register", "protect", "remove", "finished_outputs")
    await client.cli("grant", *grant, *(arg for right in rights for arg in ("--right", right)))
    async with _connection(client) as writer:
        approval, retired = await _review(writer, report, scratch)
    receipt = await client.cli("confirm", data=approval)
    _equal(receipt["result"], "confirmed")
    _equal([(i["version_id"], i["state"]) for i in receipt["items"]], [(retired, "confirmed")])
    await client.cli("grant", *grant)
    async with _connection(client) as reader:
        _equal((await _request(reader, "discover", {}))["rights"], ["observe"])
        tools = {tool.name for tool in (await reader.list_tools()).tools}
        _equal(
            tools.intersection({"resource_confirm", "resource_register", "resource_decide"}), set()
        )
        denied = await reader.call_tool("resource_confirm", {"data": approval})
        _equal(denied.is_error, expected=True)
        _equal(await _request(reader, "status", _OPERATION), receipt)
        _equal(await client.cli("revoke"), {"revoked": True})
        denied = await reader.call_tool("resource_status", {"data": _OPERATION})
        _unavailable(denied)
        await client.cli("grant", *grant)
        stale = await reader.call_tool("resource_status", {"data": _OPERATION})
        _unavailable(stale)
    async with _connection(client) as reconnected:
        _equal(await _request(reconnected, "status", _OPERATION), receipt)
        _equal(await asyncio.to_thread(report.read_text), "keep")
        _equal(await asyncio.to_thread(scratch.exists), expected=False)


def test_finished_outputs(tmp_path: Path) -> None:
    """Own every name until settlement and close all writers before registration."""
    (tmp_path / "state").mkdir(mode=0o700)
    root = tmp_path / "job"
    root.mkdir(mode=0o700)
    report, scratch = root / "report", root / "scratch"
    report.write_text("keep")
    scratch.write_text("temporary")
    asyncio.run(_exercise(_launch(tmp_path), report, scratch))
    _equal(list(root.iterdir()), [report])
    _equal(report.read_text(), "keep")
    _equal((tmp_path / "absent").exists(), expected=False)

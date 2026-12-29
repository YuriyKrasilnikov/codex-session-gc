# Copyright (c) 2026
"""Exercise a first review and a finished private job through fresh clients."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import sysconfig
from contextlib import asynccontextmanager, closing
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
from tests import current_storage_fixture
from tests.current_storage_fixture import (
    _GRANDCHILD,
    _MAIN,
    _native_home,
    _source,
    _synthetic_attachment_projection,
)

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
        args = ["resources", action, "--registry", str(self.cwd / "state/db")]
        if action != "init":
            args.extend(["--actor", actor])
        return args

    async def run(self, *options: str, payload: bytes = b"") -> str:
        child = await asyncio.create_subprocess_exec(
            *self.command,
            *options,
            cwd=self.cwd,
            env=self.env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        output, _ = await child.communicate(payload)
        _equal(child.returncode, 0)
        return output.decode()

    async def cli(self, action: str, *options: str, data: object = None) -> Reply:
        output = await self.run(*self.args(action), *options, payload=json.dumps(data).encode())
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


def _contains(output: str, *terms: str) -> None:
    for term in terms:
        if term not in output:
            pytest.fail(f"Missing {term!r} in {output!r}")


async def _first_review(client: _Launch, home: Path, total: str) -> None:
    _equal((await client.run("--version")).strip(), __version__)
    _contains(await client.run("--help"), "catalogue", "explain")
    _contains(await client.run("explain"), "project_summary", "lost_response")
    summary = await client.run("catalogue", "summary", "--home", str(home), "--limit", "5")
    _contains(summary, "/synthetic/project", total, "explain project_summary")
    _contains(
        await client.run("explain", "project_summary"),
        "incomplete",
        "docs/cleanup.md#read-a-project-ranking",
    )
    preview = await client.run(
        "plan",
        "--online",
        "--home",
        str(home),
        "--closed-work",
        _MAIN,
        "--select-thread",
        _GRANDCHILD,
        "--json",
    )
    report = json.loads(preview)
    _equal(report["errors"], [])
    _equal(report["selected"], [_GRANDCHILD])
    _equal(report["deletions"], [_GRANDCHILD])
    _equal(report["executable"], expected=False)
    _contains(
        await client.run("explain", "lost_response"),
        "do not retry",
        "--receipt",
        "cleanup_status",
        "operation_id",
        "docs/recovery.md#cleanup",
    )


@pytest.mark.parametrize("fail_at", [None, "state_5.sqlite", "thread_history_1.sqlite"])
def test_review_fixture_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at: str | None
) -> None:
    """Retain the real connections and check each transaction and its lifetime separately."""
    retained: dict[str, sqlite3.Connection] = {}

    def retain(name: str, connection: sqlite3.Connection) -> None:
        retained[name] = connection
        _synthetic_attachment_projection(name, connection)
        if name == fail_at:
            connection.execute("INSERT INTO _sqlx_migrations SELECT * FROM _sqlx_migrations")

    monkeypatch.setattr(current_storage_fixture, "_synthetic_attachment_projection", retain)
    names = ["state_5.sqlite", "thread_history_1.sqlite"]
    if fail_at is None:
        _native_home(tmp_path)
        _equal(list(retained), names)
    else:
        with pytest.raises(
            sqlite3.IntegrityError, match=r"UNIQUE constraint failed: _sqlx_migrations\.version"
        ):
            _native_home(tmp_path)
        _equal(list(retained), names[: names.index(fail_at) + 1])

    for name in retained:
        uri = (tmp_path / name).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as reopened:
            rows = reopened.execute(
                "SELECT version FROM _sqlx_migrations WHERE version=1"
            ).fetchall()
            _equal(rows, [] if name == fail_at else [(1,)])
    for connection in retained.values():
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")


def test_first_review(tmp_path: Path) -> None:
    """Follow the local guidance through a preview without changing any history."""
    home = tmp_path / "demo"
    home.mkdir()
    _native_home(home)
    before = _source(home)
    lengths = [len(data) for path, (data, *_) in before.items() if path.suffix == ".jsonl"]
    total = f"total: {len(lengths)} histories, {sum(lengths)} B, 0 incomplete"
    asyncio.run(_first_review(_launch(tmp_path), home, total))
    _equal(_source(home), before)
    _equal((tmp_path / "absent").exists(), expected=False)


@asynccontextmanager
async def _connection(client: _Launch) -> AsyncIterator[ClientSession]:
    args = [*client.command, *client.args("mcp")]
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

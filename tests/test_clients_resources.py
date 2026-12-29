# Copyright (c) 2026
"""Public CLI and ordinary stdio clients sharing a disposable registry."""

from __future__ import annotations

import asyncio
import io
import json
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from textual.widgets import Static

from codex_session_gc.cli import mcp_server
from codex_session_gc.cli.main import main
from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.cli.resource_ui import Resources
from codex_session_gc.resources.registry import MAX_REQUEST, Registry

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


_SOURCE = str(Path(__file__).resolve().parents[1] / "src")


def _equal(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, got {actual!r}")


@dataclass
class Clients:
    """Operate on the same paths from separate public entry points."""

    database: Path
    root: Path

    def cli(
        self,
        action: str,
        *options: str,
        actor: str = "writer",
        data: object = None,
        error: bool = False,
    ) -> dict[str, Any]:
        """Open the database afresh for each request."""
        argv = ["resources", action, "--registry", str(self.database), *options]
        if action != "init":
            argv.extend(["--actor", actor])
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        output, diagnostic = io.StringIO(), io.StringIO()
        with (
            patch("sys.stdin", io.TextIOWrapper(io.BytesIO(raw))),
            patch("sys.stdout", output),
            patch("sys.stderr", diagnostic),
        ):
            code = main(argv)
        if error:
            _equal((code, output.getvalue()), (1, ""))
            return {"error": diagnostic.getvalue()}
        _equal((code, diagnostic.getvalue()), (0, ""))
        result: dict[str, Any] = json.loads(output.getvalue())
        return result

    def grant(self, actor: str, project: str, *rights: str) -> None:
        """Replace the operator-selected actor's grant."""
        options = [arg for right in rights for arg in ("--right", right)]
        self.cli("grant", "--project", project, "--root", str(self.root), *options, actor=actor)

    @asynccontextmanager
    async def sdk(self, actor: str = "writer") -> AsyncIterator[ClientSession]:
        """Connect with no helper on PATH or accessible Codex home."""
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "codex_session_gc",
                "resources",
                "mcp",
                "--registry",
                str(self.database),
                "--actor",
                actor,
            ],
            env={
                "PATH": "",
                "HOME": str(self.root / "absent"),
                "CODEX_HOME": str(self.root / "absent"),
                "PYTHONPATH": _SOURCE,
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            yield session


@pytest.fixture
def clients(tmp_path: Path) -> Clients:
    """Keep service files separate from project output."""
    state = tmp_path / "state"
    state.mkdir()
    root = tmp_path / "output"
    root.mkdir()
    for name in ("report", "script"):
        (root / name).write_text(name)
    local = Clients(state / "registry.sqlite", root)
    local.cli("init")
    local.grant("writer", "atlas", "observe", "register", "protect")
    local.grant("reader", "atlas", "observe")
    local.grant("other", "birch", "observe")
    return local


def _manifest(local: Clients) -> dict[str, object]:
    return {
        "request_key": "first",
        "group": "reports",
        "task": "build",
        "producer": "compiler",
        "purpose": "draft",
        "items": [{"path": str(local.root / name)} for name in ("report", "script")],
    }


async def _call(session: ClientSession, action: str, **data: object) -> dict[str, Any]:
    result = await session.call_tool(f"resource_{action}", {"data": data})
    if result.is_error or result.structured_content is None:
        pytest.fail(str(result.content))
    return dict(result.structured_content)


def test_manifest_restart(clients: Clients) -> None:
    """Recover a chunk, annotate and link the same version across clients."""
    manifest = {**_manifest(clients), "chunked": True}

    async def submit() -> dict[str, Any]:
        async with clients.sdk() as session:
            discovery = await _call(session, "discover")
            _equal(
                {t.name for t in (await session.list_tools()).tools},
                {f"resource_{a}" for a in discovery["actions"]},
            )
            _equal(set(discovery["rights"]), {"observe", "register", "protect"})
            _equal(bool(discovery["fields"] and discovery["source_quality"]), expected=True)
            return await _call(session, "register", **manifest)

    batch = asyncio.run(submit())
    _equal(batch["complete"], expected=False)
    _equal(clients.cli("register", data=manifest), batch)
    clients.cli("register", data={**manifest, "purpose": "changed"}, error=True)
    group = {"group_id": batch["group_id"]}
    _equal(clients.cli("lookup", data=group)["complete"], expected=False)
    clients.cli("complete", data={**group, "request_key": "finish"})
    version = {"version_id": batch["accepted"][0]["version_id"]}
    clients.cli(
        "decide",
        data={
            **version,
            "request_key": "correct",
            "decision": "annotate",
            "purpose": "final",
            "tags": ["public"],
        },
    )
    clients.cli(
        "decide", data={**version, "request_key": "reuse", "decision": "use", "task": "publish"}
    )
    expected = clients.cli("lookup", data=version)
    _equal(expected["items"][0]["purpose"], "final")
    _equal(expected["items"][0]["tags"], ["public"])

    _equal(expected["items"][0]["relationships"], [{"kind": "use", "task": "publish"}])

    async def read() -> None:
        async with clients.sdk("reader") as session:
            tools = (await session.list_tools()).tools
            _equal(
                {t.name for t in tools},
                {
                    "resource_discover",
                    "resource_lookup",
                    "resource_due",
                    "resource_events",
                    "resource_scan",
                    "resource_query",
                    "resource_plan",
                    "resource_status",
                },
            )
            _equal(
                {t.name for t in tools if t.annotations and not t.annotations.read_only_hint},
                {"resource_plan"},
            )
            _equal((await _call(session, "discover"))["decisions"], [])
            _equal(await _call(session, "lookup", **version), expected)
            _equal((await _call(session, "lookup", **group))["complete"], expected=True)
            _equal(await _call(session, "events", **version), clients.cli("events", data=version))
            refused = await session.call_tool("resource_register", {"data": manifest})
            _equal(refused.is_error, expected=True)
            clients.cli("revoke", actor="reader")
            result = await session.call_tool("resource_lookup", {"data": version})
            _equal(result.is_error, expected=True)

    asyncio.run(read())
    if (clients.root / "absent").exists():
        pytest.fail("Created a home")
    clients.cli("discover", actor="reader", error=True)


def test_revoke_open_readers(clients: Clients) -> None:
    """Revoke one reader while its MCP connection and terminal claims view are open."""
    clients.cli("register", data=_manifest(clients))
    registry = Registry(clients.database)
    app = Resources(ResourceClient(registry, registry.launch("reader")))
    browser = app.browser

    async def trial() -> None:
        async with clients.sdk("reader") as session, app.run_test(size=(90, 20)) as pilot:
            await app.workers.wait_for_complete()
            for key in ("enter", "a"):
                await pilot.press(key)
                await app.workers.wait_for_complete()
            _equal(browser.view.action, "lookup")
            request = browser.view.request()
            expected = clients.cli("lookup", actor="reader", data=request)
            _equal(len(expected["items"]), 1)
            _equal(browser.current(), expected["items"][0])
            _equal(await _call(session, "lookup", **request), expected)

            _equal(clients.cli("revoke", actor="reader"), {"revoked": True})
            denial = "Resource unavailable"
            refused = clients.cli("lookup", actor="reader", data=request, error=True)
            _equal(refused["error"].strip(), denial)
            reply = await session.call_tool("resource_lookup", {"data": request})
            _equal(reply.is_error, expected=True)
            _equal(reply.structured_content, None)
            message = str(reply.content)
            _equal(denial in message, expected=True)
            for marker in (request["version_id"], str(clients.root), "draft"):
                _equal(str(marker) in message, expected=False)

            await pilot.press("r")
            await app.workers.wait_for_complete()
            _equal(browser.query_one("#notice", Static).content, denial)
            _equal(browser.page, None)
            _equal(browser.table.row_count, 0)

    asyncio.run(trial())


def test_paging_and_access(clients: Clients) -> None:
    """Reject foreign and stale pages without revealing a hidden group."""
    manifest = _manifest(clients)
    batch = clients.cli("register", data=manifest)
    group = {"group_id": batch["group_id"], "limit": 1}
    first = clients.cli("lookup", data=group)
    page = {**group, "cursor": first["cursor"]}
    _equal(len(clients.cli("lookup", data=page)["items"]), 1)
    for actor in ("reader", "other"):
        clients.cli("lookup", actor=actor, data=page, error=True)
    missing = clients.cli("lookup", actor="other", data={"group_id": "0" * 32}, error=True)
    _equal(clients.cli("lookup", actor="other", data=group, error=True), missing)
    clients.cli("register", data=manifest, actor="reader", error=True)
    clients.cli("register", data={**manifest, "actor": "writer"}, actor="reader", error=True)
    clients.cli("lookup", data={**group, "actor": "writer"}, actor="reader", error=True)
    clients.cli(
        "decide", data={"group_id": batch["group_id"], "request_key": "protect", "decision": "keep"}
    )
    clients.cli("lookup", data=page, error=True)
    clients.cli(
        "decide",
        data={"group_id": batch["group_id"], "request_key": "clear", "decision": "unkeep"},
        error=True,
    )


def test_input_and_session_isolation(clients: Clients) -> None:
    """Keep operator authority out of requests and skip session startup."""
    with (
        patch.object(mcp_server, "discover_helper") as helper,
        patch.object(mcp_server, "read_session_catalogue") as catalogue,
        patch.object(mcp_server, "create_server") as sessions,
        patch("codex_session_gc.cli.resource_mcp.MCPServer.run") as server,
    ):
        _equal(
            main(["resources", "mcp", "--registry", str(clients.database), "--actor", "writer"]), 0
        )
        server.assert_called_once_with("stdio")
        clients.cli("discover")
        clients.cli("register", data=_manifest(clients))
        helper.assert_not_called()
        catalogue.assert_not_called()
        sessions.assert_not_called()
    for raw in (b"[1]", b"{}", b'{"limit":1,"limit":2}', b"\xff", b" " * (MAX_REQUEST + 1)):
        clients.cli("lookup", data=raw, error=True)
    with pytest.raises(SystemExit):
        main(
            [
                "resources",
                "mcp",
                "--registry",
                str(clients.database),
                "--actor",
                "writer",
                "--home",
                str(clients.root),
            ]
        )


@pytest.mark.parametrize(
    ("right", "actions", "decisions"),
    [
        ("observe", {"lookup", "events", "due", "scan", "query", "plan", "status"}, set()),
        ("register", {"register", "complete", "decide"}, {"annotate", "fact"}),
        (
            "protect",
            {"decide"},
            {
                "keep",
                "review",
                "candidate",
                "withdraw",
                "use",
                "release",
                "depend",
                "unlink",
                "successor",
                "dispute",
            },
        ),
        ("administer", {"decide"}, {"transfer", "accept", "unkeep"}),
        ("read_history", set(), set()),
        ("remove", set(), set()),
    ],
)
def test_independent_capabilities(
    clients: Clients, right: str, actions: set[str], decisions: set[str]
) -> None:
    """A single right must never imply another client's actions."""
    clients.grant("limited", "atlas", right)
    discovery = clients.cli("discover", actor="limited")
    _equal(discovery["rights"], [right])
    _equal(set(discovery["actions"]), actions | {"discover"})
    _equal(set(discovery["decisions"]), decisions)
    manifest = _manifest(clients)
    batch = clients.cli("register", data=manifest)
    clients.cli("register", actor="limited", data=manifest, error=right != "register")
    group = {"group_id": batch["group_id"]}
    clients.cli("lookup", actor="limited", data=group, error=right != "observe")
    clients.cli(
        "decide",
        actor="limited",
        data={**group, "decision": "keep", "request_key": "hold"},
        error=right != "protect",
    )


def test_visible_scan_with_restricted_names(clients: Clients) -> None:
    """Verify both transports return useful visible results without leaking held names."""
    report = clients.root / "report"
    alias = clients.root / "reserved"
    private = clients.database.parent / "internal"
    private.write_text("private-data")
    alias.hardlink_to(private)
    paths = [str(report), str(alias), str(private)]
    visible = clients.cli("scan", actor="reader", data={"paths": paths})
    _equal([row["path"] for row in visible["items"]], [str(report)])
    _equal(visible["totals"]["logical_bytes"], len("report"))
    _equal(set(visible["gaps"]), {"restricted", "disputed"})
    _equal(visible["totals"]["recoverable_bytes"], None)
    _equal(visible["items"][0]["status"], "present")
    for omitted in (str(alias), str(private), "private-data"):
        if omitted in json.dumps(visible):
            pytest.fail("Restricted resource exposed by scan")
    directory = clients.cli("scan", actor="reader", data={"directory": str(clients.root)})
    _equal(directory["totals"]["versions"], 2)
    clients.cli("scan", data={"paths": paths, "directory": str(clients.root)}, error=True)
    clients.cli("scan", data={"directory": str(clients.root), "limit": 101}, error=True)
    clients.cli("scan", data={"paths": []}, error=True)

    async def compare() -> None:
        async with clients.sdk("reader") as session:
            read = await _call(session, "scan", paths=paths)
            for key in ("items", "totals", "gaps"):
                _equal(read[key], visible[key])
            discovery = await _call(session, "discover")
            _equal("logical_bytes" in discovery["query_fields"], expected=True)
            _equal("relationships" in discovery["query_fields"], expected=False)
            _equal("size" in discovery["query_options"]["sort"], expected=True)
            clients.cli("revoke", actor="reader")
            refused = await session.call_tool("resource_scan", {"data": {"paths": paths}})
            _equal(refused.is_error, expected=True)

    asyncio.run(compare())

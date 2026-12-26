# Copyright (c) 2026
"""Exercise the authorized resource browser through a real headless terminal."""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from textual.widgets import Input

from codex_session_gc.cli.help_screen import HelpScreen
from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.cli.resource_ui import Resources
from codex_session_gc.cli.resource_ui_dialogs import Evidence
from codex_session_gc.resources.access import Grant, Right
from codex_session_gc.resources.registry import Registry

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _equal(value: object, expected: object) -> None:
    if value != expected:
        pytest.fail(f"Expected {expected!r}, got {value!r}")


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ResourceClient:
    """Create authorized files with no helper or session data."""
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "absent"))
    service = tmp_path / "state"
    service.mkdir()
    root = tmp_path / "output"
    root.mkdir(mode=0o700)
    registry = Registry.create(service / "registry", ())
    context = registry.provision(
        Grant("editor", "build", "", frozenset(Right), (root,), frozenset({"A", "B"}))
    )
    return ResourceClient(registry, context)


def _register(client: ResourceClient, count: int) -> str:
    paths = []
    for index in range(count):
        path = client.registry.path.parent.parent / "output" / f"[red]{index:02d}"
        path.write_bytes(b"+" * (index + 1))
        paths.append({"path": str(path)})
    result = client.request(
        "register",
        {
            "request_key": "seed",
            "group": "[bold]stage",
            "task": "test",
            "producer": "compile",
            "purpose": "scratch",
            "items": paths,
        },
    )
    _equal(result["rejected"], [])
    return str(result["group_id"])


def test_review(client: ResourceClient) -> None:
    """Navigate two pages, preserve draft focus and review a hidden selection."""
    group = _register(client, 29)
    app = Resources(client)
    browser = app.browser

    async def trial() -> None:
        async with app.run_test(size=(58, 13)) as pilot:
            await app.workers.wait_for_complete()

            async def navigate(*keys: str) -> None:
                for key in keys:
                    await pilot.press(key)
                    await app.workers.wait_for_complete()

            await navigate("space", "n", "down")
            _equal(browser.table.cursor_row, 1)
            _equal(browser.table.row_count, 4)
            if not browser.selection or not browser.page:
                pytest.fail("Missing selection")
            _equal(browser.selection.key, group)
            _equal(browser.page.selected(), "29 selected · 25 outside page · G review · X clear")
            await navigate("t", "escape")
            _equal(browser.table.cursor_row, 1)
            await pilot.press("slash")
            draft = app.screen.query_one(Input)
            draft.value = "min_size=40"
            with patch.object(ResourceClient, "request", side_effect=AssertionError):
                await pilot.press("f1")
                _equal(isinstance(app.screen, HelpScreen), expected=True)
                await pilot.press("escape")
                _equal(app.focused, draft)
                _equal(draft.value, "min_size=40")
            await navigate("enter")
            _equal(browser.table.row_count, 0)
            _equal(browser.page.selected(), "29 selected · 29 outside page · G review · X clear")
            await navigate("g", "l", "escape", "e", "enter")
            _equal(isinstance(app.screen, Evidence), expected=True)
            await navigate("escape", "escape", "d", *"keep", "enter")
            await app.workers.wait_for_complete()
            _equal(isinstance(app.screen, Evidence), expected=True)
            await pilot.press("escape")
            _equal(browser.current()["keep"], expected=True)
            _equal(browser.selection.key, group)

    asyncio.run(trial())


def test_cancel_and_revoke(client: ResourceClient) -> None:
    """Cancel an in-flight refresh, then invalidate an already pinned registration."""
    _register(client, 1)
    app = Resources(client)
    browser = app.browser
    started = threading.Event()
    release = threading.Event()
    original = ResourceClient.request

    def blocked(
        actor: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        if action == "query":
            started.set()
            release.wait(5)
        return original(actor, action, data, cancelled=cancelled)

    async def trial() -> None:
        async with app.run_test(size=(48, 11)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("space")
            await app.workers.wait_for_complete()
            with patch.object(ResourceClient, "request", blocked):
                await pilot.press("r")
                _equal(await asyncio.to_thread(started.wait, 5), expected=True)
                await pilot.press("escape")
                release.set()
                await app.workers.wait_for_complete()
            _equal(browser.page, None)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            _equal(browser.table.row_count, 1)
            client.registry.revoke("editor")
            await pilot.press("r")
            await app.workers.wait_for_complete()
            _equal(browser.page, None)
            _equal(browser.table.row_count, 0)
            _equal(browser.selection is not None, expected=True)

    asyncio.run(trial())


def test_context_overlap(client: ResourceClient) -> None:
    """A task can mix selected and other versions under identical labels."""
    group = _register(client, 3)
    extra = client.registry.path.parent.parent / "output" / "unselected"
    extra.write_bytes(b"!")
    client.request(
        "register",
        {
            "request_key": "other",
            "task": "test",
            "group": "[bold]stage",
            "producer": "compile",
            "purpose": "scratch",
            "items": [{"path": str(extra)}],
        },
    )
    app = Resources(client)
    browser = app.browser

    async def trial() -> None:
        async with app.run_test(size=(60, 13)) as pilot:
            await app.workers.wait_for_complete()
            for key in ("space", "t"):
                await pilot.press(key)
                await app.workers.wait_for_complete()
            if not browser.page or not browser.selection:
                pytest.fail("Missing task page")
            _equal(browser.selection.key, group)
            _equal(browser.table.row_count, 4)
            _equal(browser.page.selected(), "3 selected · 0 outside page · G review · X clear")
            await pilot.press("slash")
            app.screen.query_one(Input).value = "max_size=1"
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            _equal(browser.table.row_count, 2)
            _equal(browser.page.selected(), "3 selected · 2 outside page · G review · X clear")
            client.request("decide", {"request_key": "hold", "group_id": group, "decision": "keep"})
            await pilot.press("o")
            await app.workers.wait_for_complete()
            _equal(browser.page, None)
            _equal(browser.table.row_count, 0)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            _equal(browser.selection.key, group)
            _equal(browser.page.selected(), "3 selected · 2 outside page · G review · X clear")

    asyncio.run(trial())


@pytest.mark.parametrize("key", ["a", "l", "e"])
def test_stale_evidence(client: ResourceClient, key: str) -> None:
    """Require a new first page after a change while paging claims, links or events."""
    group = _register(client, 1)
    rows = client.request("lookup", {"group_id": group})["items"]
    if not isinstance(rows, list):
        pytest.fail("Expected claims")
    item = rows[0]
    version = item["version_id"]
    for index in range(26):
        client.request(
            "decide",
            {
                "version_id": version,
                "request_key": f"use-{index}",
                "decision": "use",
                "task": f"task-{index}",
            },
        )
        if key == "a":
            client.request(
                "register",
                {
                    "request_key": f"claim-{index}",
                    "group": "repeat",
                    "task": "test",
                    "producer": "compile",
                    "purpose": "probe",
                    "items": [{"path": item["path"]}],
                },
            )
    app = Resources(client)
    browser = app.browser

    async def trial() -> None:
        async with app.run_test(size=(60, 13)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("slash")
            app.screen.query_one(Input).value = f"group_id={group}"
            for command in ("enter", "space", key):
                await pilot.press(command)
                await app.workers.wait_for_complete()
            if not browser.page or not browser.selection:
                pytest.fail("Missing evidence")
            _equal(browser.table.row_count, 25)
            _equal(bool(browser.page.result["cursor"]), expected=True)
            client.request(
                "decide",
                {
                    "version_id": version,
                    "request_key": "release",
                    "decision": "release",
                    "task": "task-0",
                },
            )
            await pilot.press("n")
            await app.workers.wait_for_complete()
            _equal(browser.page, None)
            _equal(browser.table.row_count, 0)
            await pilot.press("r")
            await app.workers.wait_for_complete()
            _equal(browser.selection.key, group)
            _equal(browser.view.cursors, ())
            _equal(browser.table.row_count, 25)
            if key == "l":
                _equal("task-0" in [r["task"] for r in browser.page.rows], expected=False)

    asyncio.run(trial())


def test_session_focus(client: ResourceClient) -> None:
    """Follow matching session evidence across multiple claims on the same version."""
    path = client.registry.path.parent.parent / "output" / "shared"
    path.write_text("one")
    for session in ("A", "B"):
        client.request(
            "register",
            {
                "request_key": session,
                "group": session,
                "task": "test",
                "producer": "compile",
                "purpose": "scratch",
                "items": [{"path": str(path), "session": session, "call": "call-" + session}],
            },
        )
    app = Resources(client)
    browser = app.browser

    async def trial() -> None:
        async with app.run_test(size=(70, 14)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("slash")
            app.screen.query_one(Input).value = "group=A session=B"
            for key in ("enter", "enter"):
                await pilot.press(key)
                await app.workers.wait_for_complete()
            _equal(browser.current()["session"], "A")
            await pilot.press("u")
            await app.workers.wait_for_complete()
            _equal(browser.view.anchor, ("session", "B"))

    asyncio.run(trial())

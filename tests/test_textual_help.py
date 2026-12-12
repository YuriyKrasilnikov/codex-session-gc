# Copyright (c) 2026
# ruff: noqa: D103, S101, SLF001
"""Exercise contextual help with the real Textual event loop and disposable homes."""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING, Any

import pytest
from textual.containers import VerticalScroll
from textual.widgets import DataTable, Input, Select, Static

from codex_session_gc import diagnostics
from codex_session_gc.cli import textual_console as ui
from codex_session_gc.cli.compatibility_screen import CompatibilityScreen
from codex_session_gc.cli.console_tasks import Intent, confirmed_intent
from codex_session_gc.cli.help_screen import HelpScreen
from codex_session_gc.cli.storage_diagnostic_screen import StorageDiagnosticScreen
from codex_session_gc.cli.storage_screen import StorageScreen
from codex_session_gc.domain import ThreadId
from codex_session_gc.guidance import lookup
from tests.current_storage_fixture import _MAIN, _native_home
from tests.test_textual_console import AGENT, CUTOFF, ROOT, _startup_arguments, app, report

if TYPE_CHECKING:
    from pathlib import Path

    from textual.pilot import Pilot

    from codex_session_gc.cli.console_tasks import PreviewMode


async def _help(pilot: Pilot[tuple[str, int]], *keys: str) -> str:
    if pilot.app.screen is not pilot.app.default_screen:
        hint = pilot.app.screen.query_one("#help-hint", Static)
        assert "F1" in str(hint.content)
        assert 0 <= hint.region.y < pilot.app.size.height
    await pilot.press("f1")
    screen = pilot.app.screen
    assert isinstance(screen, HelpScreen)
    assert screen.query_one("#help-controls").region.height == 1
    text = str(screen.query_one("#help-text", Static).content)
    for key in keys:
        assert text.count(lookup(key).render()) == 1
    return text


def test_compact_filters_and_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(56, 20)) as pilot:
            assert browser.load_task
            await browser.load_task
            table = browser.query_one(DataTable)
            table.focus()
            await pilot.press("enter", "down")
            await _help(pilot, "empty_selection")
            await pilot.press("space", "k", "u", "r", "q", "enter", "pagedown")
            await pilot.pause()
            assert browser.screen.query_one("#help-body", VerticalScroll).scroll_y > 0
            assert not browser.selected
            assert browser.receipt is None
            await pilot.press("escape")
            assert table.has_focus
            assert table.cursor_row == 1
            await pilot.press("space")
            selected = dict(browser.selected)
            assert len(selected) == 1
            search = browser.query_one("#search", Input)
            search.focus()
            search.value = "no matches"
            await pilot.pause()
            search.cursor_position = 3
            await _help(pilot, "selection", "hidden_selection")
            await pilot.press("x", "space", "f1")
            assert browser.focused is search
            assert search.value == "no matches"
            assert search.cursor_position == len("no ")
            assert browser.selected == selected
            browser._open_selection()
            await pilot.pause()
            selection = browser.screen
            text = await _help(pilot, "hidden_selection")
            assert str(next(iter(selected)).value) in text
            await pilot.press("escape")
            assert browser.screen is selection
            assert browser.selected == selected
            await pilot.press("escape")

    asyncio.run(scenario())


def test_project_help_keeps_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(56, 20)) as pilot:
            assert browser.load_task
            await browser.load_task
            await pilot.pause()
            browser.query_one("#project-summary").focus()
            await pilot.press("enter")
            summary = browser.screen
            text = await _help(pilot, "project_summary")
            assert "/project" in text
            await pilot.press("enter", "escape")
            assert browser.screen is summary
            assert not browser.selected
            await pilot.press("escape")
            assert browser.query_one("#cwd", Select).value is None

    asyncio.run(scenario())


def test_real_preview_distinct_retention_reasons(tmp_path: Path) -> None:
    _native_home(tmp_path)

    async def scenario() -> None:
        browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path / "unused")
        async with browser.run_test(size=(80, 24)) as pilot:
            assert browser.load_task
            await browser.load_task
            root = ThreadId.parse(_MAIN)
            browser.selected = {root: root}
            browser._start_preview()
            assert browser.preview_task
            await browser.preview_task
            await pilot.pause()
            review = browser.query_one("#review-text", Static)
            original = str(review.content)
            assert "retained_descendant" in original
            assert "not_selected" in original
            body = browser.query_one("#content", VerticalScroll)
            body.focus()
            await pilot.press("end")
            await pilot.pause()
            position = body.scroll_y
            assert position > 0
            await _help(
                pilot, "retained_descendant", "not_selected", "preview", "helper_unavailable"
            )
            await pilot.press("escape")
            assert browser.query_one("#review").display
            assert browser.receipt is None
            assert str(review.content) == original
            assert body.scroll_y == position
            await pilot.press("escape")
            assert not browser.review_open
            text = await _help(pilot, "selection")
            assert "retained_descendant" not in text

    asyncio.run(scenario())


def test_preview_can_finish_under_help(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        release = asyncio.Event()
        calls = []

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            calls.append(mode)
            await release.wait()
            result = report(intent)
            result["retained"] = [{"id": "unrecognized", "reason": "unknown"}]
            return result

        monkeypatch.setattr(ui, "async_preview", preview)
        async with browser.run_test(size=(90, 30)) as pilot:
            await pilot.click("#select")
            await pilot.click("#preview")
            await _help(pilot, "preview")
            release.set()
            assert browser.preview_task
            await browser.preview_task
            assert isinstance(browser.screen, HelpScreen)
            await pilot.press("escape")
            reviewed = browser.reviewed
            assert reviewed is not None
            field = browser.query_one("#confirm", Input)
            field.focus()
            field.value = "DEL"
            await pilot.pause()
            field.cursor_position = 1
            text = await _help(pilot, "confirmation")
            assert lookup("unknown").render() not in text
            await pilot.press("enter", "space", "q", "escape")
            assert browser.focused is field
            assert field.cursor_position == 1
            assert field.value == "DEL"
            field.value = "DELETE"
            await pilot.pause()
            await _help(pilot, "confirmation")
            await pilot.press("enter", "f1")
            assert field.value == "DELETE"
            assert browser.dispatch_task is None
            assert browser.reviewed is reviewed
            assert len(calls) == 1

    asyncio.run(scenario())


def test_help_uses_existing_storage(tmp_path: Path) -> None:
    _native_home(tmp_path)

    async def scenario() -> None:
        browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path / "unused")
        async with browser.run_test(size=(80, 24)) as pilot:
            assert browser.load_task
            await browser.load_task
            await pilot.click("#storage")
            storage = browser.screen
            assert isinstance(storage, StorageScreen)
            scan = storage._observation
            assert scan
            await scan
            table = storage.query_one(DataTable)
            table.focus()
            assert table.row_count
            label = str(table.get_row_at(0)[0])
            assert label in await _help(pilot, "storage")
            await pilot.press("escape")
            assert table.has_focus
            assert storage._observation is scan
            await pilot.press("enter")
            diagnostic = browser.screen
            assert isinstance(diagnostic, StorageDiagnosticScreen)
            task = diagnostic._scan
            assert task
            await task
            await _help(pilot, "storage_diagnostics")
            await pilot.press("f1")
            assert diagnostic._scan is task
            assert browser.screen is diagnostic
            await pilot.press("escape", "escape")

    asyncio.run(scenario())


def test_help_uses_existing_compatibility(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = diagnostics.inspect_compatibility(tmp_path, None)
    observed = []

    async def observe(*args: object) -> diagnostics.DoctorReport:
        observed.append(args)
        return observation

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)

    async def scenario() -> None:
        browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path / "unused")
        async with browser.run_test(size=(80, 24)) as pilot:
            assert browser.load_task
            await browser.load_task
            await pilot.click("#compatibility")
            status = browser.screen
            assert isinstance(status, CompatibilityScreen)
            assert status._status_task
            await status._status_task
            target = status.query_one("#support-target", Input)
            target.focus()
            target.value = "1.2.3"
            await pilot.pause()
            await _help(pilot, "helper_unavailable", "compatibility", "support_status")
            await pilot.press("enter", "space", "escape")
            assert browser.focused is target
            assert target.value == "1.2.3"
            assert len(observed) == 1
            assert not status.checking

    asyncio.run(scenario())


@pytest.mark.parametrize("failed", [False, True])
def test_lost_result_keeps_receipt_without_inventing_action(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    failed: bool,
) -> None:
    def lost(browser: ui.SessionApp) -> None:
        browser.receipt = tmp_path / "existing.sqlite"
        if failed:
            msg = "closed"
            raise RuntimeError(msg)

    monkeypatch.setattr(ui.SessionApp, "run", lost)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    unknown = 4
    assert ui.run(_startup_arguments(tmp_path, tmp_path / "helper", tmp_path.parent)) == unknown
    text = capsys.readouterr().out
    assert "existing.sqlite" in text
    assert "explain lost_response" in text
    assert "do not retry" in text
    assert "reconcile" not in text


@pytest.mark.parametrize("lost", [True, False])
def test_child_dispatch_help(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, lost: bool
) -> None:
    browser = app(tmp_path, monkeypatch)
    request = Intent(tmp_path, CUTOFF, (ROOT,), (AGENT,))
    reviewed = confirmed_intent(request, report(request))
    declaration = reviewed.confirmation()
    calls = []

    def execute(intent: Intent, *_args: object, **_kwargs: object) -> tuple[dict[str, object], int]:
        calls.append(intent)
        if lost:
            raise TimeoutError
        paths = [
            item.rollout_path
            for target in declaration.physical_manifest
            for item in target.rollouts
        ]
        return {
            "outcome": "confirmed",
            "recommended_action": "none",
            "attemptId": declaration.operation_id,
            "lifecycleUnresolved": False,
            "roots": [
                {
                    "status": "confirmed",
                    "root": str(ROOT.value),
                    "selectedThreads": [str(AGENT.value)],
                    "nativeReceipt": {"removed_rollouts": paths},
                }
            ],
        }, 0

    monkeypatch.setattr(ui, "apply_intent", execute)
    monkeypatch.setattr(ui, "receipt_path", lambda *_args: tmp_path / "receipt.sqlite")

    async def scenario() -> None:
        async with browser.run_test(size=(80, 24)) as pilot:
            assert browser.load_task
            await browser.load_task
            browser.guided_first = True
            browser.guided_child_roots = {AGENT: ROOT}
            browser._review_mode(enabled=True)
            await browser._dispatch(reviewed)
            if lost:
                assert browser.completed_result
                message, _ = browser.completed_result
                assert "explain lost_response" in message
                assert "reconcile" not in message
            else:
                await _help(pilot, "none", "cleanup_result")
                await pilot.press("escape", "escape")
                browser.query_one("#root-results").focus()
                await pilot.pause()
                await _help(pilot, "none", "cleanup_result")
            assert calls == [reviewed]

    asyncio.run(scenario())

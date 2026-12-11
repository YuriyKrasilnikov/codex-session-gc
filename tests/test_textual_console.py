# Copyright (c) 2026
# ruff: noqa: D100, D103, S101, SLF001, PLR2004

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ParamSpec, cast
from uuid import UUID, uuid4

import pytest
from textual.widgets import DataTable, Input, Select, Static
from textual.widgets.data_table import RowKey

from codex_session_gc.cli import mcp_server, policy_preview
from codex_session_gc.cli import textual_console as ui
from codex_session_gc.cli.console_tasks import PreviewMode
from codex_session_gc.cli.main import _parser, main
from codex_session_gc.cli.mcp_capability import McpCapability
from codex_session_gc.domain import ArchiveState, ThreadId, UtcCutoff
from codex_session_gc.execution.closed_work_profile import load_closed_work_contract
from codex_session_gc.execution.confirmed_declaration import ReviewedSelection, create_declaration
from codex_session_gc.execution.physical_manifest import decode_targets
from codex_session_gc.execution.progress import ProgressChannel, ProgressEvent, ProgressKind
from codex_session_gc.inventory.catalogue import SessionCatalogue, SessionEntry, SessionSource
from codex_session_gc.inventory.query import CatalogueScope
from codex_session_gc.recovery import AttemptId
from tests.current_storage_fixture import _catalogue_home as catalogue_home
from tests.current_storage_fixture import _review_manifest, _stored_rollout
from tests.test_catalogue_query import _A, _B, _C, _CWD, _E, _mixed_index

if TYPE_CHECKING:
    import argparse
    from collections.abc import Awaitable, Callable
    from typing import Literal

    from textual.pilot import Pilot

    from codex_session_gc.cli.console_tasks import Intent

ROOT = ThreadId.parse("00000000-0000-7000-8000-000000000001")
AGENT = ThreadId.parse("00000000-0000-7000-8000-000000000002")
CUTOFF = UtcCutoff(datetime(2030, 1, 1, tzinfo=UTC))
P = ParamSpec("P")
_INVALID_SORT_PAIRS: tuple[
    tuple[Literal["work", "history"], Literal["stored_bytes", "total"]], ...
] = (
    ("work", "stored_bytes"),
    ("history", "total"),
)


def catalogue() -> SessionCatalogue:
    root = SessionEntry(
        ROOT,
        "Website",
        "/project",
        datetime(2029, 1, 1, tzinfo=UTC),
        ArchiveState.NOT_ARCHIVED,
        None,
        ROOT,
        (AGENT,),
        100,
        None,
        None,
        SessionSource.MAIN,
        known_stored_bytes=100,
        physical_rollouts=(_stored_rollout(ROOT, 100),),
    )
    agent = replace(
        root,
        id=AGENT,
        title="x" * 283753 + " Needle",
        parent_id=ROOT,
        children=(),
        stored_bytes=900,
        known_stored_bytes=900,
        physical_rollouts=(_stored_rollout(AGENT, 900),),
        source=SessionSource.AGENT,
    )
    return SessionCatalogue((root, agent), (), source_changed=False)


def report(intent: Intent) -> dict[str, Any]:
    metadata = intent.home.stat()
    declaration = create_declaration(
        ReviewedSelection(
            roots=tuple(str(value.value) for value in sorted(intent.roots)),
            selected=tuple(str(value.value) for value in sorted(intent.selected)),
            cutoff=intent.cutoff.timestamp.isoformat(),
            physical_manifest=decode_targets(_review_manifest(intent.selected)),
        ),
        operation_id=uuid4(),
        home_identity=(metadata.st_dev, metadata.st_ino),
        helper=load_closed_work_contract(),
    )
    return {
        **intent.payload(),
        "guardian_associations": [],
        "physical_manifest": _review_manifest(intent.selected),
        "shared_retained_bytes": 0,
        "conditional_reclaim_bytes": 900 * len(intent.selected),
        "deletions": [str(item.value) for item in intent.selected],
        "sizes": [900] * len(intent.selected),
        "retained": [],
        "errors": [],
        "conditional": True,
        "declaration": declaration.model_dump(mode="json"),
    }


def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ui.SessionApp:
    monkeypatch.setattr(ui, "read_session_catalogue", lambda _home: catalogue())
    return ui.SessionApp(tmp_path, CUTOFF, Path("/qualified-helper"), tmp_path.parent / "receipts")


def test_filters_groups_and_exact_bulk_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        captured = []
        presented = []
        original_preview_lines = ui.preview_lines

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            captured.append(intent)
            result = report(intent)
            result["selection_summary"] = {
                "history_count": 1,
                "stored_bytes": 123456,
                "known_stored_bytes": 123456,
                "incomplete_history_count": 0,
                "visible": None,
                "hidden": None,
                "missing": 0,
            }
            return result

        def preview_lines(value: dict[str, Any]) -> list[str]:
            presented.append(value["selection_summary"])
            return original_preview_lines(value)

        monkeypatch.setattr(ui, "async_preview", preview)
        monkeypatch.setattr(ui, "preview_lines", preview_lines)
        async with browser.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            browser.query_one("#scope", Select).value = "agents"
            browser.query_one("#search", Input).value = "needle"
            await pilot.pause()
            assert browser.query_one(DataTable).row_count == 1
            await pilot.click("#select")
            assert set(browser.selected) == {AGENT}
            browser.query_one("#search", Input).value = "no match"
            await pilot.pause()
            assert set(browser.selected) == {AGENT}
            browser.query_one("#search", Input).value = "needle"
            await pilot.pause()
            await pilot.click("#preview")
            await pilot.pause()
            assert presented[0]["stored_bytes"] == 123456
            assert captured[0].selected == (AGENT,)
            assert captured[0].roots == (ROOT,)
            assert browser.reviewed is not None
            assert browser.reviewed.payload() == captured[0].payload()
            assert captured[0].reviewed_guardian_associations is None
            assert browser.reviewed.reviewed_guardian_associations == ()
            await pilot.click("#cancel")
            assert browser.reviewed is None

    asyncio.run(scenario())


def test_exact_directory_archive_and_source_filters_match_mcp_without_storage_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue_data = _mixed_index().catalogue
    reads = []
    known_bytes = 50

    def read(home: Path) -> SessionCatalogue:
        reads.append(home)
        return catalogue_data

    monkeypatch.setattr(ui, "read_session_catalogue", read)
    monkeypatch.setattr(mcp_server, "read_session_catalogue", read)

    async def scenario() -> None:
        service = mcp_server.CatalogueService(tmp_path, capability=McpCapability.READ_ONLY)
        listed = await service.query_catalogue()
        browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path.parent / "receipts")
        async with browser.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            browser.query_one("#cwd", Select).value = _CWD
            browser.query_one("#archive", Select).value = ArchiveState.ARCHIVED
            browser.query_one("#scope", Select).value = "agents"
            await pilot.pause()
            result = await service.query_catalogue(
                snapshot_id=listed["snapshot_id"],
                cwd=_CWD,
                archive_state=ArchiveState.ARCHIVED,
                scope=CatalogueScope.AGENTS,
            )
            assert {entry["id"] for entry in result["histories"]} == {str(_B.value), str(_C.value)}
            assert {item for group in browser.groups for item in group.matching_ids} == {_B, _C}
            assert any(
                group.root.id == _A and _A not in group.matching_ids for group in browser.groups
            )
            assert result["groups"][str(_A.value)]["root"]["id"] == str(_A.value)
            await pilot.click("#select")
            assert set(browser.selected) == {_B, _C}
            assert _A not in browser.selected
            for scope, expected in [
                (CatalogueScope.ORDINARY_AGENTS, {_B}),
                (CatalogueScope.GUARDIANS, {_C}),
            ]:
                browser.query_one("#scope", Select).value = scope
                await pilot.pause()
                result = await service.query_catalogue(
                    snapshot_id=listed["snapshot_id"],
                    cwd=_CWD,
                    archive_state=ArchiveState.ARCHIVED,
                    scope=scope,
                )
                assert {item for group in browser.groups for item in group.matching_ids} == expected
                assert {entry["id"] for entry in result["histories"]} == {
                    str(x.value) for x in expected
                }
                assert set(browser.selected) == {_B, _C}
            browser.query_one("#scope", Select).value = CatalogueScope.ALL
            browser.query_one("#archive", Select).value = ArchiveState.UNKNOWN
            browser.query_one("#minimum", Input).value = "50"
            await pilot.pause()
            result = await service.query_catalogue(
                snapshot_id=listed["snapshot_id"],
                cwd=_CWD,
                archive_state=ArchiveState.UNKNOWN,
                min_bytes=50,
            )
            assert {item for group in browser.groups for item in group.matching_ids} == {_E}
            (entry,) = result["histories"]
            assert entry["stored_bytes"] is None
            assert entry["known_stored_bytes"] == known_bytes
            browser.query_one("#maximum", Input).value = "50"
            await pilot.pause()
            assert not browser.groups
            result = await service.query_catalogue(
                snapshot_id=listed["snapshot_id"],
                cwd=_CWD,
                archive_state=ArchiveState.UNKNOWN,
                min_bytes=50,
                max_bytes=50,
            )
            assert not result["histories"]
            assert reads == [tmp_path, tmp_path]

    asyncio.run(scenario())


def test_preview_cancel_waits_for_owned_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        started, cleaned = asyncio.Event(), asyncio.Event()

        async def preview(_intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.02)
                cleaned.set()
            return {}

        monkeypatch.setattr(ui, "async_preview", preview)
        async with browser.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            await pilot.click("#select")
            await pilot.click("#preview")
            await started.wait()
            await pilot.press("escape")
            assert cleaned.is_set()
            assert browser.receipt is None

    asyncio.run(scenario())


def test_dispatch_cannot_quit_or_dispatch_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    monkeypatch.setattr(ui, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            return report(intent)

        def execute(
            intent: Intent, _helper: Path, _receipt: Path, *, progress: ProgressChannel | None
        ) -> tuple[dict[str, Any], int]:
            assert progress is not None
            operation = AttemptId(UUID(intent.confirmation().operation_id))
            progress.publish(ProgressEvent(ProgressKind.OPERATION, operation))
            progress.publish(ProgressEvent(ProgressKind.ROOT_STARTED, operation, intent.roots[0]))
            calls.append(intent)
            loop.call_soon_threadsafe(entered.set)

            while not release.is_set():
                time.sleep(0.01)
            return {"outcome": "REFUSED", "roots": []}, 3

        loop = asyncio.get_running_loop()
        monkeypatch.setattr(ui, "async_preview", preview)
        monkeypatch.setattr(ui, "apply_intent", execute)
        async with browser.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            await pilot.click("#select")
            await pilot.click("#preview")
            await pilot.pause()
            browser.query_one("#confirm", Input).value = "DELETE"
            await pilot.click("#execute")
            await entered.wait()
            clock[0] = 2.5
            await pilot.pause(0.2)
            text = str(browser.query_one("#progress", Static).render())
            assert browser.reviewed is not None
            assert browser.reviewed.confirmation().operation_id in text
            assert "Waiting 2.5s" in text
            assert str(ROOT.value) in text
            assert browser.progress_current == ROOT
            assert not browser.progress_results
            await pilot.click("#execute")
            await pilot.press("ctrl+q")
            assert browser.dispatching
            assert len(calls) == 1
            assert browser.receipt is not None
            release.set()
            assert browser.dispatch_task is not None
            await browser.dispatch_task

    asyncio.run(scenario())


def test_async_preview_public_report_and_cancellation_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codex_session_gc.cli import console_tasks  # noqa: PLC0415
    from tests.current_storage_fixture import _GRANDCHILD, _MAIN, _native_home  # noqa: PLC0415

    home = tmp_path / "home"
    home.mkdir()
    _native_home(home)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    identifier = ThreadId.parse(_MAIN)
    intent = console_tasks.Intent(home, CUTOFF, (identifier,), (identifier,))

    async def scenario() -> None:
        result = await console_tasks.async_preview(intent)
        assert result["home"] == str(home)
        assert result["selected"] == [_MAIN]
        assert "declaration" not in result
        assert list(temporary.iterdir()) == []
        leaf = console_tasks.Intent(home, CUTOFF, (identifier,), (ThreadId.parse(_GRANDCHILD),))
        bound = await console_tasks.async_preview(leaf, mode=PreviewMode.CONFIRM)
        reviewed = console_tasks.confirmed_intent(leaf, bound)
        assert reviewed.declaration is not None
        metadata = home.stat()
        assert reviewed.declaration.home_identity == (metadata.st_dev, metadata.st_ino)
        assert (
            reviewed.declaration.profile_sha256 == load_closed_work_contract().evidence.digest.hex()
        )
        assert reviewed.declaration.model_dump(mode="json") == bound["declaration"]
        assert list(temporary.iterdir()) == []
        task = asyncio.create_task(console_tasks.async_preview(leaf, mode=PreviewMode.CONFIRM))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert list(temporary.iterdir()) == []

    asyncio.run(scenario())


def test_narrow_terminal_contains_essential_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            footer = browser.query_one("Footer").region.y
            for identifier in (
                "select",
                "clear",
                "selection",
                "preview",
                "cancel",
                "refresh",
                "storage",
                "project-summary",
                "quit",
            ):
                region = browser.query_one("#" + identifier).region
                assert region.x >= 0
                assert region.right <= browser.size.width
                assert region.width > 0
                assert region.height > 0
                assert region.y >= 0
                assert region.bottom <= footer

    asyncio.run(scenario())


def test_narrow_review_actions_remain_reachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            browser._review_mode(enabled=True)
            for identifier in ("execute", "choose-children", "source-preview"):
                browser.query_one("#" + identifier).display = True
            await pilot.pause()
            footer = browser.query_one("Footer").region.y
            for identifier in ("cancel", "quit", "execute", "choose-children", "source-preview"):
                region = browser.query_one("#" + identifier).region
                assert region.width > 0
                assert region.height > 0
                assert region.y >= 0
                assert region.bottom <= footer

    asyncio.run(scenario())


def test_viewport_keeps_chrome_visible_while_content_scrolls_and_resizes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fixed controls remain reachable while the content owns vertical scrolling."""

    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)

        def check_chrome() -> None:
            footer = browser.query_one("Footer").region
            assert footer.y >= 0
            assert footer.bottom <= browser.size.height
            for identifier in (
                "heading",
                "notice",
                "select",
                "clear",
                "preview",
                "cancel",
                "refresh",
                "quit",
            ):
                region = browser.query_one("#" + identifier).region
                assert region.x >= 0
                assert region.right <= browser.size.width
                assert region.y >= 0
                assert region.bottom <= footer.y
            assert browser.screen.scroll_y == 0

        async with browser.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            content = browser.query_one("#content")
            assert content.max_scroll_y > 0
            for offset in (0, content.max_scroll_y):
                content.scroll_to(y=offset, animate=False, immediate=True)
                await pilot.pause()
                check_chrome()
            details = browser.query_one("#details").region
            assert details.bottom <= content.region.bottom
            assert details.bottom > content.region.y
            browser.query_one("#quit").focus()
            await pilot.pause()
            assert browser.focused is browser.query_one("#quit")
            browser.query_one("#search").focus()
            await pilot.pause()
            await browser.animator.wait_for_idle()
            await pilot.pause()
            search = browser.query_one("#search").region
            assert search.y >= content.region.y
            assert search.bottom <= content.region.bottom
            check_chrome()
            browser.query_one("#quit").focus()
            await pilot.pause()
            check_chrome()
            for width, height in ((120, 40), (80, 24)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                check_chrome()

    asyncio.run(scenario())


def test_date_and_byte_filters_match_histories_not_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            browser.query_one("#before", Input).value = "2029-01-01"
            await pilot.pause()
            assert browser.query_one(DataTable).row_count == 0
            browser.query_one("#before", Input).value = "2029-01-02"
            browser.query_one("#minimum", Input).value = "500"
            await pilot.pause()
            await pilot.click("#select")
            assert set(browser.selected) == {AGENT}
            browser.query_one("#scope", Select).value = "main"
            await pilot.pause()
            assert browser.query_one(DataTable).row_count == 0
            assert set(browser.selected) == {AGENT}
            browser.query_one("#before", Input).value = "2029-01-01T00:00:00"
            await pilot.pause()
            assert not browser.valid_filters

    asyncio.run(scenario())


def test_cli_mcp_binds_explicit_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from codex_session_gc.cli import mcp_server  # noqa: PLC0415
    from codex_session_gc.cli.main import main  # noqa: PLC0415

    seen = []

    def run(
        home: Path,
        helper: Path | None,
        receipts: Path | None,
        *,
        capability: McpCapability,
        **options: Path | str | None,
    ) -> int:
        assert helper is None
        assert receipts is None
        assert set(options) == {"codex", "mcp_name"}
        seen.append((home, capability, options["codex"], options["mcp_name"]))
        return 0

    monkeypatch.setattr(mcp_server, "run", run)
    assert main(["mcp", "--home", str(tmp_path)]) == 0
    codex = tmp_path / "codex"
    assert (
        main(
            [
                "mcp",
                "--home",
                str(tmp_path),
                "--read-only",
                "--codex",
                str(codex),
                "--mcp-name",
                "local-registration",
            ]
        )
        == 0
    )
    assert seen == [
        (tmp_path.resolve(), McpCapability.CLEANUP, None, None),
        (tmp_path.resolve(), McpCapability.READ_ONLY, codex, "local-registration"),
    ]
    with pytest.raises(SystemExit):
        main(["mcp"])


def test_review_locks_selection_and_resets_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)

        preview_calls = 0

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            nonlocal preview_calls
            preview_calls += 1
            assert mode is PreviewMode.CONFIRM
            return report(intent)

        monkeypatch.setattr(ui, "async_preview", preview)
        async with browser.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.click("#select")
            await pilot.click("#preview")
            await pilot.pause()
            first_timing = browser.timing
            assert first_timing is not None
            assert "timings:" in str(browser.query_one("#review-timing", Static).render())
            browser.query_one("#confirm", Input).value = "DELETE"
            assert browser.query_one("#clear").disabled
            assert browser.query_one("#refresh").disabled
            assert browser.query_one("#search").disabled
            before = dict(browser.selected)
            await pilot.click("#clear")
            assert browser.selected == before
            footer = browser.query_one("Footer").region.y
            for identifier in ("heading", "notice", "confirm", "execute", "cancel", "quit"):
                region = browser.query_one("#" + identifier).region
                assert region.x >= 0
                assert region.right <= browser.size.width
                assert region.y >= 0
                assert region.bottom <= footer
            await pilot.click("#cancel")
            await pilot.click("#preview")
            await pilot.pause()
            assert browser.query_one("#confirm", Input).value == ""
            assert preview_calls == 2
            assert browser.timing is not first_timing
            assert not browser.query_one("#progress").display
            assert browser.receipt is None

    asyncio.run(scenario())


def test_retention_and_errors_visible_without_executable_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            return {
                **report(intent),
                "deletions": [],
                "retained": [{"id": str(AGENT.value), "reason": "provider retained"}],
                "errors": ["Activity is unknown"],
            }

        monkeypatch.setattr(ui, "async_preview", preview)
        async with browser.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.click("#select")
            await pilot.click("#preview")
            await pilot.pause()
            text = str(browser.query_one("#review-text", Static).render())
            assert "provider retained" in text
            assert "Activity is unknown" in text
            assert browser.reviewed is None
            assert not browser.query_one("#execute").display

    asyncio.run(scenario())


def test_forced_teardown_joins_dispatched_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        entered, release = asyncio.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            return report(intent)

        def execute(
            _intent: Intent, _helper: Path, _receipt: Path, *, progress: ProgressChannel | None
        ) -> tuple[dict[str, Any], int]:
            assert progress is not None
            loop.call_soon_threadsafe(entered.set)
            while not release.is_set():
                time.sleep(0.01)
            return {"outcome": "REFUSED", "roots": []}, 3

        async def complete_later() -> None:
            await asyncio.sleep(0.05)
            release.set()

        monkeypatch.setattr(ui, "async_preview", preview)
        monkeypatch.setattr(ui, "apply_intent", execute)
        async with browser.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.click("#select")
            await pilot.click("#preview")
            await pilot.pause()
            browser.query_one("#confirm", Input).value = "DELETE"
            await pilot.click("#execute")
            await entered.wait()
            completion = asyncio.create_task(complete_later())
            browser.exit()
        await completion
        assert browser.completed_result == ("Outcome: REFUSED", 3)
        assert not browser.dispatching

    asyncio.run(scenario())


def _startup_arguments(home: Path, helper: Path | None, receipts: Path) -> argparse.Namespace:
    arguments = [
        "ui",
        "--home",
        str(home),
        "--cutoff",
        CUTOFF.timestamp.isoformat(),
        "--receipt-dir",
        str(receipts),
    ]
    if helper is not None:
        arguments.extend(("--helper", str(helper)))
    return _parser().parse_args(arguments)


@pytest.mark.parametrize("route", ["implicit", "explicit"])
def test_startup_helper_discovery_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    calls: list[bool] = []
    observed: list[tuple[Path | None, str]] = []

    def discover() -> ui.HelperDiscovery:
        calls.append(True)
        return ui.HelperDiscovery(None, "Installed release helper unavailable: restore release.")

    def finish(browser: ui.SessionApp) -> tuple[str, int]:
        observed.append((browser.helper, browser._heading_text("loading")))
        return "Stopped", 0

    monkeypatch.setattr(ui, "discover_helper", discover)
    monkeypatch.setattr(ui.SessionApp, "run", finish)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    arguments = _startup_arguments(
        tmp_path, Path("/explicit") if route == "explicit" else None, tmp_path.parent
    )
    assert ui.run(arguments) == 0
    assert calls == ([] if route == "explicit" else [True])
    assert observed[0][0] == (Path("/explicit") if route == "explicit" else None)
    if route == "implicit":
        assert "restore release" in observed[0][1]
    else:
        assert "Helper configured: /explicit" in observed[0][1]


@pytest.mark.parametrize("size", [(80, 24), (150, 45)])
def test_helper_status_persists_while_browsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(ui, "read_session_catalogue", lambda _home: catalogue())
        reason = "Installed release helper unavailable: " + "/long-path" * 40 + ". Restore release."
        browser = ui.SessionApp(
            tmp_path, CUTOFF, ui.HelperDiscovery(None, reason), tmp_path / "receipts"
        )
        async with browser.run_test(size=size) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            await pilot.pause()
            heading = browser.query_one("#heading", Static)
            assert reason in str(heading.content)
            assert heading.region.height <= 4
            assert browser.query_one("#actions").region.bottom <= size[1]
            browser.query_one("#search", Input).value = "Website"
            await pilot.pause()
            assert reason in str(heading.content)
            table = browser.query_one("#sessions", DataTable)
            assert table.row_count > 0
            table.focus()
            await pilot.pause()
            await browser.action_mark_keep()
            assert reason in str(browser.query_one("#notice", Static).content)
            await browser._dispatch(cast("Any", None))
            assert reason in str(browser.query_one("#notice", Static).content)

        available = ui.SessionApp(
            tmp_path,
            CUTOFF,
            ui.HelperDiscovery(Path("/qualified-helper"), None),
            tmp_path / "receipts",
        )
        async with available.run_test(size=size) as pilot:
            assert available.load_task is not None
            await available.load_task
            await pilot.pause()
            assert "Helper available: /qualified-helper" in str(
                available.query_one("#heading", Static).content
            )

    asyncio.run(asyncio.wait_for(scenario(), timeout=20))


def test_missing_postdispatch_result_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def close_without_result(browser: ui.SessionApp) -> None:
        browser.receipt = tmp_path.parent / "preserved-receipt.sqlite"

    monkeypatch.setattr(ui.SessionApp, "run", close_without_result)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    arguments = _startup_arguments(tmp_path, Path("/helper"), tmp_path.parent)
    unknown_status = 4
    assert ui.run(arguments) == unknown_status
    output = capsys.readouterr().out
    assert "UNKNOWN" in output
    assert "Receipt:" in output
    assert "do not retry" in output


def test_console_renders_timings_outside_the_completed_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result = ("Outcome: REFUSED", 3)

    def finish(browser: ui.SessionApp) -> tuple[str, int]:
        browser.timing = ui.TimingObserver("apply")
        browser.timing.finish()
        browser.completed_result = result
        return result

    monkeypatch.setattr(ui.SessionApp, "run", finish)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    arguments = _startup_arguments(tmp_path, Path("/helper"), tmp_path.parent)
    assert ui.run(arguments) == result[1]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == result[0]
    assert lines[1].startswith("timings: ")


@pytest.mark.parametrize("size", [(80, 24), (120, 40)])
def test_title_and_three_sizes_visible_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        own, agents = 9 * 1024**4, 3 * 1024**4
        base = catalogue()
        root = replace(
            base.entries[0],
            title="DistinctTitle" + "x" * 283753,
            stored_bytes=own,
            known_stored_bytes=own,
            physical_rollouts=(_stored_rollout(ROOT, own),),
        )
        agent = replace(
            base.entries[1],
            stored_bytes=agents,
            known_stored_bytes=agents,
            physical_rollouts=(_stored_rollout(AGENT, agents),),
        )
        monkeypatch.setattr(
            ui,
            "read_session_catalogue",
            lambda _home: SessionCatalogue((root, agent), (), source_changed=False),
        )
        async with browser.run_test(size=size) as pilot:
            await pilot.pause()
            document = ET.fromstring(browser.export_screenshot())  # noqa: S314 — owned rendering
            text = " ".join(
                "".join(node.itertext()) for node in document.iter() if node.tag.endswith("}text")
            ).replace("\u00a0", " ")
            headers = [
                str(column.label) for column in browser.query_one(DataTable).ordered_columns[:4]
            ]
            for visible in (*headers, "DistinctTitle", "9.00 TiB", "3.00 TiB", "12.00 TiB"):
                assert visible in text
            browser.query_one(DataTable).focus()
            await pilot.press("down", "up")
            details = str(browser.query_one("#details", Static).render())
            for value in (own, agents, own + agents):
                assert f"{value:,} stored bytes" in details

    asyncio.run(scenario())


@pytest.mark.parametrize("answer", ["delete", "Y", "DELETE ", ""])
def test_dispatch_requires_literal_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        calls = []

        async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            return report(intent)

        def execute(*_args: object, progress: ProgressChannel | None) -> tuple[dict[str, Any], int]:
            assert progress is not None
            calls.append(True)
            return {"outcome": "REFUSED", "roots": []}, 3

        monkeypatch.setattr(ui, "async_preview", preview)
        monkeypatch.setattr(ui, "apply_intent", execute)
        async with browser.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.click("#select")
            await pilot.click("#preview")
            await pilot.pause()
            browser.query_one("#confirm", Input).value = answer
            await pilot.click("#execute")
            assert not calls
            assert browser.receipt is None
            assert browser.reviewed is not None

    asyncio.run(scenario())


def test_preview_cancellation_reaps_actual_owned_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codex_session_gc.cli import console_tasks  # noqa: PLC0415

    async def scenario() -> None:
        launched = asyncio.Event()
        processes = []
        original = asyncio.create_subprocess_exec

        def observe_launch(
            call: Callable[P, Awaitable[asyncio.subprocess.Process]],
        ) -> Callable[P, Awaitable[asyncio.subprocess.Process]]:
            async def launch(*args: P.args, **kwargs: P.kwargs) -> asyncio.subprocess.Process:
                process = await call(*args, **kwargs)
                processes.append(process)
                launched.set()
                return process

            return launch

        monkeypatch.setattr(asyncio, "create_subprocess_exec", observe_launch(original))
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        intent = console_tasks.Intent(tmp_path / "home", CUTOFF, (ROOT,), (ROOT,))
        task = asyncio.create_task(console_tasks.async_preview(intent))
        await asyncio.wait_for(launched.wait(), timeout=5)
        assert processes[0].returncode is None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(lambda: processes[0].returncode) is not None
        assert await asyncio.to_thread(lambda: list(tmp_path.iterdir())) == []

    with tempfile.TemporaryDirectory(prefix="gc-preview-worker-", dir=tmp_path.parent) as directory:
        (Path(directory) / "gc_preview_sleep_worker.py").write_text("import time\ntime.sleep(60)\n")
        search_path = os.pathsep.join(filter(None, (directory, os.environ.get("PYTHONPATH", ""))))
        monkeypatch.setenv("PYTHONPATH", search_path)
        monkeypatch.setattr(console_tasks, "__name__", "gc_preview_sleep_worker")
        asyncio.run(scenario())


def test_orphan_guardian_and_unknown_sources_are_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        template = catalogue().entries[0]
        guardian = replace(template, title="Guardian history", source=SessionSource.GUARDIAN)
        unknown = replace(
            template,
            id=AGENT,
            root_id=AGENT,
            children=(),
            title="Unclassified history",
            source=SessionSource.UNKNOWN,
        )
        monkeypatch.setattr(
            ui,
            "read_session_catalogue",
            lambda _home: SessionCatalogue((guardian, unknown), (), source_changed=False),
        )
        async with browser.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            table = browser.query_one(DataTable)
            captions = [str(table.get_row_at(index)[0]) for index in range(table.row_count)]
            assert any("Guardian history [guardian]" in caption for caption in captions)
            assert any("Unclassified history [unknown]" in caption for caption in captions)
            table.move_cursor(row=0)
            await pilot.pause()
            assert "Source:" in str(browser.query_one("#details", Static).render())
            browser.query_one("#scope", Select).value = "main"
            await pilot.pause()
            assert table.row_count == 0

    asyncio.run(scenario())


def test_mixed_format_catalogue_has_same_stored_total_in_textual_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from compression.zstd import compress  # noqa: PLC0415

    from codex_session_gc.cli.mcp_server import CatalogueService  # noqa: PLC0415
    from codex_session_gc.inventory.catalogue import read_session_catalogue  # noqa: PLC0415
    from tests.current_storage_fixture import _A  # noqa: PLC0415
    from tests.current_storage_fixture import _catalogue_home as make_home  # noqa: PLC0415

    make_home(tmp_path)
    original = tmp_path / "sessions" / f"rollout-2026-06-01T00-00-00-{_A}.jsonl"
    compressed = original.with_name(original.name + ".zst")
    compressed.write_bytes(compress(original.read_bytes()))
    original.unlink()
    old = original.with_name(original.name.replace(f"{_A}.jsonl", f"{_A}_{AGENT.value}.jsonl"))
    old.write_bytes(b"old immutable history" * 10)
    snapshot = read_session_catalogue(tmp_path)
    own = compressed.stat().st_size + old.stat().st_size
    monkeypatch.setattr(ui, "read_session_catalogue", lambda _home: snapshot)

    async def scenario() -> None:
        public = await CatalogueService(tmp_path).query_catalogue()
        row = next(item for item in public["histories"] if item["id"] == _A)
        assert row["stored_bytes"] == row["known_stored_bytes"] == own
        assert row["physical_lineage"] == "unknown"
        browser = ui.SessionApp(
            tmp_path, CUTOFF, Path("/qualified-helper"), tmp_path.parent / "receipts"
        )
        async with browser.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            browser.query_one(DataTable).focus()
            await pilot.press("down", "up")
            details = str(browser.query_one("#details", Static).render())
            assert f"{own:,} stored bytes" in details
            assert "plain, zstd" in details
            assert str(AGENT.value) in details
            assert "physical lineage unknown" in details
            assert "conditional reclaim: unknown" in details

    asyncio.run(scenario())


@pytest.mark.parametrize("teardown", ["quit", "unmount"])
@pytest.mark.parametrize("read_error", [False, True])
def test_catalogue_load_teardown_joins_actual_metadata_borrowers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, teardown: str, *, read_error: bool
) -> None:
    catalogue_home(tmp_path)
    entered, release = threading.Event(), threading.Event()
    loans: list[int] = []
    workers: set[threading.Thread] = set()
    lock = threading.Lock()
    original_stat = os.stat

    def delayed_stat(path: Any, **kwargs: Any) -> os.stat_result:  # noqa: ANN401
        if kwargs.get("dir_fd") is not None:
            with lock:
                first = not loans
                loans.append(kwargs["dir_fd"])
                workers.add(threading.current_thread())
            if first:
                entered.set()
                assert release.wait(10)
                if read_error:
                    message = "metadata observation failed"
                    raise RuntimeError(message)
        return original_stat(path, **kwargs)

    monkeypatch.setattr(os, "stat", delayed_stat)

    async def scenario() -> None:
        browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path / "unused-receipts")
        stopping = asyncio.Event()

        async def drive() -> None:
            async with browser.run_test(size=(120, 40)):
                assert await asyncio.to_thread(entered.wait, 5)
                stopping.set()
                if teardown == "quit":
                    await browser.action_quit()
                else:
                    browser.exit()

        driver = asyncio.create_task(drive())
        try:
            await asyncio.wait_for(stopping.wait(), 10)
            await asyncio.sleep(0.05)
            assert not driver.done()
            assert loans
            assert os.fstat(loans[0])
        finally:
            release.set()
            await asyncio.wait_for(driver, 15)
        assert all(not worker.is_alive() for worker in workers)
        for descriptor in set(loans):
            with pytest.raises(OSError):  # noqa: PT011
                os.fstat(descriptor)
        assert browser.completed_result is None
        assert not (tmp_path / "unused-receipts").exists()

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_global_history_order_matches_mcp_pages_and_preserves_exact_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The largest agent can belong to the smaller work; context never becomes selection."""
    root, agent = catalogue().entries
    root = replace(
        root,
        title="Large work",
        stored_bytes=1000,
        known_stored_bytes=1000,
        physical_rollouts=(_stored_rollout(ROOT, 1000),),
    )
    agent = replace(
        agent,
        title="Smaller agent",
        stored_bytes=100,
        known_stored_bytes=100,
        physical_rollouts=(_stored_rollout(AGENT, 100),),
    )
    small = replace(
        root,
        id=_C,
        root_id=_C,
        title="Small work",
        children=(_E,),
        stored_bytes=1,
        known_stored_bytes=1,
        physical_rollouts=(_stored_rollout(_C, 1),),
    )
    largest = replace(
        agent,
        id=_E,
        root_id=_C,
        parent_id=_C,
        title="Largest agent",
        stored_bytes=500,
        known_stored_bytes=500,
        physical_rollouts=(_stored_rollout(_E, 500),),
        last_activity=datetime(2025, 1, 1, tzinfo=UTC),
    )
    observed = SessionCatalogue((root, agent, small, largest), (), source_changed=False)
    monkeypatch.setattr(ui, "read_session_catalogue", lambda _home: observed)
    monkeypatch.setattr(mcp_server, "read_session_catalogue", lambda _home: observed)
    reviewed = []

    async def preview(intent: Intent, **_kwargs: object) -> dict[str, Any]:
        reviewed.append(intent)
        return report(intent)

    monkeypatch.setattr(ui, "async_preview", preview)

    async def scenario() -> None:
        service = mcp_server.CatalogueService(tmp_path)
        first = await service.query_catalogue(
            scope=CatalogueScope.AGENTS,
            order_target="history",
            sort="stored_bytes",
            direction="desc",
            limit=1,
        )
        second = await service.query_catalogue(
            snapshot_id=first["snapshot_id"],
            scope=CatalogueScope.AGENTS,
            order_target="history",
            sort="stored_bytes",
            direction="desc",
            offset=1,
            limit=1,
        )
        expected, work_totals = [_E, AGENT], (501, 1100)
        assert [row["id"] for page in (first, second) for row in page["histories"]] == [
            str(value.value) for value in expected
        ]
        assert first["order"] == {"target": "history", "field": "stored_bytes", "direction": "desc"}
        assert (
            first["groups"][str(_C.value)]["total_stored_bytes"],
            second["groups"][str(ROOT.value)]["total_stored_bytes"],
        ) == work_totals
        oldest = await service.query_catalogue(
            snapshot_id=first["snapshot_id"],
            scope=CatalogueScope.AGENTS,
            roots=[str(_C.value)],
            order_target="history",
            sort="activity",
            direction="asc",
        )
        assert [row["id"] for row in oldest["histories"]] == [str(_E.value)]
        for target, field in _INVALID_SORT_PAIRS:
            with pytest.raises(ValueError, match=r"(?i)(order|sort)"):
                await service.query_catalogue(order_target=target, sort=field)
        browser = ui.SessionApp(
            tmp_path, CUTOFF, Path("/qualified-helper"), tmp_path.parent / "receipts"
        )
        async with browser.run_test(size=(120, 40)) as pilot:
            while not browser.query_one(DataTable).row_count:
                await pilot.pause(0.01)
            browser.query_one("#scope", Select).value = CatalogueScope.AGENTS
            browser.query_one("#order-target", Select).value = "history"
            await pilot.pause()
            assert browser.query_one("#sort", Select).value == "stored_bytes"
            assert [identifier for _group, identifier in browser.row_map.values()] == expected
            table = browser.query_one(DataTable)
            table.move_cursor(row=0)
            table.focus()
            await pilot.press("space")
            assert browser.selected == {_E: _C}
            browser.query_one("#direction", Select).value = "asc"
            await pilot.pause()
            assert [identifier for _group, identifier in browser.row_map.values()] == [AGENT, _E]
            assert browser.selected == {_E: _C}
            await pilot.click("#preview")
            while not browser.query_one("#confirm", Input).display:
                await pilot.pause(0.01)
            assert reviewed[0].selected == (_E,)
            assert reviewed[0].roots == (_C,)

    asyncio.run(asyncio.wait_for(scenario(), timeout=45))


def test_storage_screen_keys_preserve_catalogue_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        metric = {"known_bytes": 0, "unknown_objects": 0}
        summary = {
            "storage_snapshot_id": "storage/test",
            "fs_coverage": "complete",
            "sql_coverage": "partial",
            "totals": {"logical_file_bytes": metric, "allocated_bytes": metric},
            "categories": [],
            "counts_by_reason": {},
        }

        async def overview(*, refresh: bool = False) -> dict[str, Any]:  # noqa: ARG001
            return summary

        monkeypatch.setattr(browser.storage, "overview", overview)
        monkeypatch.setattr(
            browser.storage,
            "objects",
            lambda *_args, **_kwargs: {"items": [], "next_offset": None},
        )
        async with browser.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            browser.selected[ROOT] = ROOT
            for key in ("escape", "q"):
                await pilot.click("#storage")
                await pilot.pause()
                assert isinstance(browser.screen, ui.StorageScreen)
                await pilot.press("space")
                assert browser.selected == {ROOT: ROOT}
                await pilot.press(key)
                await pilot.pause()
                assert not isinstance(browser.screen, ui.StorageScreen)
                assert browser.selected == {ROOT: ROOT}
            await pilot.click("#storage")
            await pilot.pause()
            await pilot.click("#storage-back")
            await pilot.pause()
            assert browser.selected == {ROOT: ROOT}

    asyncio.run(scenario())


def test_storage_live_fixture_matches_cli_and_mcp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    catalogue_home(tmp_path)
    missing = f"rollout-2026-06-01T00-00-00-{UUID(int=900)}.jsonl"
    (tmp_path / "sessions" / missing).write_bytes(b"unindexed history")
    assert main(["storage", "--home", str(tmp_path), "--json", "--objects", "missing"]) == 0
    expected = json.loads(capsys.readouterr().out)

    async def scenario() -> None:
        server = mcp_server.CatalogueService(tmp_path, capability=McpCapability.READ_ONLY)
        overview = await server.storage_overview()
        page = await server.storage_objects(overview["storage_snapshot_id"], association="missing")
        assert overview["totals"] == expected["totals"]
        assert page["items"] == expected["objects"]["items"]
        await server.storage.close()
        browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path / "receipts")
        async with browser.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            await pilot.click("#storage")
            await pilot.pause()
            assert isinstance(browser.screen, ui.StorageScreen)
            screen = browser.screen
            while screen.summary is None:
                await pilot.pause(0.01)
            assert screen.summary["totals"] == expected["totals"]
            assert screen.summary["categories"] == tuple(expected["categories"])
            screen.query_one("#storage-filter", Select).value = "missing"
            await pilot.pause()
            table = screen.query_one("#storage-objects", DataTable)
            assert table.row_count == 1
            assert missing in str(table.get_row_at(0)[0])

    asyncio.run(asyncio.wait_for(scenario(), timeout=20))


def test_project_summary_preserves_selection_and_drills_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        snapshot = catalogue()
        root, agent = snapshot.entries
        multi_project = replace(snapshot, entries=(root, replace(agent, cwd="/another-project")))
        monkeypatch.setattr(ui, "read_session_catalogue", lambda _home: multi_project)
        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            await pilot.pause()
            browser.selected[ROOT] = ROOT
            assert await pilot.click("#project-summary", offset=(3, 1))
            await pilot.pause()
            assert browser.screen.id != "_default", browser.query_one("#notice", Static).content
            assert browser.screen.query_one("#project-table", DataTable).row_count == len(
                multi_project.entries
            )
            overall = str(browser.screen.query_one("#project-overall", Static).content)
            assert "main:" in overall
            assert "closed_agents:" in overall
            assert "unknown_status_agents:" in overall
            await pilot.press("escape")
            await pilot.pause()
            assert browser.selected == {ROOT: ROOT}
            assert await pilot.click("#project-summary", offset=(3, 1))
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            assert browser.selected == {ROOT: ROOT}
            assert isinstance(browser.query_one("#cwd", Select).value, str)

    asyncio.run(scenario())


def test_project_summary_refuses_invalid_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            browser.query_one("#minimum", Input).value = "invalid"
            await pilot.pause()
            assert not browser.valid_filters
            await pilot.click("#project-summary")
            await pilot.pause()
            assert browser.screen is browser.screen_stack[0]

    asyncio.run(scenario())


def test_project_summary_refuses_pending_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            pending = asyncio.create_task(asyncio.Event().wait())
            browser.load_task = pending
            try:
                await pilot.click("#project-summary")
                await pilot.pause()
                assert browser.screen is browser.screen_stack[0]
            finally:
                pending.cancel()

    asyncio.run(scenario())


def test_clearing_date_previews_exact_selected_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codex_session_gc.domain import ExactIds  # noqa: PLC0415

    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        captured = []

        async def observe(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            captured.append(intent)
            return {
                **intent.payload(),
                "errors": ["test stop"],
                "deletions": [],
                "retained": [],
                "sizes": [],
                "guardian_associations": [],
                "shared_retained_bytes": 0,
                "conditional_reclaim_bytes": 0,
            }

        monkeypatch.setattr(ui, "async_preview", observe)
        async with browser.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            browser.query_one("#before", Input).value = ""
            await pilot.pause()
            assert browser.cutoff is None
            await pilot.click("#select")
            await pilot.click("#preview")
            await pilot.pause()
            assert captured
            assert isinstance(captured[0].cutoff, ExactIds)
            assert captured[0].cutoff.ids == frozenset(captured[0].selected)

    asyncio.run(scenario())


def test_guided_progress_requires_exact_confirmed_child_effects(tmp_path: Path) -> None:
    """A partial or different result cannot authorize the next preview."""
    child = str(AGENT.value)
    target = SimpleNamespace(
        thread_id=child, rollouts=(SimpleNamespace(rollout_path="/observed/child"),)
    )
    intent = SimpleNamespace(
        selected=(AGENT,),
        roots=(ROOT,),
        confirmation=lambda: SimpleNamespace(physical_manifest=(target,), operation_id="operation"),
    )
    browser = ui.SessionApp(tmp_path, CUTOFF, None, tmp_path)
    browser.guided_child_roots = {AGENT: ROOT}
    report = {
        "outcome": "confirmed",
        "attemptId": "operation",
        "lifecycleUnresolved": False,
        "roots": [
            {
                "status": "confirmed",
                "root": str(ROOT.value),
                "selectedThreads": [child],
                "nativeReceipt": {"removed_rollouts": ["/observed/child"]},
            }
        ],
    }
    assert browser._matching_child_result(intent, report, 0)
    assert not browser._matching_child_result(intent, {**report, "outcome": "partial"}, 0)
    assert not browser._matching_child_result(intent, {**report, "lifecycleUnresolved": True}, 0)
    report["roots"][0]["nativeReceipt"]["removed_rollouts"] = ["/different"]
    assert not browser._matching_child_result(intent, report, 0)


@pytest.mark.parametrize("current_source", [None, _A])
def test_guided_child_preview_refuses_changed_attachment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, current_source: ThreadId | None
) -> None:
    """A new preview cannot carry the old attachment relation into confirmation."""
    browser = app(tmp_path, monkeypatch)
    source = str(ROOT.value)
    child = str(AGENT.value)
    metadata = tmp_path.stat()

    async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
        assert mode is PreviewMode.CONFIRM
        answer = report(intent)
        if intent.selected == (ROOT,):
            answer["attachment_cleanup"] = {
                "home_identity": [metadata.st_dev, metadata.st_ino],
                "truncated": False,
                "sources": [
                    {
                        "id": source,
                        "root_id": source,
                        "children": [{"id": child, "root_id": source, "selected": False}],
                    }
                ],
            }
        else:
            assert intent.selected == (AGENT,)
            answer["selected_attachments"] = (
                {} if current_source is None else {child: str(current_source.value)}
            )
        return answer

    async def scenario() -> None:
        async with browser.run_test(size=(160, 55)):
            browser.selected = {ROOT: ROOT}
            browser._start_preview()
            assert browser.preview_task is not None
            await browser.preview_task
            browser.query_one("#child-ids", Input).value = child
            browser._choose_children()
            assert browser.preview_task is not None
            await browser.preview_task
            assert browser.reviewed is None
            assert not browser.query_one("#confirm", Input).display
            assert "Child attachments changed" in str(browser.query_one("#notice", Static).render())

    monkeypatch.setattr(ui, "async_preview", preview)
    asyncio.run(scenario())


def test_console_rejects_replacement_before_any_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Selections made on the original home never prepare a replacement home."""
    codex_dir = tmp_path / "home"
    codex_dir.mkdir()
    browser = app(codex_dir, monkeypatch)

    async def scenario() -> None:
        async with browser.run_test(size=(160, 55)):
            browser.selected = {ROOT: ROOT}
            await asyncio.to_thread(codex_dir.rename, tmp_path / "original")
            await asyncio.to_thread(codex_dir.mkdir)
            browser._start_preview()
            assert browser.preview_task is None
            assert browser.reviewed is None
            assert "Home changed" in str(browser.query_one("#notice", Static).render())

    asyncio.run(scenario())


def test_rule_review_refresh_cannot_expand_prior_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    monkeypatch.setattr(ui, "read_session_catalogue", lambda _home: catalogue())
    calls: list[frozenset[ThreadId] | None] = []

    def evaluate(
        home: Path, _rule: object, *, prior_ids: frozenset[ThreadId] | None, prior_cutoff: object
    ) -> SimpleNamespace:
        assert prior_cutoff is None if prior_ids is None else prior_cutoff == CUTOFF.timestamp
        calls.append(prior_ids)
        matches = (
            [ROOT, AGENT]
            if prior_ids is None
            else [item for item in (ROOT, AGENT) if item in prior_ids and item != AGENT]
        )
        metadata = home.stat()
        return SimpleNamespace(
            identity=(metadata.st_dev, metadata.st_ino),
            rule=_rule,
            report={
                "home_identity": [metadata.st_dev, metadata.st_ino],
                "rule_matches": [str(x.value) for x in matches],
                "match_roots": {str(x.value): str(ROOT.value) for x in matches},
                "cutoff": CUTOFF.timestamp.isoformat(),
                "evaluated_at": "2030-02-01T00:00:00+00:00",
                "removed_ids": [str(AGENT.value)] if prior_ids else [],
                "errors": [],
                "unresolved_ids": [],
            },
        )

    monkeypatch.setattr(ui, "observe_policy", evaluate)

    async def direct(function: Any, *args: object, **kwargs: object) -> Any:  # noqa: ANN401
        return function(*args, **kwargs)

    monkeypatch.setattr(ui.asyncio, "to_thread", direct)
    browser = ui.SessionApp(tmp_path, None, Path("/helper"), tmp_path / "receipts", rule_path)
    monkeypatch.setattr(browser, "query_one", lambda *_args, **_kwargs: SimpleNamespace(value=""))
    monkeypatch.setattr(browser, "_render_rows", lambda: None)
    monkeypatch.setattr(browser, "_notice", lambda _message: None)
    monkeypatch.setattr(browser, "_review_mode", lambda **_kwargs: None)
    captured: list[Intent] = []

    async def preview(intent: Intent) -> None:
        captured.append(intent)

    monkeypatch.setattr(browser, "_preview", preview)

    async def exercise() -> None:
        await browser._run_rule(fresh=True)
        assert set(browser.selected) == {ROOT, AGENT}
        await browser._rule_review()
        assert calls == [None, frozenset({ROOT, AGENT})]
        assert set(captured[0].selected) == {ROOT}
        assert captured[0].cutoff == CUTOFF
        assert str(AGENT.value) in browser.rule_observation

    asyncio.run(asyncio.wait_for(exercise(), 3))


def test_rule_rechecks_resolved_location_before_read(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "rule.json"
    inside = home / "rule.json"
    outside.write_text('{"version":1,"history_kind":"all"}')
    inside.write_text('{"version":1,"history_kind":"all"}')
    assert ui._read_rule_file(outside, home)
    outside.unlink()
    outside.symlink_to(inside)
    with pytest.raises(ValueError, match="outside"):
        ui._read_rule_file(outside, home)


def test_accumulated_selection_screen_keeps_invalid_filter_and_removes_exact_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = 0

    def read_catalogue(_home: Path) -> ui.SessionCatalogue:
        nonlocal scans
        scans += 1
        return catalogue()

    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        monkeypatch.setattr(ui, "read_session_catalogue", read_catalogue)
        async with browser.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            assert scans == 1
            browser.selected = {ROOT: ROOT, AGENT: ROOT}
            browser.query_one("#minimum", Input).value = "invalid"
            await pilot.pause()
            assert not browser.valid_filters
            await pilot.click("#selection")
            await pilot.pause()
            screen = browser.screen
            assert isinstance(screen, ui.SelectionScreen)
            assert screen.projection.visible is None
            assert len(screen.projection.rows) == 2
            removed = screen.rows[0][0]
            await pilot.click("#remove-selection")
            await pilot.pause()
            assert set(browser.selected) == {ROOT, AGENT} - {removed}
            assert scans == 1

    asyncio.run(scenario())


def test_selection_controls_remain_reachable_with_many_rows_on_narrow_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            browser.selected = {ThreadId(UUID(int=n)): ROOT for n in range(1, 101)}
            await pilot.click("#selection")
            await pilot.pause()
            screen = browser.screen
            assert isinstance(screen, ui.SelectionScreen)
            assert screen.query_one("#selection-table", DataTable).row_count == 100
            for identifier in ("remove-selection", "selection-back"):
                region = screen.query_one("#" + identifier).region
                assert region.y >= 0
                assert region.bottom <= browser.size.height
                assert region.height > 0
            removed = screen.rows[0][0]
            await pilot.click("#remove-selection")
            await pilot.pause()
            assert removed not in browser.selected
            assert len(browser.selected) == 99

    asyncio.run(scenario())


def test_catalogue_actions_and_row_events_are_scoped_to_active_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        snapshot = catalogue()
        monkeypatch.setattr(
            ui,
            "read_session_catalogue",
            lambda _home: replace(
                snapshot, entries=(snapshot.entries[0], replace(snapshot.entries[1], title="Agent"))
            ),
        )
        keep_calls: list[tuple[ThreadId, object]] = []
        rule_calls: list[bool] = []

        def change(
            _home: object, _helper: object, identifier: ThreadId, action: object, **_kwargs: object
        ) -> dict[str, str]:
            keep_calls.append((identifier, action))
            return {"status": "ok", "detail": "test"}

        async def run_rule(*, fresh: bool, snapshot: tuple[object, ...] | None = None) -> None:
            rule_calls.append(fresh if snapshot is not None else False)

        monkeypatch.setattr(ui, "change_keep", change)
        monkeypatch.setattr(browser, "_run_rule", run_rule)
        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            table = browser.query_one("#sessions", DataTable)
            browser.rule_path = tmp_path / "rule"
            browser.selected = {AGENT: ROOT}
            await pilot.click("#selection")
            await pilot.pause()
            secondary = browser.screen.query_one("#selection-table", DataTable)
            assert secondary.row_count == 1
            secondary.focus()
            await pilot.press("k", "u", "space", "r")
            await pilot.pause()
            assert browser.selected == {AGENT: ROOT}
            assert not keep_calls
            assert not rule_calls
            await pilot.click("#remove-selection")
            await pilot.pause()
            assert not browser.selected
            table.focus()
            await pilot.press("k", "u", "space", "r")
            await pilot.pause()
            assert [item[0] for item in keep_calls] == [ROOT, ROOT]
            assert browser.selected == {ROOT: ROOT, AGENT: ROOT}
            assert rule_calls == [True]
            browser.query_one("#order-target", Select).value = "history"
            await pilot.pause()
            table.move_cursor(row=table.get_row_index(f"h:{ROOT.value}"))
            await pilot.pause()
            search = browser.query_one("#search", Input)
            search.focus()
            assert str(ROOT.value) in str(browser.query_one("#details", Static).content)
            assert str(AGENT.value) not in str(browser.query_one("#details", Static).content)
            search.value = "Agent"
            await pilot.pause()
            assert browser.focused is search
            assert str(AGENT.value) in str(browser.query_one("#details", Static).content)

    asyncio.run(asyncio.wait_for(scenario(), timeout=20))


def test_secondary_table_events_cannot_change_catalogue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = app(tmp_path, monkeypatch)
    catalogue_table = DataTable()
    other_table = DataTable()
    current_calls: list[bool] = []
    monkeypatch.setattr(browser, "query_one", lambda *_args: catalogue_table)
    monkeypatch.setattr(browser, "_catalogue_active", lambda: True)
    monkeypatch.setattr(browser, "_current", lambda: current_calls.append(True))
    key = RowKey("other")
    browser.on_data_table_row_selected(DataTable.RowSelected(other_table, 0, key))
    browser.on_data_table_row_highlighted(DataTable.RowHighlighted(other_table, 0, key))
    monkeypatch.setattr(browser, "_catalogue_active", lambda: False)
    browser.on_data_table_row_selected(DataTable.RowSelected(catalogue_table, 0, key))
    browser.on_data_table_row_highlighted(DataTable.RowHighlighted(catalogue_table, 0, key))
    assert not current_calls


@pytest.mark.parametrize("size", [(80, 24), (150, 45)])
def test_current_details_survive_filter_and_project_reordering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        snapshot = catalogue()
        root, agent = snapshot.entries
        third_id = ThreadId.parse("00000000-0000-7000-8000-000000000003")
        prefix = "/shared-prefix-which-exceeds-thirty-characters/" + "longsegment/" * 160
        paths = (prefix + "first\nend", prefix + "second\tend", prefix + "third\x1bend")
        snapshot = replace(
            snapshot,
            entries=(
                replace(root, cwd=paths[0]),
                replace(agent, cwd=paths[1]),
                replace(
                    root,
                    id=third_id,
                    root_id=third_id,
                    children=(),
                    cwd=paths[2],
                    physical_rollouts=(_stored_rollout(third_id, 100),),
                ),
            ),
        )
        reads: list[int] = []

        def read(_home: Path) -> SessionCatalogue:
            reads.append(1)
            return snapshot

        monkeypatch.setattr(ui, "read_session_catalogue", read)
        async with browser.run_test(size=size) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            await pilot.pause()
            browser.selected = {ROOT: ROOT, AGENT: ROOT}
            table = browser.query_one("#sessions", DataTable)
            old = DataTable.RowHighlighted(
                table,
                table.cursor_row,
                table.coordinate_to_cell_key(table.cursor_coordinate).row_key,
            )
            search = browser.query_one("#search", Input)
            search.focus()
            search.value = "no matching history"
            await pilot.pause()
            assert table.row_count == 0
            assert str(browser.query_one("#details", Static).content) == ""
            browser.on_data_table_row_highlighted(old)
            assert str(browser.query_one("#details", Static).content) == ""
            search.value = ""
            await pilot.pause()
            assert table.row_count
            assert "Work:" in str(browser.query_one("#details", Static).content)
            table.move_cursor(row=table.row_count - 1)
            await pilot.pause()
            current_details = str(browser.query_one("#details", Static).content)
            browser.on_data_table_row_highlighted(old)
            assert str(browser.query_one("#details", Static).content) == current_details
            assert browser.selected == {ROOT: ROOT, AGENT: ROOT}
            await _check_current_project_details(browser, pilot)
            assert reads == [1]

    asyncio.run(asyncio.wait_for(scenario(), timeout=30))


async def _check_current_project_details(
    browser: ui.SessionApp, pilot: Pilot[tuple[str, int]]
) -> None:
    button = browser.query_one("#project-summary", ui.Button)
    await browser.on_button_pressed(ui.Button.Pressed(button))
    await pilot.pause()
    screen = browser.screen
    projects = screen.query_one("#project-table", DataTable)
    assert projects.row_count == 3
    screen.scroll_end(animate=False)
    await pilot.pause()
    initial_suffix = screen.paths[projects.cursor_row].split("/")[-1][:5]
    assert initial_suffix in browser.export_screenshot()
    stale = DataTable.RowHighlighted(
        projects,
        projects.cursor_row,
        projects.coordinate_to_cell_key(projects.cursor_coordinate).row_key,
    )
    projects.move_cursor(row=2)
    await pilot.pause()
    current_details = str(screen.query_one("#project-detail", Static).content)
    screen.on_data_table_row_highlighted(stale)
    assert str(screen.query_one("#project-detail", Static).content) == current_details
    for rank in ("stored_bytes", "closed_agent_bytes"):
        screen.query_one("#project-rank", Select).value = rank
        await pilot.pause()
        for row in range(3):
            projects.move_cursor(row=row)
            await pilot.pause()
            screen.scroll_end(animate=False)
            await pilot.pause()
            path = screen.paths[row]
            escaped = path.encode("unicode_escape").decode()
            assert escaped in str(screen.query_one("#project-detail", Static).content)
            assert path.split("/")[-1].split("\n")[0].split("\t")[0].split("\x1b")[0] in (
                browser.export_screenshot()
            )
    expected = screen.paths[projects.cursor_row]
    screen.on_data_table_row_selected(
        DataTable.RowSelected(
            projects,
            projects.cursor_row,
            projects.coordinate_to_cell_key(projects.cursor_coordinate).row_key,
        )
    )
    await pilot.pause()
    assert browser.query_one("#cwd", Select).value == expected
    assert browser.selected == {ROOT: ROOT, AGENT: ROOT}


def test_invalid_timestamp_preserves_selection_for_filter_correction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        browser = app(tmp_path, monkeypatch)
        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            browser.selected = {ROOT: ROOT, AGENT: ROOT}
            field = browser.query_one("#before", Input)
            field.value = "2026-06-01t01:00:00+03:00"
            await pilot.pause()
            assert not browser.valid_filters
            assert browser.selected == {ROOT: ROOT, AGENT: ROOT}
            field.value = "2026-06-01T00:00:00Z"
            await pilot.pause()
            assert browser.valid_filters
            assert browser.selected == {ROOT: ROOT, AGENT: ROOT}

    asyncio.run(scenario())


def test_rule_reader_cancellation_drains_before_return(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    browser = ui.SessionApp(tmp_path, None, Path("/helper"), tmp_path / "receipts", rule_path)
    monkeypatch.setattr(browser, "query_one", lambda *_args, **_kwargs: SimpleNamespace(value=""))
    monkeypatch.setattr(browser, "_notice", lambda _message: None)

    async def exercise() -> None:
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def observe(*_args: object, **_kwargs: object) -> object:
            loop.call_soon_threadsafe(started.set)
            release.wait(30)
            return object()

        monkeypatch.setattr(ui, "observe_policy", observe)
        task = asyncio.create_task(browser._run_rule(fresh=True))
        await started.wait()
        try:
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert browser.rule_reader is not None
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert browser.rule_reader is None
        assert browser.selected == {}

    asyncio.run(asyncio.wait_for(exercise(), 30))


def test_rule_console_observes_twice_and_plans_only_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text(json.dumps({"version": 1, "before": CUTOFF.timestamp.isoformat()}))
    browser = app(tmp_path, monkeypatch)
    browser.rule_path = rule_path
    monkeypatch.setattr(policy_preview, "read_session_catalogue", lambda _home: catalogue())
    monkeypatch.setattr(
        policy_preview,
        "preview_selection",
        lambda *_args, **_kwargs: pytest.fail("observation must not plan"),
    )
    calls: list[Intent] = []
    finished: list[bool] = []
    full_updates: list[bool] = []
    original_update = Static.update

    def update(widget: Static, *args: object, **kwargs: object) -> None:
        if widget.id == "review-text":
            full_updates.append(bool(finished))
        original_update(widget, *args, **kwargs)

    monkeypatch.setattr(Static, "update", update)
    original_timing = ui.TimingObserver

    class Timing(original_timing):
        def finish(self, *, interrupted: bool = False) -> None:
            if not interrupted:
                assert browser.reviewed is not None
                assert browser.query_one("#confirm").display
                assert browser.query_one("#execute").display
                assert str(browser.query_one("#review-text", Static).render())
                finished.append(True)
            super().finish(interrupted=interrupted)

    monkeypatch.setattr(ui, "TimingObserver", Timing)

    async def preview(intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
        assert mode is PreviewMode.CONFIRM
        calls.append(intent)
        return report(intent)

    monkeypatch.setattr(ui, "async_preview", preview)

    async def scenario() -> None:
        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            assert browser.selected
            assert calls == []
            await browser.action_reevaluate_rule()
            assert browser.rule_task is not None
            await browser.rule_task
            assert calls == []
            selected = dict(browser.selected)
            browser._start_preview()
            browser._start_preview()
            assert browser.preview_task is not None
            await browser.preview_task
            assert len(calls) == 1
            assert finished == [True]
            assert full_updates == [False]
            assert set(calls[0].selected) == set(selected)
            assert set(calls[0].roots) == set(selected.values())
            assert browser.reviewed is not None
            assert browser.query_one("#confirm").display
            assert browser.query_one("#execute").display
            assert "timings:" in str(browser.query_one("#review-timing", Static).render())
            await pilot.pause()

    asyncio.run(scenario())


def test_rule_reader_discards_result_when_selection_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    browser = ui.SessionApp(tmp_path, None, Path("/helper"), tmp_path / "receipts", rule_path)
    browser.selected = {ROOT: ROOT}
    notices: list[str] = []
    monkeypatch.setattr(browser, "query_one", lambda *_args, **_kwargs: SimpleNamespace(value=""))
    monkeypatch.setattr(browser, "_notice", notices.append)

    async def exercise() -> None:
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def observe(*_args: object, **_kwargs: object) -> object:
            loop.call_soon_threadsafe(started.set)
            release.wait(30)
            return SimpleNamespace(report={})

        monkeypatch.setattr(ui, "observe_policy", observe)
        task = asyncio.create_task(browser._run_rule(fresh=False))
        try:
            await started.wait()
            browser.selected = {AGENT: ROOT}
        finally:
            release.set()
        assert await task is None
        assert browser.selected == {AGENT: ROOT}
        assert any("stale" in notice for notice in notices)

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.parametrize("stale", [False, True])
def test_rule_review_distinguishes_empty_from_catalogue_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, stale: bool
) -> None:
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    browser = app(tmp_path, monkeypatch)
    browser.rule_path = rule_path
    current = [catalogue()]
    monkeypatch.setattr(policy_preview, "read_session_catalogue", lambda _home: current[0])

    async def preview(*_args: object, **_kwargs: object) -> dict[str, Any]:
        pytest.fail("empty or invalid observation must not plan")

    monkeypatch.setattr(ui, "async_preview", preview)

    async def scenario() -> None:
        async with browser.run_test(size=(150, 45)):
            assert browser.load_task is not None
            await browser.load_task
            selected = dict(browser.selected)
            assert selected
            current[0] = SessionCatalogue((), (), source_changed=stale)
            browser._start_preview()
            assert browser.preview_task is not None
            await browser.preview_task
            notice = str(browser.query_one("#notice", Static).render())
            assert browser.reviewed is None
            assert not browser.query_one("#confirm").display
            assert not browser.query_one("#execute").display
            if stale:
                assert browser.selected == selected
                assert "unavailable or stale" in notice
            else:
                assert browser.selected == {}
                assert "no reviewable matches" in notice

    asyncio.run(scenario())


def test_rule_review_cancel_drains_worker_and_preserves_narrowing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    browser = app(tmp_path, monkeypatch)
    browser.rule_path = rule_path
    current = [catalogue()]
    monkeypatch.setattr(policy_preview, "read_session_catalogue", lambda _home: current[0])

    async def scenario() -> None:
        started, cancelling, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def preview(_intent: Intent, *, mode: PreviewMode) -> dict[str, Any]:
            assert mode is PreviewMode.CONFIRM
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelling.set()
                await release.wait()
                raise

        monkeypatch.setattr(ui, "async_preview", preview)
        async with browser.run_test(size=(150, 45)):
            assert browser.load_task is not None
            await browser.load_task
            current[0] = replace(catalogue(), entries=(catalogue().entries[0],))
            browser._start_preview()
            await started.wait()
            narrowed = dict(browser.selected)
            assert set(narrowed) == {ROOT}
            cancel = asyncio.create_task(browser.action_cancel_preview())
            await cancelling.wait()
            assert not cancel.done()
            release.set()
            await cancel
            assert browser.selected == narrowed
            assert browser.reviewed is None
            assert not browser.query_one("#confirm").display
            assert not browser.query_one("#execute").display

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_rule_console_cancel_waits_for_reader_before_returning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    browser = app(tmp_path, monkeypatch)
    browser.rule_path = rule_path
    monkeypatch.setattr(policy_preview, "read_session_catalogue", lambda _home: catalogue())
    release = threading.Event()

    async def scenario() -> None:
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def observe(*_args: object, **_kwargs: object) -> object:
            loop.call_soon_threadsafe(started.set)
            release.wait(30)
            return object()

        async with browser.run_test(size=(150, 45)):
            assert browser.load_task is not None
            await browser.load_task
            selected = dict(browser.selected)
            monkeypatch.setattr(ui, "observe_policy", observe)
            browser._start_preview()
            try:
                await started.wait()
                cancel = asyncio.create_task(browser.action_cancel_preview())
                await asyncio.sleep(0)
                assert not cancel.done()
                assert browser.rule_reader is not None
            finally:
                release.set()
            await cancel
            assert browser.selected == selected
            assert browser.rule_reader is None
            assert browser.reviewed is None
            assert not browser.query_one("#confirm").display
            assert not browser.query_one("#execute").display

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize("key", ["escape", "q"])
def test_rule_key_keeps_event_pump_responsive_and_escape_drains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, key: str
) -> None:
    rule_path = tmp_path.parent / f"{tmp_path.name}-rule.json"
    rule_path.write_text('{"version":1,"history_kind":"all"}')
    browser = app(tmp_path, monkeypatch)
    browser.rule_path = rule_path
    monkeypatch.setattr(policy_preview, "read_session_catalogue", lambda _home: catalogue())
    release = threading.Event()

    async def scenario() -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()
        loop = asyncio.get_running_loop()
        original = browser.action_cancel_preview

        def observe(*_args: object, **_kwargs: object) -> object:
            loop.call_soon_threadsafe(started.set)
            release.wait(30)
            return object()

        async def cancel_preview() -> None:
            cancelled.set()
            await original()

        async with browser.run_test(size=(150, 45)) as pilot:
            assert browser.load_task is not None
            await browser.load_task
            selected = dict(browser.selected)
            monkeypatch.setattr(ui, "observe_policy", observe)
            monkeypatch.setattr(browser, "action_cancel_preview", cancel_preview)
            await pilot.press("r")
            await started.wait()
            search = browser.query_one("#search", Input)
            search.focus()
            await pilot.press("x")
            assert search.value == "x"
            browser.query_one("#sessions", DataTable).focus()
            cancel = asyncio.create_task(pilot.press(key))
            await cancelled.wait()
            assert browser.rule_task is not None
            assert not browser.rule_task.done()
            release.set()
            await cancel
            assert browser.selected == selected
            assert browser.reviewed is None
            assert browser.rule_reader is None
            if key == "escape":
                assert not browser.query_one("#execute").display

    try:
        asyncio.run(asyncio.wait_for(scenario(), 30))
    finally:
        release.set()

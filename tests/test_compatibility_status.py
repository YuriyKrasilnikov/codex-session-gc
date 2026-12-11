# Copyright (c) 2026

"""Status keeps independently scoped observations and owns native reads."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Button, Input, Select, Static

from codex_session_gc import diagnostics
from codex_session_gc.cli.compatibility_screen import CompatibilityScreen
from codex_session_gc.cli.mcp_server import CatalogueService
from codex_session_gc.compatibility import intake, store
from codex_session_gc.compatibility.catalog import LookupState
from codex_session_gc.compatibility.observation import (
    BundledSupport,
    ImportedSupport,
    observe_bundled_support,
)
from codex_session_gc.installation.discovery import DiscoveryError
from codex_session_gc.installation.model import InstallLayout

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


def _require(condition: object, detail: str) -> None:
    if not condition:
        pytest.fail(detail)


@dataclass(frozen=True)
class _TestChannel:
    status: str = "channel_not_observed"


@dataclass(frozen=True)
class _TestPublication:
    run_id: int = 1
    run_attempt: int = 1
    job_id: int = 1


@dataclass(frozen=True)
class _TestDecision:
    record_sha256: str = "a" * 64


def _catalog_check(record: object, selection: object) -> SimpleNamespace:
    catalog = SimpleNamespace(sha256="c" * 64, revision=3)
    verified = SimpleNamespace(catalog=catalog, publication=_TestPublication())
    decision = _TestDecision()
    assessment = SimpleNamespace(
        manifest_sha256="b" * 64, verified_catalog=verified, decision=decision, record=record
    )
    return SimpleNamespace(
        verified=verified,
        assessment=assessment,
        lookup=SimpleNamespace(state=LookupState.SUPPORTED),
        selection=selection,
        outcome="supported",
    )


def test_runtime_observes_selected_executable_without_claiming_live_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    codex = tmp_path / "codex"
    codex.write_text("#!/bin/sh\nprintf 'codex-cli 0.92.0\\n'\n")
    codex.chmod(493)
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(tmp_path, None, BundledSupport(), codex=codex),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    _require(
        result.runtime["producer"]["version"].value["parsed"] == "0.92.0",
        "Status observation did not match the expected result.",
    )
    _require(
        result.runtime["producer"]["executable"].value["path"] == str(codex),
        "Status observation did not match the expected result.",
    )
    _require(
        result.runtime["mcp_response"].state == "not_observed",
        "Status observation did not match the expected result.",
    )
    _require(result.exit_code == 0, "Status observation did not match the expected result.")
    _require(
        any(action.kind == "check_support" for action in result.actions),
        "Status observation did not match the expected result.",
    )


def test_missing_native_executable_does_not_erase_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    observation = diagnostics.Observation("helper", None, diagnostics.Status.MISMATCH, "different")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(
                tmp_path, None, BundledSupport(), codex=Path("/no/such/codex")
            ),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    _require(
        result.runtime["producer"]["executable"].state == "unknown",
        "Status observation did not match the expected result.",
    )
    _require(result.exit_code == 1, "Status observation did not match the expected result.")


def test_native_configuration_projection_drops_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    codex = tmp_path / "codex"
    payload = json.dumps(
        {
            "name": "gc",
            "transport": {
                "type": "stdio",
                "command": "/bin/codex-session-gc",
                "args": ["mcp", "--home", "/home/example"],
                "env": {"TOKEN": "secret"},
                "env_vars": ["secret"],
            },
        }
    )
    codex.write_text(
        "#!/bin/sh\nif [ \"$1\" = --version ]; then echo 'codex-cli 0.92.0'; else printf '%s' '"
        + payload
        + "'; fi\n"
    )
    codex.chmod(493)
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)
    monkeypatch.setattr(
        diagnostics, "inspect_selected_compatibility", lambda *_args, **_kwargs: report
    )
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(tmp_path, None, BundledSupport(), codex=codex, mcp_name="gc"),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    projected = result.runtime["mcp_configuration"]
    _require(projected.state == "observed", "Status observation did not match the expected result.")
    _require(
        projected.value
        == {
            "recognized": True,
            "command": "codex-session-gc",
            "arguments": ["mcp", "--home", "/home/example"],
        },
        "Status observation did not match the expected result.",
    )
    _require(
        "secret" not in str(projected.value),
        "Status observation did not match the expected result.",
    )


def test_status_screen_refresh_and_back_join_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)

    class Demo(App):
        def compose(self) -> ComposeResult:
            yield Static("Catalogue")

        def on_mount(self) -> None:
            self.push_screen(
                CompatibilityScreen(diagnostics.StatusRequest(tmp_path, None, BundledSupport()))
            )

    async def exercise() -> None:
        app = Demo()
        async with app.run_test(size=(180, 40)) as pilot:
            await pilot.pause()
            await asyncio.wait_for(started.wait(), 5)
            await pilot.click("#compatibility-back")
            _require(stopped.is_set(), "Status observation did not match the expected result.")
            _require(
                not isinstance(app.screen, CompatibilityScreen),
                "Status observation did not match the expected result.",
            )

    asyncio.run(exercise())


def test_screen_target_change_cancels_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    async def discover(*_args: object) -> object:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)
    monkeypatch.setattr(diagnostics, "terminal", lambda _report: "Local status")
    monkeypatch.setattr(intake, "check_catalog", discover, raising=False)
    monkeypatch.setattr(
        "codex_session_gc.cli.compatibility_screen._tool", lambda *_args: tmp_path / "gh"
    )

    class Demo(App):
        def compose(self) -> ComposeResult:
            yield Static("Catalogue")

        def on_mount(self) -> None:
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(
                        tmp_path, None, BundledSupport(), support_context=object()
                    )
                )
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(180, 40)) as pilot:
            await pilot.pause()
            target = pilot.app.screen.query_one("#support-target", Input)
            target.value = "0.92.0"
            await pilot.click("#support-check")
            await asyncio.wait_for(started.wait(), 5)
            target.value = "0.93.0"
            await pilot.pause()
            _require(stopped.is_set(), "Status observation did not match the expected result.")
            await pilot.click("#compatibility-back")

    asyncio.run(exercise())


def test_explicit_bundled_does_not_hide_unavailable_saved_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    source = observe_bundled_support(profile_raw=None, helper_sha256=None, producer=None)
    report = diagnostics.DoctorReport(observation, observation, (), source, None)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)

    def resolve(_context: object, override: object, _budget: object) -> object:
        return (
            SimpleNamespace(status="unavailable", selection=None)
            if override is None
            else SimpleNamespace(status="override", selection=override)
        )

    monkeypatch.setattr(store, "resolve_support_selection", resolve)
    monkeypatch.setattr(store, "resolve_channel_disposition", lambda *_args: _TestChannel())
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(
                tmp_path,
                None,
                BundledSupport(),
                codex=Path("/no/such/codex"),
                support_context=SimpleNamespace(
                    consumer_version="0.8.0",
                    installation_id="id",
                    layout=InstallLayout(tmp_path),
                    binding=diagnostics.DiagnosticOptions(),
                ),
                selection_source="explicit_bundled",
            ),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    selection = result.runtime["support_selection"]
    _require(selection.state == "unknown", "Status observation did not match the expected result.")
    _require(
        selection.value == {"configured_source": "unavailable", "effective_source": "bundled"},
        "Status observation did not match the expected result.",
    )
    _require(
        result.source_support.record == source.record,
        "Status observation did not match the expected result.",
    )


def test_failed_configuration_keeps_successful_native_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    codex = tmp_path / "codex"
    codex.write_text(
        "#!/bin/sh\nif [ \"$1\" = --version ]; then echo 'codex-cli 0.92.0'; else exit 1; fi\n"
    )
    codex.chmod(493)
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(tmp_path, None, BundledSupport(), codex=codex, mcp_name="gc"),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    _require(
        result.runtime["producer"]["version"].value["parsed"] == "0.92.0",
        "Status observation did not match the expected result.",
    )
    _require(
        result.runtime["mcp_configuration"].state == "unknown",
        "Status observation did not match the expected result.",
    )


def test_screen_check_review_and_use_frozen_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""

    @dataclass
    class Claim:
        status: str = "supported"

    token = object()
    selected = []
    selection = SimpleNamespace(
        status="bundled", selection=BundledSupport(), token=token, detail=""
    )
    check = _catalog_check(Claim(), selection)

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    async def discover(*_args: object) -> object:
        return check

    async def update(_context: object, frozen: object, *_args: object, **_kwargs: object) -> object:
        selected.append(frozen)
        return "selected"

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)
    monkeypatch.setattr(diagnostics, "terminal", lambda _report: "Local status")
    monkeypatch.setattr(intake, "check_catalog", discover, raising=False)
    monkeypatch.setattr(
        CompatibilityScreen, "_selection_origin", lambda *_args: {"kind": "bundled"}
    )
    monkeypatch.setattr(store, "read_selection", lambda _context: SimpleNamespace(token=token))
    monkeypatch.setattr(CompatibilityScreen, "_installed_agreement", lambda *_args: "match")
    monkeypatch.setattr(CompatibilityScreen, "_helper_agreement", lambda *_args: "match")
    monkeypatch.setattr(intake, "update_catalog", update, raising=False)
    monkeypatch.setattr(
        "codex_session_gc.cli.compatibility_screen._tool",
        lambda path, _name: path or tmp_path / "gh",
    )
    context = SimpleNamespace(
        consumer_version="0.9.0", layout=InstallLayout(tmp_path), installation_id=uuid4()
    )

    class Demo(App):
        def compose(self) -> ComposeResult:
            yield Static("Catalogue")

        def on_mount(self) -> None:
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(tmp_path, None, None, support_context=context)
                )
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            screen = pilot.app.screen
            screen.query_one("#support-target", Input).value = "0.92.0"
            screen.query_one("#support-gh", Input).value = str(tmp_path / "gh")
            await pilot.click("#support-check")
            await pilot.pause()
            screen.query_one("#support-candidate", Select).value = 0
            await pilot.click("#support-review")
            await pilot.pause()
            await pilot.click("#support-use")
            await pilot.pause()
            _require(
                selected == [check],
                "Status observation did not match the expected result.",
            )
            await pilot.click("#compatibility-back")

    asyncio.run(exercise())


def test_mcp_receipt_guidance_uses_only_startup_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise a scoped status observation or action."""
    context = SimpleNamespace(layout=InstallLayout(tmp_path), installation_id=uuid4())
    monkeypatch.setattr(
        "codex_session_gc.cli.mcp_server.resolve_support_context",
        lambda *_args: SimpleNamespace(context=context),
    )
    service = CatalogueService(tmp_path)
    captured = []

    def status(_operation_id: object, *, original_installation: object) -> object:
        captured.append(original_installation)
        return {"original_consumer": "verified", "original_consumer_launcher": "/verified/gc"}

    monkeypatch.setattr(service.operations, "status", status)
    result = asyncio.run(service.cleanup_status("id"))
    _require(
        captured[0][:2] == (context.layout, context.installation_id),
        "Status observation did not match the expected result.",
    )
    _require(
        result["actions"][0]["kind"] == "inspect_original_consumer",
        "Status observation did not match the expected result.",
    )
    _require(
        result["actions"][0]["argv"] == ("/verified/gc",),
        "Status observation did not match the expected result.",
    )


@pytest.mark.parametrize("outcome", ["cancelled", "bundled", "unknown", "failure"])
def test_screen_back_cancels_and_joins_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    """Back signals a pending reset and observes the actual selection before dismissal."""
    started = threading.Event()
    canceled = threading.Event()
    reads: list[object] = []
    notices: list[str | None] = []
    context = SimpleNamespace()
    token = object()

    def read_selection(selected: object) -> object:
        reads.append(selected)
        return SimpleNamespace(token=token)

    def reset_selection(_context: object, _token: object, cancellation: threading.Event) -> str:
        started.set()
        if cancellation.wait(5):
            canceled.set()
            if outcome == "failure":
                message = "Synthetic failure after cancellation."
                raise store.SupportStoreError(message)
            return outcome
        return "unknown"

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)
    monkeypatch.setattr(diagnostics, "terminal", lambda _report: "Local status")
    monkeypatch.setattr(store, "read_selection", read_selection)
    monkeypatch.setattr(store, "reset_selection", reset_selection)

    class Demo(App):
        def compose(self) -> ComposeResult:
            """Show the unchanged parent view."""
            yield Static("Catalogue")

        def on_mount(self) -> None:
            """Open the status view."""
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(tmp_path, None, None, support_context=context)
                ),
                notices.append,
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            await pilot.click("#support-reset")
            _require(await asyncio.to_thread(started.wait, 5), "Reset did not start.")
            await pilot.click("#compatibility-back")
            _require(canceled.is_set(), "Reset did not receive cancellation.")
            _require(
                reads == [context, context], "The selection was not reread after cancellation."
            )
            expected = (
                "Bundled default outcome unknown; inspect the selection."
                if outcome == "failure"
                else f"Bundled default: {outcome}."
            )
            _require(notices == [expected], "The reset outcome was lost.")

    asyncio.run(exercise())


def test_screen_discards_result_when_home_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A result for a replaced home cannot be displayed as the current scope."""
    home = tmp_path / "home"
    home.mkdir()
    metadata = home.stat()
    started, finish = asyncio.Event(), asyncio.Event()

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        started.set()
        await finish.wait()
        return object()

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)
    monkeypatch.setattr(diagnostics, "terminal", lambda _report: "Unexpected stale result")

    class Demo(App):
        def compose(self) -> ComposeResult:
            """Show the unchanged parent view."""
            yield Static("Catalogue")

        def on_mount(self) -> None:
            """Open status with the application's startup home identity."""
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(home, None, BundledSupport()),
                    (metadata.st_dev, metadata.st_ino),
                    enforce_home=True,
                )
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            await asyncio.wait_for(started.wait(), 5)
            home.rename(tmp_path / "old-home")
            home.mkdir()
            finish.set()
            await pilot.pause()
            report = pilot.app.screen.query_one("#compatibility-report", Static)
            _require("Home identity changed" in str(report.render()), "The stale result was shown.")
            await pilot.click("#compatibility-back")

    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["selected", "unknown"])
def test_screen_back_preserves_completed_update_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    """Back must retain a save outcome that became known while cancellation was joined."""
    started = asyncio.Event()
    notices: list[str | None] = []
    token = object()

    @dataclass
    class Claim:
        status: str = "supported"

    selection = SimpleNamespace(
        status="bundled", selection=BundledSupport(), token=token, detail=""
    )
    check = _catalog_check(Claim(), selection)
    context = SimpleNamespace(
        consumer_version="0.9.0", layout=InstallLayout(tmp_path), installation_id=uuid4()
    )

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    async def discover(*_args: object) -> object:
        return check

    async def update(*_args: object, **_kwargs: object) -> str:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return outcome
        return "unknown"

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)
    monkeypatch.setattr(diagnostics, "terminal", lambda _report: "Local status")
    monkeypatch.setattr(intake, "check_catalog", discover, raising=False)
    monkeypatch.setattr(
        CompatibilityScreen, "_selection_origin", lambda *_args: {"kind": "bundled"}
    )
    monkeypatch.setattr(store, "read_selection", lambda _context: SimpleNamespace(token=token))
    monkeypatch.setattr(CompatibilityScreen, "_installed_agreement", lambda *_args: "match")
    monkeypatch.setattr(CompatibilityScreen, "_helper_agreement", lambda *_args: "match")
    monkeypatch.setattr(intake, "update_catalog", update, raising=False)
    monkeypatch.setattr(
        "codex_session_gc.cli.compatibility_screen._tool",
        lambda _path, _name: tmp_path / "gh",
    )

    class Demo(App):
        def compose(self) -> ComposeResult:
            """Show the unchanged parent view."""
            yield Static("Catalogue")

        def on_mount(self) -> None:
            """Open status and retain its terminal outcome."""
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(tmp_path, None, None, support_context=context)
                ),
                notices.append,
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            screen = pilot.app.screen
            screen.query_one("#support-target", Input).value = "0.92.0"
            await pilot.click("#support-check")
            await pilot.pause()
            screen.query_one("#support-candidate", Select).value = 0
            await pilot.click("#support-review")
            await pilot.pause()
            await pilot.click("#support-use")
            await asyncio.wait_for(started.wait(), 5)
            await pilot.click("#compatibility-back")
            _require(notices == [f"Support selection: {outcome}."], "The save outcome was lost.")

    asyncio.run(exercise())


def _retry_discovery(
    retry: str, calls: list[str], started: asyncio.Event, stopped: asyncio.Event, check: object
) -> Callable[..., Awaitable[object]]:
    async def discover(*_args: object) -> object:
        calls.append("check")
        if len(calls) == 1:
            return check
        if retry == "failure":
            message = "Synthetic discovery failure."
            raise DiscoveryError(message)
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()
        return object()

    return discover


@pytest.mark.parametrize("retry", ["failure", "cancel"])
def test_new_generation_revokes_candidate_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry: str
) -> None:
    """A failed or canceled check cannot reuse an earlier reviewed candidate or pin."""
    started = asyncio.Event()
    stopped = asyncio.Event()
    calls: list[str] = []
    saves: list[object] = []
    token = object()
    selected = ImportedSupport(InstallLayout(tmp_path), uuid4(), "a" * 64, "b" * 64)
    origin = {
        "kind": "imported",
        "recorded_verification": {"origin": "fixture", "context_sha256": "b" * 64},
    }

    @dataclass
    class Claim:
        status: str = "supported"

    selection = SimpleNamespace(status="configured", selection=selected, token=token, detail="")
    check = _catalog_check(Claim(), selection)
    context = SimpleNamespace(
        consumer_version="0.9.0", layout=InstallLayout(tmp_path), installation_id=uuid4()
    )

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    discover = _retry_discovery(retry, calls, started, stopped, check)

    async def update(*_args: object) -> str:
        saves.append(check)
        return "selected"

    patches = (
        (diagnostics, "observe_runtime_status", observe),
        (diagnostics, "terminal", lambda _report: "Local status"),
        (intake, "check_catalog", discover),
        (
            store,
            "read_selection",
            lambda *_args: SimpleNamespace(
                status="configured", selection=selected, token=token, detail=""
            ),
        ),
        (store, "read_selected_support", lambda *_args: SimpleNamespace(receipt=object())),
        (store, "recorded_origin", lambda _receipt: origin["recorded_verification"]),
        (CompatibilityScreen, "_helper_agreement", lambda *_args: "match"),
        (CompatibilityScreen, "_installed_agreement", lambda *_args: "match"),
        (intake, "update_catalog", update),
    )
    for owner, name, value in patches:
        monkeypatch.setattr(owner, name, value, raising=False)
    monkeypatch.setattr(
        "codex_session_gc.cli.compatibility_screen._tool", lambda *_args: tmp_path / "gh"
    )

    class Demo(App):
        def compose(self) -> ComposeResult:
            """Show the parent view."""
            yield Static("Catalogue")

        def on_mount(self) -> None:
            """Open the scoped compatibility view."""
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(tmp_path, None, None, support_context=context)
                )
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            screen = pilot.app.screen
            screen.query_one("#support-target", Input).value = "0.177.0"
            await pilot.click("#support-check")
            await pilot.pause()
            screen.query_one("#support-candidate", Select).value = 0
            await pilot.click("#support-review")
            await pilot.pause()
            details = json.loads(str(screen.query_one("#support-details", Static).render()))
            _require(details["catalog_sha256"] == "c" * 64, "Catalog identity was not shown.")
            _require(
                details["consumer_manifest_sha256"] == "b" * 64, "Consumer identity was not shown."
            )
            _require(details["proposed_choice"] == "a" * 64, "Record identity was not shown.")
            _require(details["requested_target"] == "0.177.0", "Requested target was not shown.")
            _require(details["selection_origin_at_check"] == origin, "Saved origin was not shown.")
            _require(
                not screen.query_one("#support-use", Button).disabled,
                "Review did not authorize use.",
            )
            await pilot.click("#support-check")
            if retry == "cancel":
                await asyncio.wait_for(started.wait(), 5)
                await pilot.click("#compatibility-refresh")
                _require(stopped.is_set(), "Canceled discovery was not joined.")
            else:
                await pilot.pause()
            _require(
                screen.query_one("#support-use", Button).disabled,
                "Stale approval remained enabled.",
            )
            await pilot.click("#support-use")
            _require(not saves, "A stale candidate was saved.")
            await pilot.click("#compatibility-back")

    asyncio.run(exercise())


@pytest.mark.parametrize("pin_state", ["bundled", "unavailable"])
def test_candidate_review_shows_saved_origin_or_unavailability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pin_state: str
) -> None:
    """The confirmation uses the saved selection observation, including unavailable state."""

    @dataclass
    class Claim:
        status: str = "supported"

    token = object()
    context = SimpleNamespace(
        consumer_version="0.9.0", layout=InstallLayout(tmp_path), installation_id=uuid4()
    )

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    selection = SimpleNamespace(
        status=pin_state,
        selection=BundledSupport() if pin_state == "bundled" else None,
        token=token,
        detail="Pin could not be read.",
    )
    check = _catalog_check(Claim(), selection)

    async def discover(*_args: object) -> object:
        return check

    patches = (
        (diagnostics, "observe_runtime_status", observe),
        (diagnostics, "terminal", lambda _report: "Local status"),
        (intake, "check_catalog", discover),
        (store, "read_selection", lambda *_args: selection),
        (CompatibilityScreen, "_installed_agreement", lambda *_args: "match"),
        (CompatibilityScreen, "_helper_agreement", lambda *_args: "match"),
    )
    for owner, name, value in patches:
        monkeypatch.setattr(owner, name, value, raising=False)
    monkeypatch.setattr(
        "codex_session_gc.cli.compatibility_screen._tool", lambda *_args: tmp_path / "gh"
    )

    class Demo(App):
        def compose(self) -> ComposeResult:
            """Show the parent view."""
            yield Static("Catalogue")

        def on_mount(self) -> None:
            """Open the scoped compatibility view."""
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(tmp_path, None, None, support_context=context)
                )
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            screen = pilot.app.screen
            screen.query_one("#support-target", Input).value = "0.177.0"
            await pilot.click("#support-check")
            await pilot.pause()
            screen.query_one("#support-candidate", Select).value = 0
            await pilot.click("#support-review")
            await pilot.pause()
            details = json.loads(str(screen.query_one("#support-details", Static).render()))
            expected = (
                {"kind": "bundled"}
                if pin_state == "bundled"
                else {"kind": "unavailable", "detail": "Pin could not be read."}
            )
            _require(
                details["selection_origin_at_check"] == expected, "Saved origin was not shown."
            )
            _require(
                screen.query_one("#support-use", Button).disabled == (pin_state == "unavailable"),
                "The saved selection availability did not control approval.",
            )
            await pilot.click("#compatibility-back")

    asyncio.run(exercise())


@pytest.mark.parametrize("outcome", ["observed", "unknown"])
def test_screen_back_preserves_completed_catalog_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    """A canceled check reports a head write that completed while its worker was joined."""
    started = asyncio.Event()
    notices: list[str | None] = []
    selection = SimpleNamespace(
        status="bundled", selection=BundledSupport(), token=object(), detail=""
    )
    check = _catalog_check(object(), selection)
    check.outcome = outcome
    check.assessment = None
    context = SimpleNamespace(consumer_version="0.9.0")

    async def observe(_request: object, _runtime: object, _cancelled: object) -> object:
        return object()

    async def check_catalog(*_args: object) -> object:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return check
        return check

    monkeypatch.setattr(diagnostics, "observe_runtime_status", observe)
    monkeypatch.setattr(diagnostics, "terminal", lambda _report: "Local status")
    monkeypatch.setattr(intake, "check_catalog", check_catalog)
    monkeypatch.setattr(
        CompatibilityScreen, "_selection_origin", lambda *_args: {"kind": "bundled"}
    )
    monkeypatch.setattr(
        "codex_session_gc.cli.compatibility_screen._tool", lambda *_args: tmp_path / "gh"
    )

    class Demo(App):
        def compose(self) -> ComposeResult:
            """Show the parent view."""
            yield Static("Catalogue")

        def on_mount(self) -> None:
            """Open status and capture its terminal notice."""
            self.push_screen(
                CompatibilityScreen(
                    diagnostics.StatusRequest(tmp_path, None, None, support_context=context)
                ),
                notices.append,
            )

    async def exercise() -> None:
        async with Demo().run_test(size=(200, 40)) as pilot:
            await pilot.pause()
            pilot.app.screen.query_one("#support-target", Input).value = "0.177.1"
            await pilot.click("#support-check")
            await asyncio.wait_for(started.wait(), 5)
            await pilot.click("#compatibility-back")
            expected = (
                "Catalog observation outcome unknown; inspect local status."
                if outcome == "unknown"
                else "Catalog observation stored; the selected record was not changed."
            )
            _require(notices == [expected], "The catalog observation outcome was lost.")

    asyncio.run(exercise())

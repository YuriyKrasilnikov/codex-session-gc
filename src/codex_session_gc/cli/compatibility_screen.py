# Copyright (c) 2026
"""A compatibility view that owns observation and explicit support tasks."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import zipfile
from contextlib import suppress
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, ParamSpec, TypeVar

from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Input, Select, Static

from codex_session_gc import diagnostics
from codex_session_gc import sqlite_engine as sqlite3
from codex_session_gc._version import __version__
from codex_session_gc.cli.help_screen import HELP_BINDING, HelpScreen, help_hint
from codex_session_gc.compatibility import discovery, intake, store
from codex_session_gc.compatibility.catalog import LookupState
from codex_session_gc.compatibility.installed_record import read_installed_support_resources
from codex_session_gc.compatibility.observation import BundledSupport, ImportedSupport
from codex_session_gc.guidance.compatibility import doctor_topics, support_topic
from codex_session_gc.installation import download
from codex_session_gc.installation.__main__ import InstallerError, _tool
from codex_session_gc.installation.activation import ActivationError
from codex_session_gc.installation.discovery import DiscoveryError
from codex_session_gc.installation.helper_observation import observe_helper
from codex_session_gc.installation.process import OwnedProcessError
from codex_session_gc.installation.provenance import ProvenanceRefusalError, VerifierPreflightError
from codex_session_gc.installation.read_budget import ReadBudget
from codex_session_gc.installation.transaction import InstallationBusyError, InstallationError
from codex_session_gc.sqlite_read import DirectReadError

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual.app import ComposeResult

    from codex_session_gc.compatibility.discovery import CatalogAssessment
    from codex_session_gc.compatibility.intake import CatalogCheck
    from codex_session_gc.compatibility.store import SelectionObservation, SelectionToken
    from codex_session_gc.installation.activation import SupportContext

P = ParamSpec("P")
R = TypeVar("R")


_STATUS_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    TimeoutError,
    zipfile.BadZipFile,
    sqlite3.Error,
    DirectReadError,
    InstallerError,
    ActivationError,
    InstallationError,
    OwnedProcessError,
    ProvenanceRefusalError,
    VerifierPreflightError,
    store.SupportStoreError,
    DiscoveryError,
    discovery.PublicationUnavailableError,
    download.DownloadError,
)


class CompatibilityScreen(Screen[str | None]):
    """Present local status and explicitly requested support operations."""

    BINDINGS: ClassVar = [HELP_BINDING, Binding("escape", "back", "Back", priority=True)]
    CSS = """
    CompatibilityScreen { layout: vertical; }
    #compatibility-body { height: 1fr; }
    #compatibility-report { height: auto; }
    #compatibility-controls { height: auto; }
    """

    def __init__(
        self,
        request: diagnostics.StatusRequest,
        home_identity: tuple[int, int] | None = None,
        *,
        enforce_home: bool = False,
    ) -> None:
        """Bind one frozen scope for this screen."""
        super().__init__()
        self.request = request
        self.home_identity, self.enforce_home = home_identity, enforce_home
        self._status_task: asyncio.Task[None] | None = None
        self.generation = 0
        self.stopping = False
        self.candidates: tuple[CatalogAssessment, ...] = ()
        self.chosen: CatalogAssessment | None = None
        self.token: SelectionToken | None = None
        self.catalog_check: CatalogCheck | None = None
        self.current_origin: dict[str, object] = {"kind": "unavailable"}
        self.checked_target: str | None = None
        self.view_bundled = False
        self.mutating = False
        self.checking = False
        self.terminal_result: str | None = None
        self._report: diagnostics.DoctorReport | None = None
        self._support_help: str | None = None

    def compose(self) -> ComposeResult:
        """Compose the status and explicit action controls."""
        with VerticalScroll(id="compatibility-body"):
            yield Static("Observing local compatibility…", id="compatibility-report", markup=False)
            yield Input(placeholder="Exact Codex version (for explicit check)", id="support-target")
            yield Input(placeholder="Trusted gh path (optional if on PATH)", id="support-gh")
            yield Select([], prompt="Select a support candidate", id="support-candidate")
            yield Static(
                "Checking authenticates and stores the latest catalog observation; "
                "it does not change the selected record."
            )
            yield Static("", id="support-details", markup=False)
        with Horizontal(id="compatibility-controls"):
            yield Button("Refresh", id="compatibility-refresh")
            yield Button("Check catalog", id="support-check")
            yield Button("Review candidate", id="support-review")
            yield Button("Back to candidates", id="support-review-back")
            yield Button("Verify and use", id="support-use", disabled=True)
            yield Button("View bundled once", id="support-bundled")
            yield Button("Use bundled by default", id="support-reset")
            yield Button("Back", id="compatibility-back")
        yield help_hint()

    def on_mount(self) -> None:
        """Start the first local observation."""
        self._status_task = asyncio.create_task(self._observe(self.generation))

    async def _home_is_current(self) -> bool:
        if not self.enforce_home:
            return True
        if self.home_identity is None:
            return False
        try:
            current = await self._joined(self.request.home.stat)
        except OSError:
            return False
        return (current.st_dev, current.st_ino) == self.home_identity

    async def _observe(self, generation: int) -> None:
        try:
            request = (
                replace(
                    self.request, selection=BundledSupport(), selection_source="explicit_bundled"
                )
                if self.view_bundled
                else self.request
            )
            report = await diagnostics.observe_runtime_status(
                request, diagnostics.RuntimeContext("textual"), lambda: self.stopping
            )
            if not await self._home_is_current():
                self._report = None
                self.query_one("#compatibility-report", Static).update(
                    "Home identity changed; reopen the application."
                )
                return
            if not self.stopping and generation == self.generation:
                self.query_one("#compatibility-report", Static).update(diagnostics.terminal(report))
                self._report = report
        except asyncio.CancelledError:
            raise
        except _STATUS_ERRORS as error:
            if not self.stopping and generation == self.generation:
                self._report = None
                self.query_one("#compatibility-report", Static).update(
                    f"Compatibility observation unavailable: {error}"
                )

    async def _joined(self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            while not worker.done():
                with suppress(asyncio.CancelledError):
                    await asyncio.shield(worker)
            if not worker.cancelled():
                worker.exception()
            raise

    @staticmethod
    def _selection_origin(selection: SelectionObservation, budget: ReadBudget) -> dict[str, object]:
        """Project the captured selection's recorded origin without changing it."""
        if selection.status == "unavailable":
            return {"kind": "unavailable", "detail": selection.detail}
        if isinstance(selection.selection, BundledSupport):
            return {"kind": "bundled"}
        if isinstance(selection.selection, ImportedSupport):
            try:
                stored = store.read_selected_support(selection.selection, budget, None)
                return {
                    "kind": "imported",
                    "recorded_verification": store.recorded_origin(stored.receipt),
                }
            except _STATUS_ERRORS as error:
                return {"kind": "unavailable", "detail": str(error)}
        return {"kind": "unavailable"}

    @staticmethod
    def _catalog_notice(outcome: str) -> str:
        if outcome == "unknown":
            return "Catalog observation outcome unknown; inspect local status."
        return "Catalog observation stored; the selected record was not changed."

    async def _check(self, generation: int, target: str) -> None:
        result: CatalogCheck | None = None
        try:
            context = self.request.support_context
            if context is None:
                self._support_help = "installation"
                self.query_one("#support-details", Static).update(
                    "A resolved managed installation is required for catalog checks."
                )
                return
            gh = self.query_one("#support-gh", Input).value
            gh_path = await self._joined(_tool, Path(gh) if gh else None, "gh")
            result = await intake.check_catalog(
                context,
                target,
                gh_path,
                download.HttpsTransport(purpose="compatibility"),
                discovery.CatalogLimits(asyncio.get_running_loop().time() + 120),
            )
            origin = await self._joined(
                self._selection_origin,
                result.selection,
                ReadBudget(
                    self.request.options.maximum_read_bytes,
                    time.monotonic() + self.request.options.timeout_seconds,
                ),
            )
            if self.stopping:
                self.terminal_result = self._catalog_notice(result.outcome)
                return
            if generation != self.generation or not await self._home_is_current():
                return
            self.catalog_check = result
            self._support_help = support_topic(result.outcome)
            self.token = result.selection.token if origin.get("kind") != "unavailable" else None
            self.current_origin = origin
            self.checked_target = target
            self.candidates = () if result.assessment is None else (result.assessment,)
            self.chosen = None
            self.query_one("#support-use", Button).disabled = True
            self.query_one("#support-candidate", Select).set_options(
                [(f"{target}: {result.outcome}", 0)] if self.candidates else []
            )
            self.query_one("#support-details", Static).update(
                f"Catalog decision: {result.outcome}. "
                + (
                    "The catalog observation outcome is unknown; "
                    "the selected record was not changed."
                    if result.outcome == "unknown"
                    else "The authenticated catalog observation was saved; "
                    "the selected record was not changed."
                )
            )
            await self._observe(generation)
        except asyncio.CancelledError:
            if self.stopping:
                self.terminal_result = (
                    "Catalog check canceled; inspect local status for any stored observation."
                    if result is None
                    else self._catalog_notice(result.outcome)
                )
            raise
        except discovery.PublicationUnavailableError as error:
            if not self.stopping and generation == self.generation:
                self._support_help = "channel_unavailable"
                self.query_one("#support-details", Static).update(
                    f"Catalog {error.reason}: {error}"
                )
                await self._observe(generation)
        except _STATUS_ERRORS as error:
            if not self.stopping and generation == self.generation:
                self._support_help = "support_unavailable"
                self.query_one("#support-details", Static).update(
                    f"Catalog check unavailable: {error}"
                )
                await self._observe(generation)
        finally:
            self.checking = False

    @staticmethod
    def _helper_agreement(
        path: Path | None, candidate: CatalogAssessment, budget: ReadBudget
    ) -> str:
        if path is None:
            return "unknown"
        try:
            with observe_helper(path, budget) as helper:
                return (
                    "match"
                    if helper.digest.hex() == candidate.record.execution.helper_sha256
                    else "mismatch"
                )
        except OSError, ValueError:
            return "unknown"

    @staticmethod
    def _installed_agreement(
        context: SupportContext, candidate: CatalogAssessment, budget: ReadBudget
    ) -> str:
        try:
            resources = read_installed_support_resources(context, budget)
            return store.compare_installed_execution(candidate.record, resources).value
        except _STATUS_ERRORS:
            return "unknown"

    async def _review(self, generation: int, candidate: CatalogAssessment) -> None:
        context = self.request.support_context
        self.query_one("#support-use", Button).disabled = True
        try:
            agreement = (
                None
                if context is None
                else await self._joined(
                    self._installed_agreement,
                    context,
                    candidate,
                    ReadBudget(
                        self.request.options.maximum_read_bytes,
                        time.monotonic() + self.request.options.timeout_seconds,
                    ),
                )
            )
            helper_agreement = await self._joined(
                self._helper_agreement,
                self.request.helper,
                candidate,
                ReadBudget(
                    self.request.options.maximum_read_bytes,
                    time.monotonic() + self.request.options.timeout_seconds,
                ),
            )
            if (
                self.stopping
                or generation != self.generation
                or candidate is not self.chosen
                or not await self._home_is_current()
            ):
                return
            check = self.catalog_check
            if check is None:
                return
            blockers = []
            if check.outcome != "supported" or check.lookup.state is not LookupState.SUPPORTED:
                blockers.append(f"Catalog outcome: {check.outcome}.")
            if agreement != "match":
                blockers.append(f"Installed execution: {agreement or 'unknown'}.")
            if helper_agreement != "match":
                blockers.append(f"Current helper: {helper_agreement}.")
            if self.token is None:
                blockers.append("The saved selection cannot be compared safely.")
            details = {
                "requested_target": self.checked_target,
                "catalog_outcome": check.outcome,
                "save_blockers": blockers,
                "selection_origin_at_check": self.current_origin,
                "consumer_manifest_sha256": candidate.manifest_sha256,
                "catalog_sha256": candidate.verified_catalog.catalog.sha256,
                "catalog_revision": candidate.verified_catalog.catalog.revision,
                "catalog_publication": asdict(candidate.verified_catalog.publication),
                "decision": asdict(candidate.decision),
                "claim": asdict(candidate.record),
                "running_consumer": __version__,
                "selected_installation_consumer": None
                if context is None
                else context.consumer_version,
                "execution": agreement,
                "current_helper_agreement": helper_agreement,
                "provenance": "catalog_authenticated_membership",
                "proposed_choice": candidate.decision.record_sha256,
            }
            self.query_one("#support-details", Static).update(
                json.dumps(details, indent=2, default=str)
            )
            self.query_one("#support-use", Button).disabled = bool(blockers)
        except asyncio.CancelledError:
            raise
        except _STATUS_ERRORS as error:
            if not self.stopping and generation == self.generation:
                self.query_one("#support-details", Static).update(
                    f"Candidate execution could not be observed: {error}"
                )

    async def _refresh_after_error(self) -> None:
        if not self.stopping:
            await self._observe(self.generation)

    async def _update(self) -> None:
        self.query_one("#support-candidate", Select).disabled = True
        for identifier in ("#support-target", "#support-gh"):
            self.query_one(identifier, Input).disabled = True
        context, candidate, token, check = (
            self.request.support_context,
            self.chosen,
            self.token,
            self.catalog_check,
        )
        try:
            if not await self._home_is_current():
                self.query_one("#support-details", Static).update(
                    "Home identity changed; reopen the application."
                )
                return
            if context is None or candidate is None or token is None or check is None:
                self.query_one("#support-details", Static).update(
                    "A resolved selection and reviewed candidate are required."
                )
                return
            outcome = await intake.update_catalog(
                context,
                check,
                download.HttpsTransport(purpose="compatibility"),
                discovery.CatalogLimits(asyncio.get_running_loop().time() + 120),
                helper=self.request.helper,
            )
            self.terminal_result = f"Support selection: {outcome}."
            self._support_help = support_topic(outcome)
            self.query_one("#support-details", Static).update(self.terminal_result)
            self.view_bundled = False
            await self._observe(self.generation)
        except asyncio.CancelledError:
            if context is not None:
                await self._joined(store.read_selection, context)
            if self.terminal_result is None:
                self.terminal_result = "Support update canceled before selection was saved."
            raise
        except (store.SupportConflictError, InstallationBusyError) as error:
            self._support_help = "support_unknown"
            self.terminal_result = f"Support update conflict: {error}"
            self.query_one("#support-details", Static).update(self.terminal_result)
            await self._refresh_after_error()
        except _STATUS_ERRORS as error:
            self._support_help = "support_unavailable"
            self.query_one("#support-details", Static).update(
                f"Support update unavailable: {error}"
            )
            await self._refresh_after_error()
        finally:
            self.mutating = False
            self.query_one("#support-candidate", Select).disabled = False
            for identifier in ("#support-target", "#support-gh"):
                self.query_one(identifier, Input).disabled = False
            self.query_one("#support-use", Button).disabled = True

    async def _reset(self) -> None:
        context = self.request.support_context
        save_started = False
        try:
            if not await self._home_is_current():
                self.query_one("#support-details", Static).update(
                    "Home identity changed; reopen the application."
                )
                return
            if context is None:
                self.query_one("#support-details", Static).update(
                    "A resolved installation is required."
                )
                return
            selection = await self._joined(store.read_selection, context)
            if selection.token is None:
                self.query_one("#support-details", Static).update(
                    "The current selection cannot be read safely."
                )
                return
            save_started = True
            result = await self._reset_selection(context, selection.token)
            self._support_help = support_topic(result)
            self.terminal_result = f"Bundled default: {result}."
            self.query_one("#support-details", Static).update(self.terminal_result)
            self.view_bundled = False
            await self._observe(self.generation)
        except asyncio.CancelledError:
            if save_started and context is not None:
                await self._joined(store.read_selection, context)
            raise
        except (store.SupportConflictError, InstallationBusyError) as error:
            self._support_help = "support_unknown"
            self.query_one("#support-details", Static).update(f"Reset conflict: {error}")
            if not self.stopping:
                await self._observe(self.generation)
        except _STATUS_ERRORS as error:
            self._support_help = "support_unavailable"
            self.query_one("#support-details", Static).update(f"Reset unavailable: {error}")
            if not self.stopping:
                await self._observe(self.generation)
        finally:
            self.mutating = False

    async def _reset_selection(self, context: SupportContext, token: SelectionToken) -> str:
        cancellation = threading.Event()
        worker = asyncio.create_task(
            asyncio.to_thread(store.reset_selection, context, token, cancellation)
        )
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancellation.set()
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    continue
                except _STATUS_ERRORS:
                    break
            if not worker.cancelled() and worker.exception() is None:
                outcome = worker.result()
                self.terminal_result = f"Bundled default: {outcome}."
            else:
                self.terminal_result = "Bundled default outcome unknown; inspect the selection."
            raise

    async def _drain(self) -> None:
        if self._status_task is not None:
            self._status_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._status_task
            self._status_task = None

    def action_context_help(self) -> None:
        """Explain existing support observations without starting a check."""
        topics = [self._support_help] if self._support_help else []
        if self._report is not None:
            topics.extend(doctor_topics(self._report))
        if self.focused and self.focused.id in {
            "support-target",
            "support-gh",
            "support-check",
            "support-candidate",
            "support-review",
            "support-review-back",
            "support-use",
            "support-reset",
        }:
            topics.append("support_status")
        self.app.push_screen(HelpScreen("Compatibility", *topics, "compatibility"))

    async def action_back(self) -> None:
        """Cancel and join owned work before returning."""
        self.stopping = True
        await self._drain()
        self.dismiss(self.terminal_result)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        """Dispatch explicit screen actions."""
        action = event.button.id
        if action == "compatibility-back":
            await self.action_back()
        elif self.mutating:
            return
        elif action in {
            "compatibility-refresh",
            "support-bundled",
            "support-check",
            "support-reset",
        }:
            await self._start_local_action(action)
        elif action == "support-review":
            value = self.query_one("#support-candidate", Select).value
            if isinstance(value, int) and 0 <= value < len(self.candidates):
                self.chosen = self.candidates[value]
                self.generation += 1
                await self._drain()
                self._status_task = asyncio.create_task(self._review(self.generation, self.chosen))
        elif action == "support-review-back":
            self.generation += 1
            await self._drain()
            self.chosen = None
            self.query_one("#support-use", Button).disabled = True
            self.query_one("#support-details", Static).update(
                "Choose a candidate to review; publication claims remain unverified."
            )
        elif (
            action == "support-use"
            and self.chosen is not None
            and (self._status_task is None or self._status_task.done())
        ):
            self.mutating = True
            self.terminal_result = None
            self._status_task = asyncio.create_task(self._update())

    def _invalidate_candidate(self) -> None:
        self._support_help = None
        self.candidates = ()
        self.chosen = None
        self.token = None
        self.catalog_check = None
        self.checked_target = None
        self.current_origin = {"kind": "unavailable"}
        self.query_one("#support-use", Button).disabled = True
        self.query_one("#support-candidate", Select).set_options([])

    async def _start_local_action(self, action: str) -> None:
        self.generation += 1
        self._invalidate_candidate()
        await self._drain()
        if action == "support-check":
            target = self.query_one("#support-target", Input).value
            self.checking = True
            self._status_task = asyncio.create_task(self._check(self.generation, target))
        elif action == "support-reset":
            self.mutating = True
            self.terminal_result = None
            self._status_task = asyncio.create_task(self._reset())
        else:
            self.view_bundled = action == "support-bundled"
            self._status_task = asyncio.create_task(self._observe(self.generation))

    async def on_select_changed(self, event: Select.Changed) -> None:
        """Invalidate an earlier candidate review when selection changes."""
        if event.select.id != "support-candidate" or self.chosen is None or self.mutating:
            return
        value = event.value
        if (
            isinstance(value, int)
            and 0 <= value < len(self.candidates)
            and self.candidates[value] is self.chosen
        ):
            return
        self.generation += 1
        self.chosen = None
        self.query_one("#support-use", Button).disabled = True
        if self._status_task is not None and not self._status_task.done():
            await self._drain()

    async def on_input_changed(self, event: Input.Changed) -> None:
        """Cancel a stale discovery when its target changes."""
        if (
            event.input.id != "support-target"
            or self.mutating
            or (not self.checking and not self.candidates and self.chosen is None)
        ):
            return
        self.generation += 1
        self._invalidate_candidate()
        if self._status_task is not None and not self._status_task.done():
            await self._drain()
            if not self.stopping:
                self._status_task = asyncio.create_task(self._observe(self.generation))

    async def on_unmount(self) -> None:
        """Drain owned work during shutdown."""
        self.stopping = True
        await self._drain()

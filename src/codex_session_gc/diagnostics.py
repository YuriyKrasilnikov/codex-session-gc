# Copyright (c) 2026

"""Observe installed artifact and storage compatibility without cleanup authority."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shlex
import shutil
import threading
import time
import zipfile
from contextlib import ExitStack, asynccontextmanager, suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc import _version
from codex_session_gc import sqlite_engine as sqlite3
from codex_session_gc.compatibility import store as support_store
from codex_session_gc.compatibility.coverage import Coverage, observe_coverage
from codex_session_gc.compatibility.installed_record import read_installed_support_resources
from codex_session_gc.compatibility.observation import (
    BundledSupport,
    ImportedSupport,
    RecordAvailability,
    RecordOrigin,
    SourceSupportObservation,
    SupportSelection,
    observe_bundled_support,
    observe_record,
    observe_unavailable_record,
)
from codex_session_gc.compatibility.store import (
    SupportStoreError,
    read_selected_support,
    recorded_origin,
)
from codex_session_gc.execution.closed_work_profile import (
    ContractRefused,
    load_closed_work_contract,
)
from codex_session_gc.execution.closed_work_request import (
    DatabaseKind,
    PreparationRefused,
    validate_database_schema,
)
from codex_session_gc.execution.resource_policy import READ_BYTES, TIMEOUT_SECONDS
from codex_session_gc.guidance import lookup
from codex_session_gc.guidance.compatibility import doctor_topics
from codex_session_gc.installation.activation import ActivationError
from codex_session_gc.installation.helper_observation import (
    HelperObservation,
    InvalidHelperError,
    observe_helper,
)
from codex_session_gc.installation.process import OwnedProcessError, ProcessLimits, run_owned
from codex_session_gc.installation.read_budget import ReadBudget
from codex_session_gc.installation.transaction import InstallationError
from codex_session_gc.sqlite_read import DirectReadError, read_transaction

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from contextlib import AbstractContextManager

    from codex_session_gc.compatibility.record import ProducerObservation
    from codex_session_gc.execution.closed_work_request import DatabaseContract
    from codex_session_gc.installation.activation import SupportContext


class ObservationCancelledError(Exception):
    """The adapter requested that the bounded reader stop."""


class Status(StrEnum):
    """An observation outcome, never a cleanup permission."""

    LOADED = "loaded"
    MATCHED = "matched"
    MISMATCH = "mismatch"
    MISSING_REQUIRED = "missing_required"
    ABSENT_OPTIONAL = "absent_optional"
    UNKNOWN = "unknown"


STATUS_TOPICS = {
    Status.LOADED: "compatibility",
    Status.MATCHED: "compatibility",
    Status.MISMATCH: "doctor_mismatch",
    Status.MISSING_REQUIRED: "missing_required",
    Status.ABSENT_OPTIONAL: "absent_optional",
    Status.UNKNOWN: "doctor_unknown",
}


@dataclass(frozen=True)
class Observation:
    """One artifact or database observation and its actionable explanation."""

    name: str
    path: str | None
    status: Status
    detail: str
    sha256: str | None = None
    expected_sha256: str | None = None


@dataclass(frozen=True)
class DoctorReport:
    """Separate observations; no global snapshot or deletion eligibility claim."""

    profile: Observation
    helper: Observation
    databases: tuple[Observation, ...]
    source_support: SourceSupportObservation
    coverage: Coverage
    recorded_verification: dict[str, object] | None = None
    selected_support: dict[str, str] | None = None
    channel: dict[str, object] | None = None
    configured_channel: dict[str, object] | None = None
    runtime: dict[str, object] | None = None
    actions: tuple[StatusAction, ...] = ()
    kind: str = "compatibility_observations"
    boundary: str = (
        "Separate read-only observations, not a global snapshot or permission to delete. "
        "Native ownership and fresh execution checks remain required. "
        "SQLite may create or update WAL/SHM files and use ordinary coordination locks; "
        "user tables and histories are not changed or copied."
    )

    @property
    def artifact_topics(self) -> tuple[str, ...]:
        """Keep helper checks distinct from storage checks sharing the same status."""
        helper_key = {
            Status.UNKNOWN: "helper_unavailable",
            Status.MISMATCH: "helper_mismatch",
        }.get(self.helper.status, STATUS_TOPICS[self.helper.status])
        return (
            STATUS_TOPICS[self.profile.status],
            helper_key,
            *(STATUS_TOPICS[item.status] for item in self.databases),
        )

    @property
    def exit_code(self) -> int:
        """Distinguish known incompatibility from incomplete observations."""
        statuses = {item.status for item in (self.profile, self.helper, *self.databases)}
        if statuses & {Status.MISMATCH, Status.MISSING_REQUIRED}:
            return 1
        return 3 if Status.UNKNOWN in statuses else 0


def _check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        message = "Observation exceeded --timeout-seconds; retry with an appropriate bound."
        raise DirectReadError(message)


def _helper(
    path: Path | None, expected: bytes, budget: ReadBudget, resources: ExitStack
) -> tuple[Observation, HelperObservation | None]:
    if path is None:
        return Observation(
            "helper",
            None,
            Status.UNKNOWN,
            "Supply --helper to check the qualified executable.",
            expected_sha256=expected.hex(),
        ), None
    try:
        held = resources.enter_context(observe_helper(path, budget))
        actual = held.digest
        matched = actual == expected
        return Observation(
            "helper",
            str(path),
            Status.MATCHED if matched else Status.MISMATCH,
            "Exact qualified helper bytes observed."
            if matched
            else "Digest differs; use the helper from the release matching this installed package.",
            actual.hex(),
            expected.hex(),
        ), held
    except InvalidHelperError as error:
        return Observation(
            "helper", str(path), Status.MISMATCH, str(error), expected_sha256=expected.hex()
        ), None
    except (OSError, ValueError) as error:
        return Observation(
            "helper", str(path), Status.UNKNOWN, str(error), expected_sha256=expected.hex()
        ), None


def _database(path: Path, contract: DatabaseContract, maximum: int, deadline: float) -> Observation:
    try:
        path.lstat()
    except FileNotFoundError:
        required = contract.kind is DatabaseKind.STATE
        return Observation(
            contract.kind.value,
            str(path),
            Status.MISSING_REQUIRED if required else Status.ABSENT_OPTIONAL,
            "Authoritative state database is absent; check --home."
            if required
            else "Optional database is absent; no storage was created.",
        )
    except OSError as error:
        return Observation(contract.kind.value, str(path), Status.UNKNOWN, str(error))
    try:
        _check_deadline(deadline)
        with read_transaction(path, maximum_bytes=maximum, deadline=deadline) as connection:
            validate_database_schema(connection, contract)
        _check_deadline(deadline)
        return Observation(
            contract.kind.value,
            str(path),
            Status.MATCHED,
            "Exact schema and migration identities observed.",
        )
    except PreparationRefused as error:
        return Observation(
            contract.kind.value,
            str(path),
            Status.MISMATCH,
            f"{error} See the compatibility procedure before cleanup.",
        )
    except (OSError, sqlite3.Error, DirectReadError, ValueError, TypeError) as error:
        return Observation(
            contract.kind.value, str(path), Status.UNKNOWN, f"Observation unavailable: {error}"
        )


def _installed_bundled_support(
    context: SupportContext, producer: ProducerObservation | None, budget: ReadBudget
) -> SourceSupportObservation:
    """Read the claim and execution identity from the selected verified installation."""
    try:
        resources = read_installed_support_resources(context, budget)
        if resources.record_raw is not None:
            observed = observe_record(
                resources.record_raw,
                profile_raw=resources.profile,
                helper_sha256=resources.helper_sha256,
                producer=producer,
            )
            return replace(observed, origin=RecordOrigin.BUNDLED)
    except (
        OSError,
        ValueError,
        KeyError,
        zipfile.BadZipFile,
        SupportStoreError,
        ActivationError,
        InstallationError,
    ):
        pass
    return SourceSupportObservation(
        origin=RecordOrigin.UNAVAILABLE,
        availability=RecordAvailability.UNKNOWN,
        detail="The selected installation's bundled support record is unavailable or malformed.",
        record_sha256=None,
        record=None,
        bindings=None,
        producer_observation=producer,
        producer_origin="not_observed" if producer is None else "caller_supplied_unverified",
        profile_declared_native_inputs_sha256=None,
        profile_native_inputs_origin="unavailable",
    )


def _support_observation(
    selection: SupportSelection,
    profile_raw: bytes | None,
    budget: ReadBudget,
    options: DiagnosticOptions,
    helper_observation: HelperObservation | None = None,
) -> tuple[SourceSupportObservation, dict[str, object] | None]:
    producer = options.producer
    support_context = options.support_context
    helper_sha256 = None if helper_observation is None else helper_observation.digest.hex()
    if isinstance(selection, BundledSupport) and support_context is not None:
        return _installed_bundled_support(support_context, producer, budget), None
    if isinstance(selection, BundledSupport):
        return (
            observe_bundled_support(
                profile_raw=profile_raw, helper_sha256=helper_sha256, producer=producer
            ),
            None,
        )
    try:
        stored = read_selected_support(selection, budget, helper_observation)
        budget.check()
        observation = observe_record(
            stored.raw, profile_raw=profile_raw, helper_sha256=helper_sha256, producer=producer
        )
        budget.check()
        return observation, recorded_origin(stored.receipt)
    except OSError, ValueError, SupportStoreError, ActivationError, InstallationError:
        return observe_unavailable_record(
            selection, profile_raw=profile_raw, producer=producer
        ), None


def _selected_support(selection: SupportSelection) -> dict[str, str] | None:
    if isinstance(selection, BundledSupport):
        return None
    return {
        "installation_id": str(selection.installation_id),
        "record_sha256": selection.record_sha256,
        "context_sha256": selection.context_sha256,
    }


@dataclass(frozen=True, slots=True)
class DiagnosticOptions:
    """Local observation limits and optional caller-reported producer identity."""

    maximum_read_bytes: int = READ_BYTES
    timeout_seconds: float = TIMEOUT_SECONDS
    producer: ProducerObservation | None = None
    support_context: SupportContext | None = None


def inspect_compatibility(
    home: Path,
    helper: Path | None,
    *,
    maximum_read_bytes: int = READ_BYTES,
    timeout_seconds: float = TIMEOUT_SECONDS,
    producer: ProducerObservation | None = None,
) -> DoctorReport:
    """Observe only profile/helper identities and the declared database schemas.

    SQLite may create or update WAL/SHM coordination files and take its normal
    read locks. User tables and histories are not changed or copied.
    Byte bounds apply to each observed file. The deadline covers the observation
    sequence. No helper execution, history reads, writer locks or receipts occur.
    """
    return inspect_selected_compatibility(
        home,
        helper,
        BundledSupport(),
        options=DiagnosticOptions(maximum_read_bytes, timeout_seconds, producer),
    )


def inspect_selected_compatibility(
    home: Path,
    helper: Path | None,
    selection: SupportSelection,
    *,
    options: DiagnosticOptions | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> DoctorReport:
    """Observe one support selection under the shared cooperative read limits.

    An imported selection also reads its installation receipt and selected
    release files. It does not read or create cleanup operation receipts.
    """

    def check_cancelled() -> None:
        if cancelled is not None and cancelled():
            raise ObservationCancelledError

    check_cancelled()
    options = options or DiagnosticOptions()
    maximum_read_bytes = options.maximum_read_bytes
    timeout_seconds = options.timeout_seconds
    if not home.is_absolute() or (helper is not None and not helper.is_absolute()):
        message = "Doctor requires absolute home and helper paths."
        raise ValueError(message)
    if maximum_read_bytes < 1 or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        message = "Observation byte and time bounds must be positive and finite."
        raise ValueError(message)
    deadline = time.monotonic() + timeout_seconds
    budget = ReadBudget(maximum_read_bytes, deadline)
    try:
        check_cancelled()
        contract = load_closed_work_contract()
    except ContractRefused as error:
        support, recorded = _support_observation(selection, None, budget, options)
        return DoctorReport(
            profile=Observation("profile", None, Status.UNKNOWN, str(error)),
            helper=Observation(
                "helper",
                str(helper) if helper else None,
                Status.UNKNOWN,
                "A valid installed profile is required before comparing helper bytes.",
            ),
            databases=(),
            source_support=support,
            coverage=observe_coverage(home, None, deadline),
            recorded_verification=recorded,
            selected_support=_selected_support(selection),
        )
    profile_observation = Observation(
        "profile",
        None,
        Status.LOADED,
        contract.source_identity,
        sha256(contract.evidence.data).hexdigest(),
    )
    with ExitStack() as resources:
        helper_observation, held = _helper(helper, contract.binary_sha256, budget, resources)
        database_observations_list = []
        for item in contract.databases:
            check_cancelled()
            database_observations_list.append(
                _database(home / item.kind.value, item, maximum_read_bytes, deadline)
            )
        database_observations = tuple(database_observations_list)
        check_cancelled()
        support, recorded = _support_observation(
            selection, contract.evidence.data, budget, options, held
        )
    return DoctorReport(
        profile=profile_observation,
        helper=helper_observation,
        databases=database_observations,
        source_support=support,
        coverage=observe_coverage(home, {item.kind.value for item in contract.databases}, deadline),
        recorded_verification=recorded,
        selected_support=_selected_support(selection),
    )


def _render_artifacts(report: DoctorReport, lines: list[str]) -> None:
    for item in (report.profile, report.helper, *report.databases):
        lines.append(f"{item.name}: {item.status} — {item.detail}")
        if item.path is not None:
            lines.append(f"  Path: {item.path}")
        if item.sha256 is not None:
            lines.append(f"  SHA-256: {item.sha256}")
        if item.expected_sha256 is not None:
            lines.append(f"  Expected SHA-256: {item.expected_sha256}")


def _render_coverage(report: DoctorReport, lines: list[str]) -> None:
    coverage = report.coverage
    lines.append(f"coverage: {coverage.boundary}")
    lines.append(f"  Inspected root: {coverage.inspected_root}")
    lines.append(f"  Producer root: {coverage.producer_root_observation}")
    for path_observation in coverage.observations:
        lines.append(
            f"  {path_observation.component}: {path_observation.presence}; "
            f"profile: {path_observation.profile_relation}"
        )
        lines.append(f"    Path: {path_observation.path}")
        lines.append(f"    Observed at: {path_observation.observed_at}")
        lines.append(f"    {path_observation.detail}")
        lines.append(f"    Next: {path_observation.next_action}")


def _render_support(report: DoctorReport, lines: list[str]) -> None:
    support = report.source_support
    lines.append(f"source support: {support.availability} — {support.detail}")
    lines.append(f"  Origin: {support.origin}")
    if report.recorded_verification is not None:
        lines.append("  Verification origin: verification_recorded_not_reauthenticated")
    if support.record is not None:
        record = support.record
        lines.append(f"  Claimed status: {record.status}")
        lines.append(f"  Scope: {record.source_origin.scope}")
        lines.append(
            f"  Target source: {record.target.repository} "
            f"{record.target.source.ref} {record.target.source.commit}"
        )
        lines.append(f"  Source report SHA-256: {record.report_sha256}")
        lines.extend(f"  Condition: {condition.description}" for condition in record.conditions)
    if support.bindings is not None:
        lines.append(f"  Identity binding: {support.bindings.state}")
        lines.extend(f"    {check.field}: {check.state}" for check in support.bindings.checks)
    if support.profile_declared_native_inputs_sha256 is not None:
        lines.append(
            "  Profile-declared native inputs SHA-256 "
            "(not an independent source observation): "
            f"{support.profile_declared_native_inputs_sha256}"
        )


def _render_runtime(report: DoctorReport, lines: list[str]) -> None:
    if report.runtime is not None:

        def projected(value: object) -> object:
            if isinstance(value, RuntimeObservation):
                return asdict(value)
            if isinstance(value, dict):
                return {key: projected(item) for key, item in value.items()}
            return value

        lines.append("runtime: " + json.dumps(projected(report.runtime), ensure_ascii=True))
        for action in report.actions:
            lines.append(f"action {action.kind}: {action.label} — {action.reason}")
            if action.required_inputs:
                lines.append("  Required: " + ", ".join(action.required_inputs))
            if action.argv is not None:
                if all(argument.isprintable() for argument in action.argv):
                    lines.append("  Command: " + shlex.join(action.argv))
                else:
                    lines.append("  Command unavailable: an argument contains control characters.")


def terminal(report: DoctorReport) -> str:
    """Render observations without treating a match as authority."""
    lines = [report.boundary]
    _render_artifacts(report, lines)
    _render_coverage(report, lines)
    _render_support(report, lines)
    if report.channel is not None:
        lines.append("channel: " + json.dumps(report.channel, ensure_ascii=True, default=str))
    if report.configured_channel is not None:
        lines.append(
            "configured channel: "
            + json.dumps(report.configured_channel, ensure_ascii=True, default=str)
        )
    _render_runtime(report, lines)
    for key in doctor_topics(report):
        topic = lookup(key)
        lines.append(f"Next: {topic.next_steps[0]} (codex-session-gc explain {key})")
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class RuntimeObservation:
    """One independently scoped, timestamped runtime observation."""

    state: str
    value: object | None
    source: str
    scope: str
    observed_at: str
    detail: str


@dataclass(frozen=True, slots=True)
class StatusAction:
    """An offered action, never authority to perform it."""

    kind: str
    label: str
    enabled: bool
    reason: str
    required_inputs: tuple[str, ...] = ()
    argv: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class RuntimeContext:
    """Facts belonging to the actual adapter, not another process."""

    surface: str
    mcp_response: object | None = None


@dataclass(frozen=True, slots=True)
class StatusRequest:
    """Frozen inputs for one status observation."""

    home: Path
    helper: Path | None
    selection: SupportSelection | None
    options: DiagnosticOptions = DiagnosticOptions()
    codex: Path | None = None
    mcp_name: str | None = None
    selection_source: str = "absent_bundled"
    support_context: SupportContext | None = None
    context_state: str = "unmanaged"
    resolve_codex_from_path: bool = True
    codex_origin: str | None = None
    selected_release: str | None = None


def _runtime_observation(
    state: str, value: object | None, source: str, scope: str, detail: str
) -> RuntimeObservation:
    return RuntimeObservation(state, value, source, scope, datetime.now(UTC).isoformat(), detail)


def _reset_action(context: SupportContext | None) -> StatusAction:
    if context is None:
        return StatusAction(
            "reset_support",
            "Use bundled by default",
            enabled=False,
            reason="A managed installation context is required.",
            required_inputs=("installation_context",),
        )
    return StatusAction(
        "reset_support",
        "Use bundled by default",
        enabled=True,
        reason="Reset the support selection for this managed installation.",
        argv=(
            "codex-session-gc",
            "support",
            "reset",
            "--install-dir",
            str(context.layout.base),
            "--installation-id",
            str(context.installation_id),
        ),
    )


def _install_action(release: str | None, context: SupportContext | None) -> StatusAction:
    if (
        release is None
        or re.fullmatch(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", release) is None
    ):
        return StatusAction(
            "install_release",
            "Install a release",
            enabled=False,
            reason="Choose an exact stable release to stage.",
            required_inputs=("release",),
        )
    argv: tuple[str, ...] = (
        "codex-session-gc",
        "update",
        "--release",
        release,
        "--action",
        "stage",
    )
    if context is not None:
        argv += ("--install-dir", str(context.layout.base))
    return StatusAction(
        "install_release",
        "Install a release",
        enabled=True,
        reason="Verify and stage the selected release alongside existing installations.",
        argv=argv,
    )


def _reconnect_action(context: SupportContext | None, response: object | None) -> StatusAction:
    server_version = response.get("gc_version") if isinstance(response, dict) else None
    if context is None or not isinstance(server_version, str) or not server_version:
        reason = "Ask the existing connection for its version; the comparison is unavailable."
        enabled = False
    elif server_version == context.consumer_version:
        reason = "The responding server reports the selected installation version."
        enabled = False
    else:
        reason = "The responding server reports a different version from the selected installation."
        enabled = True
    return StatusAction("reconnect_mcp", "Reconnect MCP", enabled=enabled, reason=reason)


def status_actions(
    parsed_version: str | None,
    *,
    support_context: SupportContext | None = None,
    mcp_response: object | None = None,
    selected_release: str | None = None,
) -> tuple[StatusAction, ...]:
    """Describe explicit operations without executing or authorizing them."""
    reset = _reset_action(support_context)
    install = _install_action(selected_release, support_context)
    reconnect = _reconnect_action(support_context, mcp_response)
    return (
        StatusAction("refresh", "Refresh", enabled=True, reason="Repeat local observations."),
        StatusAction(
            "check_support",
            "Check support",
            enabled=True,
            reason="Explicit discovery; confirm the requested Codex version.",
            required_inputs=() if parsed_version else ("codex_version",),
        ),
        StatusAction(
            "update_support",
            "Verify and use support",
            enabled=False,
            reason="Select a candidate and verify the execution identity first.",
            required_inputs=("candidate", "expected_selection"),
        ),
        StatusAction(
            "use_bundled_once",
            "View bundled once",
            enabled=True,
            reason="Changes this observation only.",
        ),
        reset,
        install,
        reconnect,
    )


_MAX_CONFIG_ARGUMENT = 1024
_MAX_EXECUTABLE_BYTES = 1024**3


def _safe_arguments(args: list[object]) -> list[str] | None:
    flags = {
        "--home",
        "--helper",
        "--receipt-dir",
        "--support-install-dir",
        "--support-installation-id",
        "--codex",
        "--mcp-name",
    }
    safe = ["mcp"]
    index = 1
    while index < len(args):
        flag = args[index]
        value = args[index + 1] if index + 1 < len(args) else None
        if flag == "--read-only":
            safe.append(flag)
            index += 1
        elif (
            isinstance(flag, str)
            and flag in flags
            and isinstance(value, str)
            and len(value) <= _MAX_CONFIG_ARGUMENT
        ):
            safe.extend((flag, value))
            index += 2
        else:
            return None
    return safe


def _parse_configuration(raw: bytes) -> object:
    try:
        return json.loads(raw)
    except ValueError, TypeError, UnicodeError, RecursionError:
        return None


def _configuration_projection(raw: bytes, name: str) -> dict[str, object] | None:
    """Project only known launch fields; never retain arbitrary configuration."""
    data = _parse_configuration(raw)
    if not isinstance(data, dict) or data.get("name") != name:
        return None
    transport = data.get("transport")
    if not isinstance(transport, dict) or transport.get("type") != "stdio":
        return None
    command, args = transport.get("command"), transport.get("args")
    if not isinstance(command, str) or not isinstance(args, list):
        return None
    if Path(command).name != "codex-session-gc" or not args or args[0] != "mcp":
        return {"recognized": False}
    safe = _safe_arguments(args)
    if safe is None:
        return {"recognized": False}
    return {"recognized": True, "command": "codex-session-gc", "arguments": safe}


@asynccontextmanager
async def _held_executable(
    chosen: str, options: DiagnosticOptions, deadline: float
) -> AsyncIterator[tuple[Path, ReadBudget, HelperObservation]]:
    """Keep the descriptor open until any cancellation-owned hashing worker exits."""
    budget = ReadBudget(min(options.maximum_read_bytes, _MAX_EXECUTABLE_BYTES), deadline)

    def opening() -> tuple[Path, AbstractContextManager[HelperObservation], HelperObservation]:
        path = Path(chosen).expanduser().resolve(strict=True)
        context = observe_helper(path, budget)
        return path, context, context.__enter__()

    task = asyncio.create_task(asyncio.to_thread(opening))
    try:
        path, context, held = await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.shield(task)
        if not task.cancelled() and task.exception() is None:
            _, context, _ = task.result()
            context.__exit__(None, None, None)
        raise
    try:
        yield path, budget, held
    finally:
        context.__exit__(None, None, None)


async def _validate_executable(held: HelperObservation, budget: ReadBudget) -> None:
    task = asyncio.create_task(asyncio.to_thread(held.validate, budget))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.shield(task)
        if not task.cancelled():
            task.exception()
        raise


def _process_limits(deadline: float, output_bytes: int) -> ProcessLimits:
    remaining = min(10.0, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError
    return ProcessLimits(remaining, output_bytes)


async def _version_observation(
    path: Path, home: Path, held: HelperObservation, budget: ReadBudget, deadline: float
) -> tuple[RuntimeObservation, str | None]:
    environment = dict(os.environ, CODEX_HOME=str(home))
    try:
        output = await run_owned(
            [str(path), "--version"],
            cwd="/",
            environment=environment,
            limits=_process_limits(deadline, 4096),
        )
    except TimeoutError, OwnedProcessError:
        await _validate_executable(held, budget)
        return _runtime_observation(
            "unknown",
            None,
            "native --version",
            str(path),
            "Native version observation failed or was unavailable.",
        ), None
    await _validate_executable(held, budget)
    lines = output.decode("utf-8", "replace").strip().splitlines()
    raw = lines[0][:4096] if lines else ""
    match = re.fullmatch(r"codex(?:-cli)?\s+(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)", raw)
    parsed = match.group(1) if match else None
    safe_raw = "".join(character if character.isprintable() else "?" for character in raw)
    return _runtime_observation(
        "observed" if parsed else "unknown",
        {"raw": safe_raw, "parsed": parsed},
        "native --version",
        str(path),
        "Version output does not attest source or storage identity.",
    ), parsed


async def _configuration_observation(
    path: Path, request: StatusRequest, held: HelperObservation, budget: ReadBudget, deadline: float
) -> RuntimeObservation:
    if request.mcp_name is None:
        return _runtime_observation(
            "not_observed",
            None,
            "native configuration",
            "selected Codex home",
            "No configuration was read.",
        )
    try:
        output = await run_owned(
            [str(path), "mcp", "get", request.mcp_name, "--json"],
            cwd="/",
            environment=dict(os.environ, CODEX_HOME=str(request.home)),
            limits=_process_limits(deadline, 1024 * 1024),
        )
    except TimeoutError, OwnedProcessError:
        await _validate_executable(held, budget)
        return _runtime_observation(
            "unknown",
            None,
            "native configuration",
            "selected Codex home",
            "Configuration observation failed or was unavailable.",
        )
    await _validate_executable(held, budget)
    projected = _configuration_projection(output, request.mcp_name)
    return _runtime_observation(
        "observed" if projected is not None else "unknown",
        projected,
        "native configuration",
        "selected Codex home",
        "Configuration does not identify a running server."
        if projected is not None
        else "Configuration response shape was not recognized.",
    )


def _unavailable_codex(
    request: StatusRequest, source: str, *, failed: bool
) -> tuple[RuntimeObservation, RuntimeObservation, RuntimeObservation, str | None]:
    state = "unknown" if failed else "unavailable"
    executable = _runtime_observation(
        state,
        None,
        source,
        "selected executable",
        "Executable observation failed or changed."
        if failed
        else "Select an executable Codex path to observe it.",
    )
    version = _runtime_observation(
        state,
        None,
        "native --version",
        "selected executable",
        "Native observation failed or the executable changed."
        if failed
        else "The executable version was not observed.",
    )
    configuration = _runtime_observation(
        state if request.mcp_name else "not_observed",
        None,
        "native configuration",
        "selected Codex home",
        "Configuration observation failed or was unavailable."
        if request.mcp_name
        else "No configuration was read.",
    )
    return executable, version, configuration, None


async def _observe_codex(
    request: StatusRequest, deadline: float
) -> tuple[RuntimeObservation, RuntimeObservation, RuntimeObservation, str | None]:
    """Observe one executable, its version, and optional redacted configuration."""
    source = request.codex_origin or ("explicit path" if request.codex else "invocation PATH")
    chosen = (
        str(request.codex)
        if request.codex
        else (shutil.which("codex") if request.resolve_codex_from_path else None)
    )
    if not chosen:
        return _unavailable_codex(request, source, failed=False)
    try:
        async with _held_executable(chosen, request.options, deadline) as (path, budget, held):
            executable = _runtime_observation(
                "observed",
                {"path": str(path), "sha256": held.digest.hex()},
                source,
                "selected executable",
                "These bytes do not identify the producer of existing histories.",
            )
            version, parsed = await _version_observation(path, request.home, held, budget, deadline)
            configuration = await _configuration_observation(path, request, held, budget, deadline)
            return executable, version, configuration, parsed
    except OSError, ValueError, TimeoutError, OwnedProcessError:
        return _unavailable_codex(request, source, failed=True)


def _resolve_runtime_selection(
    request: StatusRequest, deadline: float
) -> tuple[SupportSelection | None, str, bool, SupportSelection | None]:
    selected = request.selection
    configured_selection: SupportSelection | None = None
    source = "absent_bundled"
    unavailable = False
    if request.support_context is not None:
        budget = ReadBudget(request.options.maximum_read_bytes, deadline)
        configured = support_store.resolve_support_selection(request.support_context, None, budget)
        if isinstance(configured.selection, (BundledSupport, ImportedSupport)):
            configured_selection = configured.selection
        if configured.status == "unavailable":
            source = "unavailable"
        elif isinstance(configured.selection, ImportedSupport):
            source = "imported"
        else:
            source = "absent_bundled" if configured.status == "bundled" else "explicit_bundled"
        resolved = (
            configured
            if selected is None
            else support_store.resolve_support_selection(request.support_context, selected, budget)
        )
        selected = (
            resolved.selection
            if isinstance(resolved.selection, (BundledSupport, ImportedSupport))
            else None
        )
        unavailable = resolved.status == "unavailable"
    elif request.context_state not in ("unmanaged", "resolved"):
        source = "unavailable"
        unavailable = True
    elif selected is None:
        selected = BundledSupport()
        configured_selection = selected
    elif request.context_state == "unmanaged":
        configured_selection = BundledSupport()
    return (None if unavailable else selected), source, unavailable, configured_selection


def _inspect_runtime(
    request: StatusRequest, deadline: float, stop: threading.Event, cancelled: object
) -> tuple[DoctorReport, str, SupportSelection | None]:
    selected, source, unavailable, configured = _resolve_runtime_selection(request, deadline)
    report = inspect_selected_compatibility(
        request.home,
        request.helper,
        selected or BundledSupport(),
        options=replace(request.options, support_context=request.support_context),
        cancelled=lambda: stop.is_set() or (callable(cancelled) and cancelled()),
    )
    if unavailable:
        report = replace(
            report,
            source_support=replace(
                report.source_support,
                origin=RecordOrigin.UNAVAILABLE,
                availability=RecordAvailability.UNKNOWN,
                detail="The configured support selection is unavailable; no fallback is assumed.",
                record_sha256=None,
                record=None,
                bindings=None,
            ),
            recorded_verification=None,
            selected_support=None,
        )
    if stop.is_set() or (callable(cancelled) and cancelled()):
        raise ObservationCancelledError
    if request.support_context is None:
        state = "channel_not_observed" if request.context_state == "unmanaged" else "unavailable"
        report = replace(
            report, channel={"status": state, "detail": "No managed channel observation."}
        )
    else:
        budget = ReadBudget(request.options.maximum_read_bytes, deadline)
        observed = support_store.resolve_channel_disposition(
            request.support_context, selected, budget
        )
        configured_observed = (
            observed
            if configured == selected
            else support_store.resolve_channel_disposition(
                request.support_context, configured, budget
            )
        )
        report = replace(
            report, channel=asdict(observed), configured_channel=asdict(configured_observed)
        )
    return report, source, selected


def _runtime_projection(
    request: StatusRequest,
    runtime: RuntimeContext,
    source: str,
    effective: SupportSelection | None,
    codex: tuple[RuntimeObservation, RuntimeObservation, RuntimeObservation, str | None],
) -> dict[str, object]:
    executable, version, configuration, _ = codex
    consumer = _runtime_observation(
        "observed",
        {
            "version": _version.__version__,
            "package_origin": _version.__file__,
            "surface": runtime.surface,
        },
        "running code",
        runtime.surface,
        "The imported code reports its own version; this is not binary provenance.",
    )
    response = _runtime_observation(
        "observed" if runtime.mcp_response is not None else "not_observed",
        runtime.mcp_response,
        "responding server",
        "existing MCP connection",
        "Only a responding server can report itself.",
    )
    selection = _runtime_observation(
        "unknown" if source == "unavailable" else "observed",
        {
            "configured_source": source,
            "effective_source": "unavailable"
            if effective is None
            else "bundled"
            if isinstance(effective, BundledSupport)
            else "imported",
        },
        "selection resolver",
        "this observation",
        "Selection does not authenticate a claim.",
    )
    context = request.support_context if request.context_state == "resolved" else None
    installation = _runtime_observation(
        "observed"
        if context is not None
        else ("not_observed" if request.context_state == "unmanaged" else "unknown"),
        None
        if context is None
        else {
            "version": context.consumer_version,
            "installation_id": str(context.installation_id),
            "binding": asdict(context.binding),
        },
        "validated managed installation",
        "selected installation",
        "The selected installation is independent of the running consumer.",
    )
    return {
        "consumer": consumer,
        "installation": installation,
        "producer": {"executable": executable, "version": version},
        "support_selection": selection,
        "mcp_configuration": configuration,
        "mcp_response": response,
    }


async def observe_runtime_status(
    request: StatusRequest, runtime: RuntimeContext, cancelled: object
) -> DoctorReport:
    """Observe compatibility and the chosen executable using owned, bounded work."""
    deadline = time.monotonic() + request.options.timeout_seconds
    stop = threading.Event()
    worker = asyncio.create_task(
        asyncio.to_thread(_inspect_runtime, request, deadline, stop, cancelled)
    )
    try:
        report, source, effective = await asyncio.shield(worker)
    except asyncio.CancelledError:
        stop.set()
        while not worker.done():
            with suppress(asyncio.CancelledError, ObservationCancelledError):
                await asyncio.shield(worker)
        if not worker.cancelled():
            worker.exception()
        raise
    except ObservationCancelledError:
        raise asyncio.CancelledError from None
    if callable(cancelled) and cancelled():
        raise asyncio.CancelledError
    codex = await _observe_codex(request, deadline)
    return replace(
        report,
        runtime=_runtime_projection(request, runtime, source, effective, codex),
        actions=status_actions(
            codex[3],
            support_context=request.support_context
            if request.context_state == "resolved"
            else None,
            mcp_response=runtime.mcp_response,
            selected_release=request.selected_release,
        ),
    )

# Copyright (c) 2026
"""Explicit support discovery and saved-selection commands."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import sys
import time
import zipfile
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from codex_session_gc._version import __version__
from codex_session_gc.cli.helper_discovery import discover_helper
from codex_session_gc.compatibility import discovery as catalog_discovery
from codex_session_gc.compatibility import intake as catalog_intake
from codex_session_gc.compatibility.catalog import LookupState
from codex_session_gc.compatibility.installed_record import read_installed_support_resources
from codex_session_gc.compatibility.observation import (
    BundledSupport,
    ImportedSupport,
)
from codex_session_gc.compatibility.record import SupportRecord, parse_record
from codex_session_gc.compatibility.store import (
    SelectionObservation,
    SupportConflictError,
    SupportStoreError,
    compare_installed_execution,
    read_selection,
    read_support,
    recorded_origin,
    reset_selection,
    resolve_channel_disposition,
    resolve_support_selection,
)
from codex_session_gc.installation.__main__ import InstallerError, _tool
from codex_session_gc.installation.activation import (
    ActivationError,
    SupportContext,
    resolve_support_context,
)
from codex_session_gc.installation.discovery import DiscoveryError
from codex_session_gc.installation.download import DownloadError, HttpsTransport
from codex_session_gc.installation.helper_observation import observe_helper
from codex_session_gc.installation.model import InstallLayout
from codex_session_gc.installation.process import OwnedProcessError
from codex_session_gc.installation.provenance import ProvenanceRefusalError, VerifierPreflightError
from codex_session_gc.installation.read_budget import ReadBudget
from codex_session_gc.installation.transaction import InstallationBusyError, InstallationError


def _positive_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        msg = "A finite positive duration is required."
        raise argparse.ArgumentTypeError(msg)
    return result


def _codex_version(value: str) -> str:
    if re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value) is None:
        msg = "An exact X.Y.Z version is required."
        raise argparse.ArgumentTypeError(msg)
    return value


def add_support_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add support actions alongside the existing import and show parsers."""
    actions = {
        "check": "Verify and save a catalog observation online without changing the selection.",
        "update": "Verify the exact assessment online and change the saved selection.",
        "status": "Inspect the saved selection and last catalog observation offline.",
        "reset": "Change the saved selection to the bundled assessment.",
    }
    for name, description in actions.items():
        command = commands.add_parser(
            name,
            help=description,
            description=description,
            epilog=(
                "For offline guidance run codex-session-gc explain support_status. "
                "For catalog decisions use the exact topic, for example "
                "codex-session-gc explain target_unassessed. "
                "For an unknown support outcome use codex-session-gc explain support_unknown."
            ),
        )
        command.add_argument("--install-dir", type=Path)
        command.add_argument("--installation-id", type=UUID)
        command.add_argument("--json", action="store_true")
        if name != "reset":
            command.add_argument("--helper", type=Path)
        if name in ("check", "update"):
            command.add_argument("--codex-version", type=_codex_version, required=True)
            command.add_argument("--network-seconds", type=_positive_float, default=120.0)
            command.add_argument("--gh", type=Path)


def _budget() -> ReadBudget:
    return ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)


def _selection_value(selection: object) -> dict[str, object] | None:
    if isinstance(selection, BundledSupport):
        return {"kind": "bundled"}
    if isinstance(selection, ImportedSupport):
        return {
            "kind": "imported",
            "record_sha256": selection.record_sha256,
            "context_sha256": selection.context_sha256,
        }
    return None


def _emit(result: dict[str, object], *, json_output: bool) -> None:
    sys.stdout.write(
        json.dumps(result, sort_keys=True, indent=None if json_output else 2, default=str) + "\n"
    )


def _current_helper(arguments: argparse.Namespace) -> tuple[Path | None, str | None, object]:
    helper = arguments.helper
    if helper is None:
        helper = discover_helper().path
    if helper is None:
        return None, None, "The current helper observation is unavailable."
    try:
        with observe_helper(helper, _budget()) as helper_observation:
            helper_digest = helper_observation.digest.hex()
            return (
                helper,
                helper_digest,
                {"helper_path": str(helper), "helper_sha256": helper_digest},
            )
    except (OSError, ValueError) as error:
        return None, None, f"The current helper observation is unavailable: {error}"


def _status(
    arguments: argparse.Namespace, context: SupportContext, result: dict[str, object]
) -> int:
    _helper_path, helper_digest, helper_detail = _current_helper(arguments)
    result["details"] = [helper_detail]
    resolved = resolve_support_selection(context, None, _budget())
    result["selection"] = _selection_value(resolved.selection)
    result["channel"] = asdict(resolve_channel_disposition(context, resolved.selection, _budget()))
    if resolved.status == "unavailable":
        result["outcome"] = "unavailable"
        result["details"] = [resolved.detail]
        return 3
    result["outcome"] = "bundled" if isinstance(resolved.selection, BundledSupport) else "selected"
    if isinstance(resolved.selection, BundledSupport):
        try:
            resources = read_installed_support_resources(context, _budget())
        except (OSError, ValueError, ActivationError, InstallationError) as error:
            result["outcome"] = "unavailable"
            result["details"] = [str(error)]
            return 3
        if resources.record_raw is None:
            result["outcome"] = "unavailable"
            result["details"] = ["The selected installation has no bundled support record."]
            return 3
        record = parse_record(resources.record_raw)
        digest = hashlib.sha256(resources.record_raw).hexdigest()
        result["record"] = {
            "sha256": digest,
            "claim_status": record.status.value,
            "conditions": [item.description for item in record.conditions],
        }
        details = result["details"]
        if isinstance(details, list):
            details.append(
                {
                    "helper_agreement": "unavailable"
                    if helper_digest is None
                    else "match"
                    if helper_digest == record.execution.helper_sha256
                    else "mismatch"
                }
            )
    if isinstance(resolved.selection, ImportedSupport):
        stored = read_support(
            context.layout,
            context.installation_id,
            resolved.selection.record_sha256,
            resolved.selection.context_sha256,
            budget=_budget(),
        )
        details = result["details"]
        if isinstance(details, list):
            details.append(recorded_origin(stored.receipt))
            record = parse_record(stored.raw)
            result["record"] = {
                "sha256": resolved.selection.record_sha256,
                "claim_status": record.status.value,
                "conditions": [item.description for item in record.conditions],
                "verification": asdict(stored.receipt),
            }
            expected = record.execution.helper_sha256
            details.append(
                {
                    "helper_agreement": "unavailable"
                    if helper_digest is None
                    else "match"
                    if helper_digest == expected
                    else "mismatch"
                }
            )
    return 0


def _reset(
    context: SupportContext, observed: SelectionObservation, result: dict[str, object]
) -> int:
    if observed.token is None:
        result["outcome"] = "unavailable"
        result["details"] = [observed.detail]
        return 3
    result["outcome"] = reset_selection(context, observed.token)
    result["selection"] = {"kind": "bundled"} if result["outcome"] != "unknown" else None
    return 3 if result["outcome"] == "unknown" else 0


def _installed_agreement(context: SupportContext, record: SupportRecord) -> tuple[str, str | None]:
    try:
        resources = read_installed_support_resources(context, _budget())
        return compare_installed_execution(record, resources).value, None
    except (
        OSError,
        ValueError,
        KeyError,
        zipfile.BadZipFile,
        ActivationError,
        InstallationError,
    ) as error:
        return "unknown", str(error)


async def _catalog_operation(
    arguments: argparse.Namespace, context: SupportContext, result: dict[str, object]
) -> int:
    """Authenticate/cache one exact target and optionally select its frozen record."""
    gh = await asyncio.to_thread(_tool, arguments.gh, "gh")
    transport = HttpsTransport(purpose="compatibility")
    limits = catalog_discovery.CatalogLimits(
        asyncio.get_running_loop().time() + arguments.network_seconds
    )
    check = await catalog_intake.check_catalog(
        context, arguments.codex_version, gh, transport, limits
    )
    catalog = check.verified.catalog
    result["catalog"] = {
        "sha256": catalog.sha256,
        "revision": catalog.revision,
        "authenticated_publication": asdict(check.verified.publication),
    }
    result["outcome"] = check.outcome
    result["decision"] = None if check.lookup.decision is None else asdict(check.lookup.decision)
    result["captured_selection"] = _selection_value(check.selection.selection)
    observed_catalog = check.channel.catalog
    result["channel"] = {
        "status": check.channel.status,
        "catalog_sha256": None if observed_catalog is None else observed_catalog.sha256,
        "revision": None if observed_catalog is None else observed_catalog.revision,
        "last_checked_at": check.channel.last_checked_at,
        "detail": check.channel.detail,
    }
    result["details"] = [
        "Catalog observation outcome is unknown; selected record was not changed."
        if check.outcome == "unknown"
        else "Authenticated catalog observation stored; selected record is unchanged."
    ]
    if check.assessment is not None:
        result["record"] = {
            "sha256": check.assessment.decision.record_sha256,
            "claim_status": check.assessment.record.status.value,
            "conditions": [item.description for item in check.assessment.record.conditions],
            "origin": "catalog_authenticated_membership",
        }
    if check.outcome == "unknown":
        return 3
    helper_path, helper_digest, helper_detail = await asyncio.to_thread(_current_helper, arguments)
    result["helper"] = {
        "observation": helper_detail,
        "agreement": (
            "unavailable"
            if helper_digest is None or check.assessment is None
            else "match"
            if helper_digest == check.assessment.record.execution.helper_sha256
            else "mismatch"
        ),
    }
    if arguments.support_action == "check":
        return 0
    if (
        check.outcome != "supported"
        or check.lookup.state is not LookupState.SUPPORTED
        or check.assessment is None
    ):
        result["details"] = [f"No selection was changed; catalog outcome: {check.outcome}."]
        return 1
    if check.selection.status == "unavailable" or check.selection.token is None:
        result["outcome"] = "unavailable"
        result["details"] = ["The saved selection cannot be safely observed."]
        return 3
    agreement, agreement_detail = await asyncio.to_thread(
        _installed_agreement, context, check.assessment.record
    )
    result["details"] = [
        helper_detail,
        {"installed_execution": agreement, "detail": agreement_detail},
    ]
    mismatch = agreement == "mismatch" or (
        helper_digest is not None
        and helper_digest != check.assessment.record.execution.helper_sha256
    )
    if mismatch or helper_digest is None or agreement != "match":
        result["outcome"] = "refused" if mismatch else "unavailable"
        result["details"] = [
            "Installed execution or current helper differs from the catalog record."
            if mismatch
            else (
                agreement_detail
                or "Current helper or installed execution observation is unavailable."
            )
        ]
        if mismatch:
            result["actions"] = ["Use the matched installation or restore its helper."]
        return 1 if mismatch else 3
    result["outcome"] = await catalog_intake.update_catalog(
        context, check, transport, limits, helper=helper_path
    )
    uncertain = result["outcome"] == "unknown"
    result["selection"] = (
        None
        if uncertain
        else _selection_value(
            (await asyncio.to_thread(read_selection, context, _budget())).selection
        )
    )
    return 3 if uncertain else 0


def _attach_offline_result(context: SupportContext | None, result: dict[str, object]) -> None:
    """Show the last local decision for the configured pin after a channel operation."""
    if context is None or result["operation"] not in ("check", "update"):
        return
    try:
        local = resolve_support_selection(context, None, _budget())
        result["observed_selection"] = _selection_value(local.selection)
        if result["operation"] == "check":
            result["selection"] = result["observed_selection"]
        result["selected_channel"] = asdict(
            resolve_channel_disposition(context, local.selection, _budget())
        )
    except (OSError, ValueError, SupportStoreError, ActivationError, InstallationError) as error:
        result["selected_channel"] = {"status": "unavailable", "detail": str(error)}


def _unavailable_outcome(error: Exception, action: str) -> str:
    if isinstance(error, (KeyError, zipfile.BadZipFile)):
        return "unavailable"
    return "channel_unavailable" if action in ("check", "update") else "unavailable"


def run_support(arguments: argparse.Namespace) -> int:
    """Execute one support action; report observations as a single object."""
    action = arguments.support_action
    result: dict[str, object] = {
        "operation": action,
        "outcome": "unknown",
        "requested_codex_version": getattr(arguments, "codex_version", None),
        "context": None,
        "selection": None,
        "candidates": [],
        "discovery": None,
        "details": [],
        "actions": [],
    }
    if (arguments.install_dir is None) != (arguments.installation_id is None):
        result["outcome"] = "refused"
        result["details"] = ["Both installation context options must be supplied together."]
        _emit(result, json_output=arguments.json)
        return 2
    explicit = (
        None
        if arguments.install_dir is None
        else (
            InstallLayout(arguments.install_dir.expanduser().absolute()),
            arguments.installation_id,
        )
    )
    context: SupportContext | None = None
    try:
        resolution = resolve_support_context(explicit, _budget())
        context = resolution.context
        observed = None if context is None else read_selection(context, _budget())
        if context is None:
            result["context"] = {
                "status": resolution.status,
                "detail": resolution.detail,
                "running_version": __version__,
            }
        else:
            result["context"] = {
                "installation_id": str(context.installation_id),
                "release": str(context.release),
                "consumer_version": context.consumer_version,
                "running_version": __version__,
                "binding": asdict(context.binding),
            }
            result["selection"] = (
                _selection_value(observed.selection)
                if action not in ("check", "update") and observed
                else None
            )
        if context is None:
            result["outcome"] = "unavailable"
            result["details"] = [resolution.detail]
            code = 3
        elif action == "status" and context is not None:
            code = _status(arguments, context, result)
        elif action == "reset" and context is not None and observed is not None:
            code = _reset(context, observed, result)
        else:
            code = asyncio.run(_catalog_operation(arguments, context, result))
    except catalog_discovery.PublicationUnavailableError as error:
        result["outcome"] = "channel_unavailable" if error.reason == "unavailable" else error.reason
        result["details"] = [str(error)]
        code = 3
    except (SupportConflictError, InstallationBusyError) as error:
        result["outcome"] = "conflict"
        result["details"] = [str(error)]
        code = 1
    except (
        DownloadError,
        InstallerError,
        VerifierPreflightError,
        OSError,
        TimeoutError,
        KeyError,
        zipfile.BadZipFile,
    ) as error:
        result["outcome"] = _unavailable_outcome(error, action)
        result["details"] = [str(error)]
        code = 3
    except (
        DiscoveryError,
        SupportStoreError,
        ProvenanceRefusalError,
        OwnedProcessError,
        InstallationError,
        ActivationError,
        ValueError,
    ) as error:
        result["outcome"] = "refused"
        result["details"] = [str(error)]
        code = 1
    _attach_offline_result(context, result)
    _emit(result, json_output=arguments.json)
    return code

# Copyright (c) 2026

"""Explicit verified intake of one content-addressed support record."""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import UUID

from anyio import CancelScope

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.cli.helper_discovery import HELPER_MAX_BYTES, discover_helper
from codex_session_gc.compatibility.catalog import (
    CatalogDecision,
    CatalogLookup,
    DecisionState,
    _version,
    resolve_version,
    validate_assessment,
)
from codex_session_gc.compatibility.discovery import (
    _AUTH_TOKEN,
    RAW_BASE,
    CatalogAssessment,
    CatalogLimits,
    VerifiedCatalog,
    discover_catalog_publication,
    fetch_channel_bytes,
)
from codex_session_gc.compatibility.observation import ImportedSupport
from codex_session_gc.compatibility.record import MAX_RECORD_BYTES
from codex_session_gc.compatibility.store import (
    CatalogSelectionGuard,
    ChannelMutation,
    ChannelObservation,
    SelectionObservation,
    SupportIntakeReceipt,
    SupportStoreError,
    observe_catalog,
    promote_catalog_assessment,
    promote_support,
    read_channel,
    read_selection,
    save_selection,
)
from codex_session_gc.compatibility.verification import verify_catalog
from codex_session_gc.installation.discovery import fetch_metadata
from codex_session_gc.installation.download import download_asset
from codex_session_gc.installation.helper_observation import observe_helper
from codex_session_gc.installation.process import ProcessLimits
from codex_session_gc.installation.provenance import (
    REPOSITORY,
    VERIFIER_OUTPUT_LIMIT,
    preflight_gh,
    verify_artifact,
)
from codex_session_gc.installation.read_budget import ReadBudget

if TYPE_CHECKING:
    from collections.abc import Callable

    from codex_session_gc.compatibility.store import ChannelToken
    from codex_session_gc.installation.activation import SupportContext
    from codex_session_gc.installation.download import Transport
    from codex_session_gc.installation.model import InstallLayout


@dataclass(frozen=True, slots=True)
class SupportIntakeRequest:
    """Caller-selected identities and trusted verifier for explicit intake."""

    layout: InstallLayout
    installation_id: UUID
    asset_id: int
    expected: ArtifactIdentity
    gc_source: SourceIdentity
    trusted_gh: Path
    network_seconds: float


async def intake_support(
    request: SupportIntakeRequest,
    transport: Transport,
) -> SupportIntakeReceipt:
    """Verify explicitly selected release bytes, then promote the same descriptor lease."""
    if (
        type(request.installation_id) is not UUID
        or type(request.asset_id) is not int
        or request.asset_id <= 0
        or type(request.expected) is not ArtifactIdentity
        or not 0 < request.expected.size <= MAX_RECORD_BYTES
        or type(request.gc_source) is not SourceIdentity
        or request.gc_source.ref != "refs/heads/main"
        or not request.trusted_gh.is_absolute()
    ):
        message = "Invalid explicit support intake identity."
        raise SupportStoreError(message)
    limits = ProcessLimits(request.network_seconds, VERIFIER_OUTPUT_LIMIT)
    with tempfile.TemporaryDirectory(prefix="gc-support-intake-") as temporary:
        directory = Path(temporary)
        await preflight_gh(request.trusted_gh, directory, limits)
        metadata = await fetch_metadata(
            transport,
            f"https://api.github.com/repos/{REPOSITORY}/releases/assets/{request.asset_id}",
            MANIFEST_MAX_BYTES,
            limits.seconds,
        )
        url = metadata.get("browser_download_url")
        if (
            metadata.get("id") != request.asset_id
            or type(metadata.get("id")) is not int
            or metadata.get("state") != "uploaded"
            or metadata.get("size") != request.expected.size
            or type(metadata.get("size")) is not int
            or metadata.get("digest") != f"sha256:{request.expected.sha256}"
            or not isinstance(url, str)
        ):
            message = "Support release asset metadata does not match its identity."
            raise SupportStoreError(message)
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "github.com"
            or not parsed.path.startswith(f"/{REPOSITORY}/releases/download/")
            or parsed.query
            or parsed.fragment
        ):
            message = "Support asset URL is outside the fixed repository."
            raise SupportStoreError(message)
        destination = directory / "support.json"
        deadline = asyncio.get_running_loop().time() + limits.seconds
        await download_asset(transport, url, request.expected, destination, deadline=deadline)
        lease = await verify_artifact(
            destination, request.expected, request.gc_source, trusted_gh=request.trusted_gh
        )
        with lease:
            return await _joined_worker(
                promote_support, request.layout, request.installation_id, lease, request.asset_id
            )


async def _joined_worker[T](function: Callable[..., T], *args: object) -> T:
    """Keep worker-owned descriptors alive until cancellation has joined the worker."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.shield(asyncio.gather(task, return_exceptions=True))
                except asyncio.CancelledError:
                    continue
        raise


async def read_catalog_assessment(
    verified: VerifiedCatalog,
    manifest_sha256: str,
    decision: CatalogDecision,
    transport: Transport,
    limits: CatalogLimits,
) -> CatalogAssessment:
    """Read and cross-bind one exact record authenticated by catalog membership."""
    if type(verified) is not VerifiedCatalog or type(decision) is not CatalogDecision:
        msg = "Authenticated catalog and exact decision are required."
        raise SupportStoreError(msg)
    entry = next(
        (item for item in verified.catalog.records if item.sha256 == decision.record_sha256), None
    )
    if entry is None or not 0 < entry.size <= MAX_RECORD_BYTES:
        msg = "Catalog record membership is unavailable."
        raise SupportStoreError(msg)
    url = (
        f"{RAW_BASE}/{verified.publication.source.commit}/compatibility/records/{entry.sha256}.json"
    )
    raw = await fetch_channel_bytes(transport, url, entry.size, limits)
    record = validate_assessment(verified.catalog, manifest_sha256, decision, raw)
    return CatalogAssessment(verified, manifest_sha256, decision, raw, record, _AUTH_TOKEN)


@dataclass(frozen=True, slots=True)
class CatalogCheck:
    """Frozen authenticated observation and its exact local CAS preconditions."""

    context: SupportContext
    verified: VerifiedCatalog
    lookup: CatalogLookup
    assessment: CatalogAssessment | None
    channel: ChannelObservation
    selection: SelectionObservation
    outcome: str


async def _join_channel_observation(
    context: SupportContext, verified: VerifiedCatalog, head: ChannelToken
) -> tuple[ChannelMutation, bool]:
    await asyncio.sleep(0)
    cancellation = threading.Event()
    task = asyncio.create_task(
        asyncio.to_thread(observe_catalog, context, verified, head, cancellation)
    )
    try:
        return await asyncio.shield(task), False
    except asyncio.CancelledError:
        cancellation.set()
        with CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.shield(asyncio.gather(task, return_exceptions=True))
                except asyncio.CancelledError:
                    continue
        if not task.cancelled() and task.exception() is None:
            result = task.result()
            if result.outcome in ("observed", "unchanged", "unknown"):
                return result, True
        raise


async def check_catalog(
    context: SupportContext,
    codex_version: str,
    trusted_gh: Path,
    transport: Transport,
    limits: CatalogLimits,
) -> CatalogCheck:
    """Authenticate and cache the current catalog without changing the support pin."""
    codex_version = _version(codex_version)
    budget = ReadBudget(HELPER_MAX_BYTES, time.monotonic() + 120)
    prior = await _joined_worker(read_channel, context, budget)
    selection = await _joined_worker(read_selection, context, budget)
    if prior.token is None:
        msg = "The saved channel observation is unavailable."
        raise SupportStoreError(msg)
    publication = await discover_catalog_publication(transport, limits)
    verified = await verify_catalog(publication, trusted_gh, transport, limits)
    lookup = resolve_version(verified.catalog, context.binding.manifest_sha256, codex_version)
    mutation, cancelled = await _join_channel_observation(context, verified, prior.token)
    if cancelled or mutation.outcome == "unknown":
        outcome = "unknown" if mutation.outcome == "unknown" else "observed"
        return CatalogCheck(
            context, verified, lookup, None, mutation.observation, selection, outcome
        )
    if mutation.outcome not in ("observed", "unchanged") or mutation.observation.token is None:
        msg = "Catalog observation could not be saved."
        raise SupportStoreError(msg)
    assessment = None
    if lookup.decision is not None:
        try:
            assessment = await read_catalog_assessment(
                verified, context.binding.manifest_sha256, lookup.decision, transport, limits
            )
        except asyncio.CancelledError, TimeoutError:
            return CatalogCheck(
                context, verified, lookup, None, mutation.observation, selection, "observed"
            )
    outcome = lookup.state.value
    if lookup.consumer is not None and lookup.consumer.catalog_client_version is None:
        outcome = "first_client_upgrade_required"
    return CatalogCheck(
        context, verified, lookup, assessment, mutation.observation, selection, outcome
    )


def _apply_catalog_update(
    context: SupportContext, check: CatalogCheck, helper: Path | None, cancellation: threading.Event
) -> str:
    if helper is None:
        helper = discover_helper().path
    if helper is None:
        msg = "Current helper observation is unavailable."
        raise SupportStoreError(msg)
    assessment = check.assessment
    head, pin = check.channel.token, check.selection.token
    if assessment is None or head is None or pin is None:
        msg = "A complete catalog decision and saved-state observations are required."
        raise SupportStoreError(msg)
    budget = ReadBudget(HELPER_MAX_BYTES, time.monotonic() + 120)
    with observe_helper(helper, budget) as observed:
        if observed.digest.hex() != assessment.record.execution.helper_sha256:
            msg = "Observed helper differs; update the full installation."
            raise SupportStoreError(msg)
        receipt = promote_catalog_assessment(context, assessment)
        if cancellation.is_set():
            return "cancelled"
        selection = ImportedSupport(
            context.layout, context.installation_id, receipt.artifact.sha256, receipt.context_sha256
        )
        guard = CatalogSelectionGuard(head, observed, budget)
        return save_selection(context, selection, pin, cancellation, catalog_guard=guard)


async def update_catalog(
    context: SupportContext,
    check: CatalogCheck,
    transport: Transport,
    limits: CatalogLimits,
    *,
    helper: Path | None = None,
) -> str:
    """Save the frozen assessed record under the captured channel and pin preconditions."""
    del transport
    limits.remaining()
    if (
        type(check) is not CatalogCheck
        or check.context != context
        or check.outcome != "supported"
        or check.assessment is None
        or check.assessment.decision.state is not DecisionState.SUPPORTED
    ):
        msg = "A supported frozen check for this installation is required."
        raise SupportStoreError(msg)
    await asyncio.sleep(0)
    cancellation = threading.Event()
    task = asyncio.create_task(
        asyncio.to_thread(_apply_catalog_update, context, check, helper, cancellation)
    )
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        cancellation.set()
        with CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.shield(asyncio.gather(task, return_exceptions=True))
                except asyncio.CancelledError:
                    continue
            await _joined_worker(read_selection, context)
        if not task.cancelled() and task.exception() is None:
            outcome = task.result()
            if outcome in ("selected", "unchanged", "unknown"):
                return outcome
        raise

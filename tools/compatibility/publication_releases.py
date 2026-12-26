# Copyright (c) 2026

"""Acquire and verify release assemblies for publication views."""

from __future__ import annotations

import asyncio
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.artifacts import SourceIdentity
from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation.discovery import Release, discover_release, fetch_metadata
from codex_session_gc.installation.download import HttpNotFoundError, download_asset
from codex_session_gc.installation.provenance import (
    SuppliedAssemblyVerification,
    verify_supplied_assembly,
)
from tools.compatibility.publication_assembly import (
    _environment,
    download_assembly_artifact,
    download_assembly_bundle,
    observe_assembly_run,
)
from tools.compatibility.publication_views import ReleasedAssembly, prove_assembly
from tools.compatibility.publication_visibility import (
    ArtifactObservation,
    ArtifactRequest,
    await_artifact,
)

if TYPE_CHECKING:
    from codex_session_gc.installation.download import Transport
    from tools.compatibility.publication_views import ProvenAssembly

_MAX_ASSEMBLY = 512 * 1024 * 1024
_API = "https://api.github.com/repos/YuriyKrasilnikov/codex-session-gc"


class PublicationReleaseError(ValueError):
    """A stable release or its assembly cannot be admitted for a public view."""


async def resolve_released_version(
    transport: Transport, version: str, limits: CatalogLimits
) -> Release | None:
    """Treat only 404 at the fixed release-by-tag lookup as unreleased."""
    if re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version) is None:
        msg = "Release version is invalid."
        raise PublicationReleaseError(msg)
    try:
        await fetch_metadata(
            transport, f"{_API}/releases/tags/v{version}", MANIFEST_MAX_BYTES, limits.remaining()
        )
    except HttpNotFoundError:
        return None
    return await discover_release(
        transport,
        f"v{version}",
        max_metadata_bytes=MANIFEST_MAX_BYTES,
        network_seconds=limits.remaining(),
    )


async def verify_released_assembly(  # noqa: PLR0913
    transport: Transport,
    release: Release,
    archive_path: Path,
    bundle_dir: Path,
    *,
    trusted_gh: Path,
    token: str,
    limits: CatalogLimits,
) -> ProvenAssembly:
    """Download, verify and retain the real released bundle's descriptor lease."""
    if not 0 < release.artifact.size <= _MAX_ASSEMBLY:
        msg = "Release assembly exceeds the publisher's bound."
        raise PublicationReleaseError(msg)
    await download_asset(
        transport, release.asset_url, release.artifact, archive_path, deadline=limits.deadline
    )
    actual, bundle_path, bundle_identity = await download_assembly_bundle(
        archive_path, bundle_dir, trusted_gh=trusted_gh, token=token, limits=limits
    )
    if actual != release.artifact:
        msg = "Downloaded release bytes differ from the fixed metadata identity."
        raise PublicationReleaseError(msg)
    lease = await verify_supplied_assembly(
        archive_path,
        bundle_path,
        SuppliedAssemblyVerification(actual, bundle_identity, release.source),
        trusted_gh=trusted_gh,
        seconds=limits.remaining(),
    )
    try:
        return prove_assembly(ReleasedAssembly(release, lease))
    except BaseException:
        lease.close()
        raise


async def verify_staged_assembly(  # noqa: PLR0913
    transport: Transport,
    *,
    run_id: int,
    run_attempt: int,
    source_commit: str,
    version: str,
    archive_dir: Path,
    bundle_dir: Path,
    trusted_gh: Path,
    token: str,
    limits: CatalogLimits,
) -> tuple[ProvenAssembly, ArtifactObservation]:
    """Admit a new consumer only through its exact qualified main-push run."""
    run = await observe_assembly_run(
        transport, limits, run_id=run_id, run_attempt=run_attempt, source_commit=source_commit
    )
    remaining = (run.evidence_deadline - datetime.now(UTC)).total_seconds()
    limits = CatalogLimits(min(limits.deadline, asyncio.get_running_loop().time() + remaining))
    # GitHub CLI can write state on a metadata query. The archive download
    # requires an empty destination even after repeated lookups.
    with tempfile.TemporaryDirectory(dir=archive_dir.parent) as directory:
        lookup = Path(directory)
        observed = await await_artifact(
            ArtifactRequest(run.run_id, run.artifact_name, run.source_commit),
            trusted_gh,
            lookup,
            _environment(lookup, token),
            limits,
        )
    observed = ArtifactObservation(
        observed.artifact_id, min(observed.expires_at, run.evidence_deadline)
    )
    limits = observed.bound(limits)
    archive = await download_assembly_artifact(
        run, archive_dir, version=version, trusted_gh=trusted_gh, token=token, limits=limits
    )
    actual, bundle_path, bundle_identity = await download_assembly_bundle(
        archive, bundle_dir, trusted_gh=trusted_gh, token=token, limits=limits
    )
    source = SourceIdentity(source_commit, "refs/heads/main")
    lease = await verify_supplied_assembly(
        archive,
        bundle_path,
        SuppliedAssemblyVerification(actual, bundle_identity, source, (run_id, run_attempt)),
        trusted_gh=trusted_gh,
        seconds=limits.remaining(),
    )
    try:
        # An empty asset URL is deliberately not a public-release observation.
        proof = prove_assembly(
            ReleasedAssembly(Release(f"v{version}", version, "", actual, source), lease)
        )
        limits.remaining()
    except BaseException:
        lease.close()
        raise
    else:
        return proof, observed

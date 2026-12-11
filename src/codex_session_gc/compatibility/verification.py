# Copyright (c) 2026

"""Authenticate a fixed catalog publication without installation side effects."""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.compatibility.catalog import parse_catalog
from codex_session_gc.compatibility.discovery import (
    _AUTH_TOKEN,
    PAGES_BASE,
    AuthenticatedCatalogAttempt,
    CatalogAttempt,
    CatalogLimits,
    CatalogPublication,
    VerifiedCatalog,
)
from codex_session_gc.compatibility.store import SupportStoreError
from codex_session_gc.installation.download import download_asset
from codex_session_gc.installation.process import ProcessLimits
from codex_session_gc.installation.provenance import (
    VERIFIER_OUTPUT_LIMIT,
    CatalogVerification,
    preflight_gh,
    verify_catalog_artifact,
)

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog
    from codex_session_gc.installation.download import Transport


async def _verify_catalog_bytes(
    publication: CatalogPublication | CatalogAttempt,
    trusted_gh: Path,
    transport: Transport,
    limits: CatalogLimits,
) -> tuple[bytes, Catalog]:
    async with asyncio.timeout_at(limits.deadline):
        with tempfile.TemporaryDirectory(prefix="gc-catalog-intake-") as temporary:
            directory = Path(temporary)
            await preflight_gh(
                trusted_gh,
                directory,
                ProcessLimits(limits.remaining(), VERIFIER_OUTPUT_LIMIT),
                require_bundle=True,
            )
            catalog_path = directory / "catalog.json"
            bundle_path = directory / "catalog.sigstore.json"
            catalog_url = f"{PAGES_BASE}snapshots/{publication.catalog.sha256}/catalog.json"
            bundle_url = (
                f"{PAGES_BASE}publications/{publication.run_id}/"
                f"{publication.run_attempt}/catalog.sigstore.json"
            )
            await download_asset(
                transport,
                catalog_url,
                publication.catalog,
                catalog_path,
                deadline=limits.deadline,
            )
            await download_asset(
                transport,
                bundle_url,
                publication.bundle,
                bundle_path,
                deadline=limits.deadline,
            )
            verification = CatalogVerification(
                publication.catalog,
                publication.bundle,
                publication.source,
                publication.run_id,
                publication.run_attempt,
            )
            lease = await verify_catalog_artifact(
                catalog_path,
                bundle_path,
                verification,
                trusted_gh=trusted_gh,
                seconds=limits.remaining(),
            )
            with lease:
                raw = lease.read(publication.catalog.size + 1)
                if (
                    len(raw) != publication.catalog.size
                    or hashlib.sha256(raw).hexdigest() != publication.catalog.sha256
                ):
                    msg = "Verified catalog bytes differ from their publication."
                    raise SupportStoreError(msg)
                parsed = parse_catalog(raw)
                lease.validate()
                return raw, parsed


async def verify_catalog(
    publication: CatalogPublication, trusted_gh: Path, transport: Transport, limits: CatalogLimits
) -> VerifiedCatalog:
    """Verify a completed-success catalog publication."""
    if type(publication) is not CatalogPublication:
        msg = "An exact successful catalog publication is required."
        raise SupportStoreError(msg)
    raw, parsed = await _verify_catalog_bytes(publication, trusted_gh, transport, limits)
    return VerifiedCatalog(publication, raw, parsed, _AUTH_TOKEN)


async def inspect_catalog_attempt(
    attempt: CatalogAttempt, trusted_gh: Path, transport: Transport, limits: CatalogLimits
) -> AuthenticatedCatalogAttempt:
    """Authenticate one exact attempt for publisher recovery without admitting it."""
    if type(attempt) is not CatalogAttempt:
        msg = "An exact catalog attempt is required."
        raise SupportStoreError(msg)
    raw, parsed = await _verify_catalog_bytes(attempt, trusted_gh, transport, limits)
    return AuthenticatedCatalogAttempt(attempt, raw, parsed, _AUTH_TOKEN)

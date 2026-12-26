# Copyright (c) 2026

"""Bounded readback of the exact static generation after Pages deployment."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import TYPE_CHECKING

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import parse_catalog, validate_record
from codex_session_gc.compatibility.discovery import RAW_BASE, CatalogLimits, fetch_channel_bytes
from codex_session_gc.installation.download import HttpNotFoundError
from codex_session_gc.installation.provenance import VERIFIER_OUTPUT_LIMIT
from tools.compatibility.publication_candidate import _read as read_input
from tools.compatibility.publication_overlap import inventory

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.compatibility.discovery import AuthenticatedCatalogAttempt
    from codex_session_gc.installation.download import Transport
    from tools.compatibility.publication_overlap import Generation

BASE = "https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/"


class ReadbackError(ValueError):
    """Deployed content did not match the complete prepared generation."""


def _digest(locator: dict[str, object]) -> str:
    raw = (json.dumps(locator, sort_keys=True, separators=(",", ":")) + "\n").encode()
    return hashlib.sha256(raw).hexdigest()


async def observe_mutable(
    transport: Transport, authenticated: AuthenticatedCatalogAttempt, limits: CatalogLimits
) -> dict[str, str]:
    """Recognize only exact observed view bytes and an authenticated failed pointer as skew."""
    observed = {}
    for path in ("badge.json", "index.html"):
        data = await fetch_channel_bytes(transport, BASE + path, MANIFEST_MAX_BYTES, limits)
        observed[path] = hashlib.sha256(data).hexdigest()
    attempt = authenticated.attempt
    if attempt.job_outcome == "failed":
        observed["current.json"] = _digest(
            {
                "locator_version": 1,
                "catalog": {"sha256": attempt.catalog.sha256, "size": attempt.catalog.size},
                "publication": {"run_id": attempt.run_id, "run_attempt": attempt.run_attempt},
                "bundle": {"sha256": attempt.bundle.sha256, "size": attempt.bundle.size},
            }
        )
    return observed


def _prior_locators(root: Path, retained: tuple[Generation, ...]) -> set[str]:
    prior = set()
    for entry in retained:
        locator: dict[str, object] = {
            "locator_version": 1,
            "catalog": {
                "sha256": entry.catalog,
                "size": len(read_input(root / entry.snapshot, MANIFEST_MAX_BYTES)),
            },
            "publication": {"run_id": entry.run_id, "run_attempt": entry.attempt},
            "bundle": {
                "sha256": entry.bundle,
                "size": len(read_input(root / entry.signature, VERIFIER_OUTPUT_LIMIT)),
            },
        }
        prior.add(_digest(locator))
    return prior


async def _check(
    transport: Transport,
    expected: dict[str, bytes],
    prior: dict[str, set[str]],
    limits: CatalogLimits,
) -> None:
    interval = 10
    pointer = "current.json"
    for path in [*expected, pointer]:
        bound = MANIFEST_MAX_BYTES if path in prior else len(expected[path])
        while True:
            try:
                received = await fetch_channel_bytes(transport, BASE + path, bound, limits)
            except HttpNotFoundError:
                pass
            else:
                if received == expected[path]:
                    break
                if hashlib.sha256(received).hexdigest() not in prior.get(path, set()):
                    msg = f"Deployed content differs from the prepared generation at {path}."
                    raise ReadbackError(msg)
            if limits.deadline - asyncio.get_running_loop().time() <= interval:
                msg = f"Pages did not converge at {path}. Inspect the live pointer before retrying."
                raise ReadbackError(msg)
            await asyncio.sleep(interval)


async def readback_generation(  # noqa: PLR0913
    transport: Transport,
    site: Path,
    *,
    catalog_sha256: str,
    run_id: int,
    run_attempt: int,
    deadline: float,
    retained: tuple[Generation, ...] = (),
    source: str | None = None,
    mutable: dict[str, str] | None = None,
) -> None:
    """Read each fixed object and check the locator again; no atomic CDN claim is made."""
    if (
        re.fullmatch(r"[0-9a-f]{64}", catalog_sha256) is None
        or type(run_id) is not int
        or run_id <= 0
        or type(run_attempt) is not int
        or run_attempt <= 0
    ):
        msg = "Invalid publication identity."
        raise ReadbackError(msg)
    root = site / "compatibility"
    paths = (
        "current.json",
        f"snapshots/{catalog_sha256}/catalog.json",
        f"publications/{run_id}/{run_attempt}/catalog.sigstore.json",
        "badge.json",
        "index.html",
    )
    expected = {}
    for path in (*paths, *inventory(list(retained))):
        maximum = (
            VERIFIER_OUTPUT_LIMIT if path.endswith("catalog.sigstore.json") else MANIFEST_MAX_BYTES
        )
        expected[path] = read_input(root / path, maximum)
    raw = expected[paths[1]]
    if hashlib.sha256(raw).hexdigest() != catalog_sha256:
        msg = "Prepared catalog identity differs."
        raise ReadbackError(msg)
    limits = CatalogLimits(deadline)
    if source is not None:
        for digest, commit in {
            (catalog_sha256, source),
            *((entry.catalog, entry.source) for entry in retained),
        }:
            catalog = parse_catalog(expected[f"snapshots/{digest}/catalog.json"])
            for record in catalog.records:
                url = f"{RAW_BASE}/{commit}/compatibility/records/{record.sha256}.json"
                data = await fetch_channel_bytes(transport, url, record.size, limits)
                validate_record(catalog, record.sha256, data)
    prior = {
        "current.json": _prior_locators(root, retained),
        "badge.json": {entry.badge for entry in retained if entry.badge},
        "index.html": {entry.page for entry in retained if entry.page},
    }
    for path, digest in (mutable or {}).items():
        if path not in ("current.json", "badge.json", "index.html"):
            msg = "Immutable objects cannot be accepted as cache skew."
            raise ReadbackError(msg)
        prior.setdefault(path, set()).add(digest)
    await _check(transport, expected, prior, limits)

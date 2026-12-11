# Copyright (c) 2026

"""Bounded readback of the exact static generation after Pages deployment."""

from __future__ import annotations

import asyncio
import hashlib
import re
from typing import TYPE_CHECKING

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.installation.provenance import VERIFIER_OUTPUT_LIMIT
from tools.compatibility.publication_candidate import _read as read_input

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.installation.download import Transport

BASE = "https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/"


class ReadbackError(ValueError):
    """Deployed content did not match the complete prepared generation."""


async def _read(transport: Transport, path: str, expected: bytes, deadline: float) -> None:
    received = bytearray()

    def collect(block: bytes) -> None:
        received.extend(block)
        if len(received) > len(expected):
            msg = "Deployed content exceeded its expected length."
            raise ReadbackError(msg)

    async with asyncio.timeout_at(deadline):
        await transport.get(BASE + path, limit=len(expected), deadline=deadline, sink=collect)
    if bytes(received) != expected:
        msg = "Deployed content differs from the prepared generation."
        raise ReadbackError(msg)


async def readback_generation(  # noqa: PLR0913
    transport: Transport,
    site: Path,
    *,
    catalog_sha256: str,
    run_id: int,
    run_attempt: int,
    deadline: float,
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
    expected = []
    for path in paths:
        file = root / path
        maximum = (
            VERIFIER_OUTPUT_LIMIT if path.endswith("catalog.sigstore.json") else MANIFEST_MAX_BYTES
        )
        expected.append(read_input(file, maximum))
    if hashlib.sha256(expected[1]).hexdigest() != catalog_sha256:
        msg = "Prepared catalog identity differs."
        raise ReadbackError(msg)
    for path, content in zip(paths, expected, strict=True):
        await _read(transport, path, content, deadline)
    await _read(transport, paths[0], expected[0], deadline)

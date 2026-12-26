# Copyright (c) 2026

"""Wait only for absence of a specific workflow artifact at its fixed run."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from codex_session_gc.compatibility.discovery import CatalogLimits, _unique
from codex_session_gc.installation.process import ProcessLimits, run_owned
from codex_session_gc.installation.provenance import REPOSITORY, VERIFIER_OUTPUT_LIMIT

if TYPE_CHECKING:
    from pathlib import Path


class ArtifactEvidenceError(ValueError):
    """The selected artifact is expired, inconsistent or ambiguous."""


class ArtifactPendingError(ValueError):
    """The bounded listing did not yet include the selected artifact."""


@dataclass(frozen=True, slots=True)
class ArtifactRequest:
    """An exact workflow identity, including the attempt in the artifact name."""

    run_id: int
    name: str
    source: str
    artifact_id: int | None = None
    retention_days: int = 3


@dataclass(frozen=True, slots=True)
class ArtifactObservation:
    """Bind a unique Actions artifact to its earliest known expiration."""

    artifact_id: int
    expires_at: datetime

    def bound(self, limits: CatalogLimits) -> CatalogLimits:
        """Never let a later observation extend a prior deadline."""
        if self.expires_at.tzinfo is None or self.expires_at <= datetime.now(UTC):
            msg = "Assembly evidence expired. Obtain a new qualified build and attestation."
            raise ArtifactEvidenceError(msg)
        remaining = (self.expires_at - datetime.now(UTC)).total_seconds()
        return CatalogLimits(min(limits.deadline, asyncio.get_running_loop().time() + remaining))


def _expiry(entry: dict[str, object], request: ArtifactRequest) -> datetime:
    created = entry.get("created_at")
    expires = entry.get("expires_at")
    if not isinstance(created, str) or not isinstance(expires, str):
        msg = "The artifact lifetime is missing."
        raise ArtifactEvidenceError(msg)
    start = datetime.fromisoformat(created)
    end = datetime.fromisoformat(expires)
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        msg = "The artifact lifetime is invalid."
        raise ArtifactEvidenceError(msg)
    deadline = min(end, start + timedelta(days=request.retention_days))
    if entry.get("expired") is not False or deadline <= datetime.now(UTC):
        msg = (
            f"{request.name} expired. Obtain a fresh qualified assembly "
            "and attestation or upload a fresh Pages generation."
        )
        raise ArtifactEvidenceError(msg)
    return deadline


def _artifact(raw: bytes, request: ArtifactRequest) -> ArtifactObservation | None:
    response = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(response, dict):
        msg = "Artifact metadata is malformed."
        raise ArtifactEvidenceError(msg)
    entries = response.get("artifacts")
    count = response.get("total_count")
    if (
        not isinstance(entries, list)
        or type(count) is not int
        or count != len(entries)
        or count > 1
    ):
        msg = "Artifact enumeration is incomplete or ambiguous."
        raise ArtifactEvidenceError(msg)
    if not entries:
        return None
    entry = entries[0]
    run = entry.get("workflow_run") if isinstance(entry, dict) else None
    if (
        not isinstance(entry, dict)
        or not isinstance(run, dict)
        or type(run.get("id")) is not int
        or run.get("id") != request.run_id
        or run.get("head_sha") != request.source
        or run.get("head_branch") != "main"
        or entry.get("name") != request.name
        or type(entry.get("id")) is not int
        or entry["id"] <= 0
        or (request.artifact_id is not None and entry["id"] != request.artifact_id)
    ):
        msg = "Artifact identity differs from the selected run or upload."
        raise ArtifactEvidenceError(msg)
    return ArtifactObservation(entry["id"], _expiry(entry, request))


async def await_artifact(
    request: ArtifactRequest,
    gh: Path,
    cwd: Path,
    environment: dict[str, str],
    limits: CatalogLimits,
) -> ArtifactObservation:
    """Bound absence retries and report the actual artifact expiry."""
    if re.fullmatch(r"[a-z0-9-]+", request.name) is None:
        msg = "Unexpected workflow artifact name."
        raise ArtifactEvidenceError(msg)
    endpoint = f"repos/{REPOSITORY}/actions/runs/{request.run_id}/artifacts?name={request.name}"
    loop = asyncio.get_running_loop()
    deadline = min(limits.deadline, loop.time() + 180)
    while (remaining := deadline - loop.time()) > 0:
        raw = await run_owned(
            [str(gh), "api", endpoint],
            cwd=cwd,
            environment=environment,
            limits=ProcessLimits(remaining, VERIFIER_OUTPUT_LIMIT),
        )
        observed = _artifact(raw, request)
        if observed is not None:
            return observed
        await asyncio.sleep(min(10, max(0, deadline - loop.time())))
    msg = (
        f"{request.name} is still missing. Check the exact run and attempt before retrying. "
        "Replace lost or expired assembly evidence with a new qualified build and attestation."
    )
    raise ArtifactPendingError(msg)

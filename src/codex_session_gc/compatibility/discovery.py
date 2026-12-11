# Copyright (c) 2026
"""Resolve one exact public compatibility-channel publication."""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, NoReturn

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.installation.provenance import REPOSITORY, VERIFIER_OUTPUT_LIMIT

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog, CatalogDecision
    from codex_session_gc.compatibility.record import SupportRecord
    from codex_session_gc.installation.download import Transport

PAGES_BASE = "https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/"
API_BASE = f"https://api.github.com/repos/{REPOSITORY}"
RAW_BASE = f"https://raw.githubusercontent.com/{REPOSITORY}"
_REPOSITORY_ID = 1432041493
_OWNER_ID = 30294585
_WORKFLOW = ".github/workflows/compatibility.yml"
_PUBLICATION_JOB = "Publish compatibility"
_AUTH_TOKEN = object()
_PUBLICATION_TOKEN = object()
_ATTEMPT_TOKEN = object()
_JOB_LIMIT = 100


class PublicationUnavailableError(Exception):
    """A publication is pending, unavailable, malformed, or incomplete."""

    def __init__(self, reason: str, detail: str) -> None:
        """Preserve the distinction between pending and unavailable evidence."""
        self.reason = reason
        super().__init__(detail)


def _fail(detail: str, *, reason: str = "unavailable") -> NoReturn:
    raise PublicationUnavailableError(reason, detail)


@dataclass(frozen=True, slots=True)
class CatalogLimits:
    """One absolute monotonic deadline for discovery and acquisition."""

    deadline: float

    def __post_init__(self) -> None:
        """Reject invalid deadlines without assuming they have not expired."""
        if type(self.deadline) not in (int, float) or not math.isfinite(self.deadline):
            msg = "Catalog deadline must be finite."
            raise ValueError(msg)

    def remaining(self) -> float:
        """Return the remaining acquisition time or refuse an expired deadline."""
        value = self.deadline - asyncio.get_running_loop().time()
        if value <= 0:
            raise TimeoutError
        return value


class PublicationJobOutcome(StrEnum):
    """Observed readback job result for one exact attempt."""

    SUCCESS = "success"
    FAILED = "failed"
    PENDING = "publication_pending"


@dataclass(frozen=True, slots=True)
class CatalogPublication:
    """Frozen locator identities and independently observed run source."""

    run_id: int
    run_attempt: int
    job_id: int
    source: SourceIdentity
    catalog: ArtifactIdentity
    bundle: ArtifactIdentity
    observed_at: str
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Require the completed publication gate."""
        if self._token is not _PUBLICATION_TOKEN:
            msg = "Catalog publication requires observed successful readback."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class CatalogAttempt:
    """Exact publication attempt without asserting its job succeeded."""

    run_id: int
    run_attempt: int
    job_id: int
    source: SourceIdentity
    catalog: ArtifactIdentity
    bundle: ArtifactIdentity
    observed_at: str
    job_outcome: PublicationJobOutcome
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Require an observed run and exact job."""
        if self._token is not _ATTEMPT_TOKEN:
            msg = "Catalog attempt requires observed run and job metadata."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class AuthenticatedCatalogAttempt:
    """Signed attempt evidence for publisher recovery, without publication admission."""

    attempt: CatalogAttempt
    raw: bytes
    catalog: Catalog
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Require authenticated attempt construction."""
        if self._token is not _AUTH_TOKEN:
            msg = "Authenticated attempts require verified evidence."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class VerifiedCatalog:
    """Catalog bytes authenticated as the subject of one publication."""

    publication: CatalogPublication
    raw: bytes
    catalog: Catalog
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Only the verifier may construct authenticated catalog evidence."""
        if self._token is not _AUTH_TOKEN:
            msg = "Authenticated catalogs require verified publication evidence."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class CatalogAssessment:
    """Exact record bytes authenticated by membership in a verified catalog."""

    verified_catalog: VerifiedCatalog
    manifest_sha256: str
    decision: CatalogDecision
    raw: bytes
    record: SupportRecord
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Only validated catalog membership may construct an assessment."""
        if self._token is not _AUTH_TOKEN:
            msg = "Catalog assessments require authenticated membership."
            raise ValueError(msg)


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            _fail("Publication metadata contains duplicate keys.")
        result[key] = value
    return result


async def fetch_channel_bytes(
    transport: Transport, url: str, limit: int, limits: CatalogLimits
) -> bytes:
    """Read bounded bytes from a caller-derived fixed channel URL."""
    limits.remaining()
    data = bytearray()

    def collect(block: bytes) -> None:
        data.extend(block)
        if len(data) > limit:
            _fail("Publication response exceeds its byte bound.")

    async with asyncio.timeout_at(limits.deadline):
        await transport.get(url, limit=limit, deadline=limits.deadline, sink=collect)
    return bytes(data)


async def _object(transport: Transport, url: str, limits: CatalogLimits) -> dict[str, object]:
    raw = await fetch_channel_bytes(transport, url, MANIFEST_MAX_BYTES, limits)
    try:
        result = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, UnicodeError, RecursionError) as error:
        msg = "Publication metadata is invalid JSON."
        reason = "unavailable"
        raise PublicationUnavailableError(reason, msg) from error
    if not isinstance(result, dict):
        _fail("Publication metadata must be an object.")
    return result


def _identity(value: object, limit: int) -> ArtifactIdentity:
    if not isinstance(value, dict) or set(value) != {"sha256", "size"}:
        _fail("Publication artifact identity is malformed.")
    digest, size = value["sha256"], value["size"]
    if (
        not isinstance(digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        or type(size) is not int
        or not 0 < size <= limit
    ):
        _fail("Publication artifact identity is outside its bound.")
    return ArtifactIdentity(digest, size)


def _run_source(run: dict[str, object], run_id: int, attempt: int) -> SourceIdentity:
    repository = run.get("repository")
    owner = repository.get("owner") if isinstance(repository, dict) else None
    commit = run.get("head_sha")
    if (
        type(run.get("id")) is not int
        or run.get("id") != run_id
        or type(run.get("run_attempt")) is not int
        or run.get("run_attempt") != attempt
        or not isinstance(repository, dict)
        or type(repository.get("id")) is not int
        or repository.get("id") != _REPOSITORY_ID
        or repository.get("full_name") != REPOSITORY
        or not isinstance(owner, dict)
        or type(owner.get("id")) is not int
        or owner.get("id") != _OWNER_ID
        or run.get("path") not in (_WORKFLOW, f"{_WORKFLOW}@main")
        or run.get("head_branch") != "main"
        or run.get("event") not in ("push", "workflow_dispatch")
        or not isinstance(commit, str)
        or re.fullmatch(r"[0-9a-f]{40}", commit) is None
    ):
        _fail("Publication run does not match the fixed repository and workflow.")
    return SourceIdentity(commit, "refs/heads/main")


def _job(jobs: dict[str, object], run_id: int, attempt: int) -> tuple[int, PublicationJobOutcome]:
    entries = jobs.get("jobs")
    total = jobs.get("total_count")
    if (
        not isinstance(entries, list)
        or type(total) is not int
        or total != len(entries)
        or total > _JOB_LIMIT
    ):
        _fail("Publication job enumeration is incomplete.")
    matches = [
        entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("name") == _PUBLICATION_JOB
    ]
    if len(matches) != 1:
        _fail("Publication job is unavailable or ambiguous.")
    job = matches[0]
    identifier = job.get("id")
    if (
        type(identifier) is not int
        or identifier <= 0
        or type(job.get("run_id")) is not int
        or job.get("run_id") != run_id
        or (
            "run_attempt" in job
            and (type(job["run_attempt"]) is not int or job["run_attempt"] != attempt)
        )
    ):
        _fail("Publication job identity is malformed.")
    status = job.get("status")
    if status in ("queued", "in_progress", "waiting", "pending", "requested"):
        return identifier, PublicationJobOutcome.PENDING
    if status != "completed":
        _fail("Publication job status is unavailable.")
    conclusion = job.get("conclusion")
    if conclusion == "success":
        return identifier, PublicationJobOutcome.SUCCESS
    if isinstance(conclusion, str) and conclusion in ("failure", "cancelled", "timed_out"):
        return identifier, PublicationJobOutcome.FAILED
    _fail("Publication job conclusion is unavailable.")


async def discover_catalog_attempt(transport: Transport, limits: CatalogLimits) -> CatalogAttempt:
    """Resolve the current fixed locator and preserve its exact job outcome."""
    locator = await _object(transport, PAGES_BASE + "current.json", limits)
    if (
        set(locator) != {"locator_version", "catalog", "publication", "bundle"}
        or type(locator["locator_version"]) is not int
        or locator["locator_version"] != 1
    ):
        _fail("Publication locator is malformed.")
    catalog = _identity(locator["catalog"], MANIFEST_MAX_BYTES)
    bundle = _identity(locator["bundle"], VERIFIER_OUTPUT_LIMIT)
    publication = locator["publication"]
    if not isinstance(publication, dict) or set(publication) != {"run_id", "run_attempt"}:
        _fail("Publication run identity is malformed.")
    run_id, attempt = publication["run_id"], publication["run_attempt"]
    if type(run_id) is not int or run_id <= 0 or type(attempt) is not int or attempt <= 0:
        _fail("Publication run identity is malformed.")
    endpoint = f"{API_BASE}/actions/runs/{run_id}/attempts/{attempt}"
    run = await _object(transport, endpoint, limits)
    source = _run_source(run, run_id, attempt)
    jobs = await _object(transport, endpoint + "/jobs?per_page=100&page=1", limits)
    job_id, outcome = _job(jobs, run_id, attempt)
    return CatalogAttempt(
        run_id=run_id,
        run_attempt=attempt,
        job_id=job_id,
        source=source,
        catalog=catalog,
        bundle=bundle,
        observed_at=datetime.now(UTC).isoformat(),
        job_outcome=outcome,
        _token=_ATTEMPT_TOKEN,
    )


async def discover_catalog_publication(
    transport: Transport, limits: CatalogLimits
) -> CatalogPublication:
    """Admit only a completed successful publication after readback."""
    attempt = await discover_catalog_attempt(transport, limits)
    if attempt.job_outcome == "publication_pending":
        _fail("Publication readback has not completed.", reason="publication_pending")
    if attempt.job_outcome != "success":
        _fail("Publication readback did not succeed.")
    return CatalogPublication(
        run_id=attempt.run_id,
        run_attempt=attempt.run_attempt,
        job_id=attempt.job_id,
        source=attempt.source,
        catalog=attempt.catalog,
        bundle=attempt.bundle,
        observed_at=attempt.observed_at,
        _token=_PUBLICATION_TOKEN,
    )

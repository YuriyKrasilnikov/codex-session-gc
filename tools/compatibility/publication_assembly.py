# Copyright (c) 2026

"""Check the exact assembly workflow run used for a new consumer."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from codex_session_gc.artifacts import ArtifactIdentity
from codex_session_gc.compatibility.discovery import API_BASE, _object
from codex_session_gc.installation.process import ProcessLimits, StorageBudget, run_owned
from codex_session_gc.installation.provenance import (
    PREDICATE_TYPE,
    REPOSITORY,
    VERIFIER_OUTPUT_LIMIT,
)
from tools.compatibility.publication_candidate import _identity, _read

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.compatibility.discovery import CatalogLimits
    from codex_session_gc.installation.download import Transport

_MAX_ARCHIVE = 512 * 1024 * 1024
_RUN_TOKEN = object()
_REPOSITORY_ID = 1432041493
_OWNER_ID = 30294585
_PATH = ".github/workflows/artifacts.yml"
_JOB_BOUND = 100
_JOB_NAMES = frozenset(
    {"Qualified native and installed artifacts", "Attest qualified assembly (bundle)"}
)


class AssemblyRunError(ValueError):
    """The chosen run is not a completed qualified assembly at the expected source."""


@dataclass(frozen=True, slots=True)
class AssemblyRun:
    """Exact run identity observed from the fixed GitHub repository."""

    run_id: int
    run_attempt: int
    source_commit: str
    evidence_deadline: datetime
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Require exact observed run metadata."""
        if self._token is not _RUN_TOKEN:
            msg = "Assembly run requires observed GitHub metadata."
            raise AssemblyRunError(msg)

    @property
    def artifact_name(self) -> str:
        """Return the workflow's exact same-run assembly artifact name."""
        return f"matched-artifacts-{self.run_id}-{self.run_attempt}"


async def observe_assembly_run(
    transport: Transport,
    limits: CatalogLimits,
    *,
    run_id: int,
    run_attempt: int,
    source_commit: str,
) -> AssemblyRun:
    """Require the specific main push and its two required successful jobs."""
    if (
        type(run_id) is not int
        or run_id <= 0
        or type(run_attempt) is not int
        or run_attempt <= 0
        or re.fullmatch(r"[0-9a-f]{40}", source_commit) is None
    ):
        msg = "Assembly run input is invalid."
        raise AssemblyRunError(msg)
    base = f"{API_BASE}/actions/runs/{run_id}/attempts/{run_attempt}"
    run = await _object(transport, base, limits)
    repository = run.get("repository")
    owner = repository.get("owner") if isinstance(repository, dict) else None
    if (
        type(run.get("id")) is not int
        or type(run.get("run_attempt")) is not int
        or run.get("id") != run_id
        or run.get("run_attempt") != run_attempt
        or run.get("head_sha") != source_commit
        or run.get("head_branch") != "main"
        or run.get("event") != "push"
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
        or run.get("path") not in (_PATH, _PATH + "@main")
        or not isinstance(repository, dict)
        or repository.get("id") != _REPOSITORY_ID
        or not isinstance(owner, dict)
        or owner.get("id") != _OWNER_ID
    ):
        msg = "Assembly run identity or outcome differs."
        raise AssemblyRunError(msg)
    result = await _object(transport, f"{base}/jobs?per_page=100", limits)
    jobs, total = result.get("jobs"), result.get("total_count")
    if (
        not isinstance(jobs, list)
        or type(total) is not int
        or total != len(jobs)
        or total > _JOB_BOUND
    ):
        msg = "Assembly job enumeration is incomplete."
        raise AssemblyRunError(msg)
    for name in _JOB_NAMES:
        matching = [job for job in jobs if isinstance(job, dict) and job.get("name") == name]
        if len(matching) != 1:
            msg = "A required assembly job is missing or ambiguous."
            raise AssemblyRunError(msg)
        job = matching[0]
        if (
            type(job.get("run_id")) is not int
            or job.get("run_id") != run_id
            or (
                "run_attempt" in job
                and (type(job["run_attempt"]) is not int or job["run_attempt"] != run_attempt)
            )
            or job.get("head_sha") != source_commit
            or job.get("status") != "completed"
            or job.get("conclusion") != "success"
        ):
            msg = "A required assembly job did not succeed for the selected source."
            raise AssemblyRunError(msg)
    started = run.get("run_started_at")
    if not isinstance(started, str) or datetime.fromisoformat(started).tzinfo is None:
        msg = "Assembly attempt start time is unavailable."
        raise AssemblyRunError(msg)
    deadline = datetime.fromisoformat(started) + timedelta(days=3)
    if deadline <= datetime.now(UTC):
        msg = "The three-day evidence window expired. Qualify and attest a fresh assembly."
        raise AssemblyRunError(msg)
    return AssemblyRun(run_id, run_attempt, source_commit, deadline, _RUN_TOKEN)


def _owned_directory(destination: Path, trusted_gh: Path, token: str) -> None:
    if (
        not destination.is_absolute()
        or destination.is_symlink()
        or not destination.is_dir()
        or any(destination.iterdir())
        or not trusted_gh.is_absolute()
        or not token
        or "\n" in token
        or "\r" in token
    ):
        msg = "Assembly acquisition input is invalid."
        raise AssemblyRunError(msg)


def _environment(destination: Path, token: str) -> dict[str, str]:
    environment = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(destination),
        "GH_TOKEN": token,
        "GH_PROMPT_DISABLED": "1",
    }
    for key in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        if key in os.environ:
            environment[key] = os.environ[key]
    return environment


def _archive_identity(archive: Path) -> ArtifactIdentity:
    if not archive.is_absolute():
        msg = "Assembly archive path is invalid."
        raise AssemblyRunError(msg)
    descriptor = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= _MAX_ARCHIVE:
            msg = "Assembly archive is outside its bound."
            raise AssemblyRunError(msg)
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        after = os.fstat(source.fileno())
    if _identity(before) != _identity(after):
        msg = "Assembly archive changed during observation."
        raise AssemblyRunError(msg)
    return ArtifactIdentity(digest, before.st_size)


async def download_assembly_artifact(  # noqa: PLR0913
    run: AssemblyRun,
    destination: Path,
    *,
    version: str,
    trusted_gh: Path,
    token: str,
    limits: CatalogLimits,
) -> Path:
    """Use standard gh to obtain the named run artifact into an empty owned directory."""
    _owned_directory(destination, trusted_gh, token)
    if (
        type(run) is not AssemblyRun
        or re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version) is None
    ):
        msg = "Assembly run or version is invalid."
        raise AssemblyRunError(msg)
    storage = StorageBudget.capture(destination, 1024 * 1024 * 1024, 0)
    await run_owned(
        [
            str(trusted_gh),
            "run",
            "download",
            str(run.run_id),
            "--repo",
            REPOSITORY,
            "--name",
            run.artifact_name,
            "--dir",
            str(destination),
        ],
        cwd=destination,
        environment=_environment(destination, token),
        limits=ProcessLimits(limits.remaining(), 1024 * 1024, storage),
    )
    archive = destination / f"codex-session-gc-{version}-linux-x86_64.tar.gz"
    _archive_identity(archive)
    return archive


async def download_assembly_bundle(
    artifact: Path,
    destination: Path,
    *,
    trusted_gh: Path,
    token: str,
    limits: CatalogLimits,
) -> tuple[ArtifactIdentity, Path, ArtifactIdentity]:
    """Download attestations with gh; return only exact observed bounded identities."""
    _owned_directory(destination, trusted_gh, token)
    identity = _archive_identity(artifact)
    storage = StorageBudget.capture(destination, 16 * 1024 * 1024, 0)
    await run_owned(
        [
            str(trusted_gh),
            "attestation",
            "download",
            str(artifact),
            "--repo",
            REPOSITORY,
            "--predicate-type",
            PREDICATE_TYPE,
            "--limit",
            "100",
        ],
        cwd=destination,
        environment=_environment(destination, token),
        limits=ProcessLimits(limits.remaining(), 1024 * 1024, storage),
    )
    bundle = destination / f"sha256:{identity.sha256}.jsonl"
    raw = _read(bundle, VERIFIER_OUTPUT_LIMIT)
    return identity, bundle, ArtifactIdentity(hashlib.sha256(raw).hexdigest(), len(raw))

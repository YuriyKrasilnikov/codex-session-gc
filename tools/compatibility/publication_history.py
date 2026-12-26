# Copyright (c) 2026

"""Resolve the latest successful publisher source via fixed GitHub endpoints."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, NoReturn, TypeGuard

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import parse_catalog, validate_observed_transition
from codex_session_gc.compatibility.discovery import (
    API_BASE,
    RAW_BASE,
    _object,
    fetch_channel_bytes,
)

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog
    from codex_session_gc.compatibility.discovery import CatalogLimits
    from codex_session_gc.installation.download import Transport

_REPOSITORY_ID = 1432041493
_OWNER_ID = 30294585
_WORKFLOW = ".github/workflows/compatibility.yml"
_JOB = "Publish compatibility"
_JOB_BOUND = 100


class PublisherHistoryError(ValueError):
    """The fixed workflow history cannot establish a successful source."""


@dataclass(frozen=True, slots=True)
class SuccessfulPublication:
    """One catalog read from a fixed successful workflow run source."""

    run_id: int
    run_attempt: int
    source_commit: str
    catalog: Catalog
    completed: datetime


def _fail(message: str) -> NoReturn:
    raise PublisherHistoryError(message)


def _positive(value: object) -> TypeGuard[int]:
    return type(value) is int and value > 0


async def _event_success(
    transport: Transport, limits: CatalogLimits, event: str
) -> SuccessfulPublication | None:
    url = (
        f"{API_BASE}/actions/workflows/compatibility.yml/runs?branch=main&event={event}"
        "&status=success&per_page=1"
    )
    response = await _object(transport, url, limits)
    runs = response.get("workflow_runs")
    if not isinstance(runs, list) or len(runs) > 1:
        _fail("Publisher workflow history is malformed.")
    if not runs:
        return None
    run = runs[0]
    if not isinstance(run, dict):
        _fail("Publisher run is malformed.")
    run_id, attempt, source = run.get("id"), run.get("run_attempt"), run.get("head_sha")
    repo = run.get("repository")
    owner = repo.get("owner") if isinstance(repo, dict) else None
    if (
        not _positive(run_id)
        or not _positive(attempt)
        or not isinstance(source, str)
        or re.fullmatch(r"[0-9a-f]{40}", source) is None
        or not isinstance(repo, dict)
        or repo.get("id") != _REPOSITORY_ID
        or not isinstance(owner, dict)
        or owner.get("id") != _OWNER_ID
        or run.get("path") not in (_WORKFLOW, _WORKFLOW + "@main")
        or run.get("head_branch") != "main"
        or run.get("event") != event
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
    ):
        _fail("Publisher run identity differs.")
    jobs_url = f"{API_BASE}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page={_JOB_BOUND}"
    result = await _object(transport, jobs_url, limits)
    jobs, total = result.get("jobs"), result.get("total_count")
    if (
        not isinstance(jobs, list)
        or type(total) is not int
        or total != len(jobs)
        or total > _JOB_BOUND
    ):
        _fail("Publisher job enumeration is incomplete.")
    matches = [job for job in jobs if isinstance(job, dict) and job.get("name") == _JOB]
    if len(matches) != 1:
        _fail("Publisher job is absent or ambiguous.")
    job = matches[0]
    if (
        not _positive(job.get("run_id"))
        or job.get("run_id") != run_id
        or (
            "run_attempt" in job
            and (not _positive(job["run_attempt"]) or job["run_attempt"] != attempt)
        )
        or job.get("head_sha") != source
        or not _positive(job.get("id"))
        or job.get("status") != "completed"
        or job.get("conclusion") != "success"
    ):
        _fail("Publisher job did not complete successfully for this source.")
    completed = job.get("completed_at")
    if not isinstance(completed, str) or datetime.fromisoformat(completed).tzinfo is None:
        _fail("Publisher job completion time is unavailable.")
    raw = await fetch_channel_bytes(
        transport, f"{RAW_BASE}/{source}/compatibility/catalog.json", MANIFEST_MAX_BYTES, limits
    )
    return SuccessfulPublication(
        run_id, attempt, source, parse_catalog(raw), datetime.fromisoformat(completed)
    )


async def latest_success(
    transport: Transport, limits: CatalogLimits
) -> SuccessfulPublication | None:
    """Resolve both supported event streams; no prior result is not proof of genesis."""
    push, dispatch = await asyncio.gather(
        _event_success(transport, limits, "push"),
        _event_success(transport, limits, "workflow_dispatch"),
    )
    if push is None:
        return dispatch
    if dispatch is None:
        return push
    older, newer = sorted(
        (push, dispatch), key=lambda item: (item.catalog.revision, item.completed, item.run_id)
    )
    validate_observed_transition(older.catalog, newer.catalog)
    return newer

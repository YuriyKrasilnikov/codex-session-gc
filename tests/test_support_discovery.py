# Copyright (c) 2026
"""Exact publication discovery uses only the fixed locator and run attempt."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import (
    API_BASE,
    PAGES_BASE,
    CatalogLimits,
    PublicationJobOutcome,
    PublicationUnavailableError,
    discover_catalog_attempt,
    discover_catalog_publication,
)
from codex_session_gc.installation import download
from codex_session_gc.installation.download import (
    DownloadError,
    HttpNotFoundError,
    HttpsTransport,
    _target,
)
from codex_session_gc.installation.provenance import REPOSITORY

if TYPE_CHECKING:
    from collections.abc import Callable


class Transport:
    """Serve bounded fixed publication metadata without network access."""

    def __init__(self, responses: dict[str, bytes]) -> None:
        """Keep exact fixture responses and requested paths."""
        self.responses = responses
        self.urls: list[str] = []

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        """Return one bounded fixture response."""
        self.urls.append(url)
        raw = self.responses[url]
        if len(raw) > limit or deadline <= asyncio.get_running_loop().time():
            pytest.fail("Fixture response exceeded its bounds")
        sink(raw)


def _responses(
    *, status: str = "completed", conclusion: str | None = "success"
) -> dict[str, bytes]:
    artifact = {"sha256": hashlib.sha256(b"data").hexdigest(), "size": 4}
    locator = {
        "locator_version": 1,
        "catalog": artifact,
        "bundle": artifact,
        "publication": {"run_id": 51, "run_attempt": 2},
    }
    run = {
        "id": 51,
        "run_attempt": 2,
        "repository": {"id": 1432041493, "full_name": REPOSITORY, "owner": {"id": 30294585}},
        "path": ".github/workflows/compatibility.yml",
        "head_branch": "main",
        "event": "push",
        "head_sha": "a" * 40,
    }
    jobs = {
        "total_count": 1,
        "jobs": [
            {
                "id": 71,
                "run_id": 51,
                "run_attempt": 2,
                "name": "Publish compatibility",
                "status": status,
                "conclusion": conclusion,
            }
        ],
    }
    endpoint = f"{API_BASE}/actions/runs/51/attempts/2"
    return {
        PAGES_BASE + "current.json": json.dumps(locator).encode(),
        endpoint: json.dumps(run).encode(),
        endpoint + "/jobs?per_page=100&page=1": json.dumps(jobs).encode(),
    }


def test_exact_publication_and_pending_gate() -> None:
    """Only the named successful job from the exact attempt admits a publication."""

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 5)
        transport = Transport(_responses())
        publication = await discover_catalog_publication(transport, limits)
        if (
            publication.run_id,
            publication.run_attempt,
            publication.job_id,
            publication.source.commit,
        ) != (51, 2, 71, "a" * 40):
            pytest.fail("Publication identities differ")
        pending = Transport(_responses(status="in_progress", conclusion=None))
        with pytest.raises(PublicationUnavailableError) as error:
            await discover_catalog_publication(pending, limits)
        expected_requests = 3
        if error.value.reason != "publication_pending" or len(pending.urls) != expected_requests:
            pytest.fail("Pending publication was not held")

    asyncio.run(run())


def test_refuse_wrong_repository_and_ambiguous_job() -> None:
    """Wrong numeric identity or duplicate publication jobs cannot be accepted."""

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 5)
        endpoint = f"{API_BASE}/actions/runs/51/attempts/2"
        responses = _responses()
        metadata = json.loads(responses[endpoint])
        metadata["repository"]["id"] += 1
        responses[endpoint] = json.dumps(metadata).encode()
        with pytest.raises(PublicationUnavailableError):
            await discover_catalog_publication(Transport(responses), limits)
        responses = _responses()
        url = endpoint + "/jobs?per_page=100&page=1"
        jobs = json.loads(responses[url])
        jobs["jobs"].append(jobs["jobs"][0])
        jobs["total_count"] = 2
        responses[url] = json.dumps(jobs).encode()
        with pytest.raises(PublicationUnavailableError):
            await discover_catalog_publication(Transport(responses), limits)

    asyncio.run(run())


def test_transport_purposes_are_closed() -> None:
    """Installer and compatibility purposes have separate fixed URL scopes."""
    url = PAGES_BASE + "current.json"
    with pytest.raises(DownloadError):
        _target(url)
    _target(url, purpose="compatibility")
    _target(
        f"https://raw.githubusercontent.com/{REPOSITORY}/{'a' * 40}/"
        f"compatibility/records/{'b' * 64}.json",
        purpose="compatibility",
    )
    with pytest.raises(DownloadError):
        _target("https://example.com/", purpose="compatibility")
    with pytest.raises(DownloadError):
        _target("https://yuriykrasilnikov.github.io/other/", purpose="compatibility")
    with pytest.raises(DownloadError):
        HttpsTransport(purpose="other")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("path", "accepted"),
    [
        (".github/workflows/compatibility.yml", True),
        (".github/workflows/compatibility.yml@main", True),
        (".github/workflows/compatibility.yml@other", False),
    ],
)
def test_only_fixed_workflow_path_representations(path: str, *, accepted: bool) -> None:
    """Accept only the observed bare path and documented exact main suffix."""

    async def run() -> None:
        responses = _responses()
        endpoint = f"{API_BASE}/actions/runs/51/attempts/2"
        metadata = json.loads(responses[endpoint])
        metadata["path"] = path
        responses[endpoint] = json.dumps(metadata).encode()
        limits = CatalogLimits(asyncio.get_running_loop().time() + 5)
        if accepted:
            await discover_catalog_publication(Transport(responses), limits)
        else:
            with pytest.raises(PublicationUnavailableError):
                await discover_catalog_publication(Transport(responses), limits)

    asyncio.run(run())


@pytest.mark.parametrize("status", [404, 503])
def test_http_404_is_distinct_from_other_failures(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """Only an actual 404 is classified as a missing resource."""

    class Writer:
        def write(self, data: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

        def close(self) -> None:
            pass

        async def wait_closed(self) -> None:
            pass

    async def connect(*_args: object, **_kwargs: object) -> tuple[object, Writer]:
        return object(), Writer()

    async def headers(_reader: object) -> tuple[int, dict[str, str]]:
        return status, {}

    monkeypatch.setattr(download.asyncio, "open_connection", connect)
    monkeypatch.setattr(download, "_headers", headers)

    async def run() -> None:
        not_found = 404
        expected = HttpNotFoundError if status == not_found else DownloadError
        with pytest.raises(expected) as error:
            await HttpsTransport().get(
                "https://api.github.com/repos/example",
                limit=128,
                deadline=asyncio.get_running_loop().time() + 5,
                sink=lambda _: None,
            )
        if status != not_found and isinstance(error.value, HttpNotFoundError):
            pytest.fail("Non-404 response was classified as missing")

    asyncio.run(run())


@pytest.mark.parametrize(
    "conclusion", ["missing", None, "unknown", "failure", "cancelled", "timed_out"]
)
def test_completed_job_requires_known_conclusion(conclusion: str | None) -> None:
    """Only an explicit known failure is an eligible failed-attempt observation."""

    async def run() -> None:
        responses = _responses()
        endpoint = f"{API_BASE}/actions/runs/51/attempts/2/jobs?per_page=100&page=1"
        jobs = json.loads(responses[endpoint])
        if conclusion == "missing":
            del jobs["jobs"][0]["conclusion"]
        else:
            jobs["jobs"][0]["conclusion"] = conclusion
        responses[endpoint] = json.dumps(jobs).encode()
        transport = Transport(responses)
        limits = CatalogLimits(asyncio.get_running_loop().time() + 5)
        if conclusion in ("failure", "cancelled", "timed_out"):
            attempt = await discover_catalog_attempt(transport, limits)
            if attempt.job_outcome is not PublicationJobOutcome.FAILED:
                pytest.fail("Known failure was not retained")
        else:
            with pytest.raises(PublicationUnavailableError) as error:
                await discover_catalog_attempt(transport, limits)
            if error.value.reason != "unavailable":
                pytest.fail("Indeterminate conclusion was not unavailable")
        with pytest.raises(PublicationUnavailableError):
            await discover_catalog_publication(transport, limits)

    asyncio.run(run())

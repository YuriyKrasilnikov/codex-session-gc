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


class _ResponseWriter:
    """Model graceful close and abort for a controlled HTTP response."""

    def __init__(self, *, unread: bool) -> None:
        self.transport = self
        self.unread = unread
        self.aborted = False
        self.closed = False
        self.waited = False

    def write(self, _data: bytes) -> None:
        """Accept the fixture request."""

    async def drain(self) -> None:
        """Complete the fixture write."""

    def abort(self) -> None:
        """Record the abort of an unread response."""
        self.aborted = True

    def close(self) -> None:
        """Record a graceful close."""
        self.closed = True

    async def wait_closed(self) -> None:
        """Simulate TLS failure if an unread response is closed gracefully."""
        self.waited = True
        if self.unread:
            msg = "Simulated TLS shutdown failure with unread bytes"
            raise OSError(msg)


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
        _target(
            "https://api.github.com/repos/another/codex-session-gc/git/ref/heads/main",
            purpose="compatibility",
        )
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
    writer = _ResponseWriter(unread=True)

    async def connect(*_args: object, **_kwargs: object) -> tuple[object, _ResponseWriter]:
        return object(), writer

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
        if not writer.aborted or writer.closed or writer.waited:
            pytest.fail("Unread error response was not aborted")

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


@pytest.mark.parametrize(
    "suffix",
    [
        "/git/ref/heads/main",
        "/actions/workflows/compatibility.yml/runs?branch=main&event=push&status=success&per_page=1",
        "/actions/workflows/compatibility.yml/runs?branch=main&event=workflow_dispatch&status=success&per_page=1",
        "/deployments?environment=github-pages&per_page=3",
        "/actions/runs/51/attempts/2/jobs?per_page=100&page=1",
        "/actions/runs/51/attempts/2/jobs?per_page=100",
        "/actions/runs/51/attempts/2",
    ],
)
def test_publisher_fixed_api_routes_are_allowed(suffix: str) -> None:
    """The publisher's exact public metadata requests use the channel transport."""
    host, target = _target(API_BASE + suffix, purpose="compatibility")
    if host != "api.github.com" or target != f"/repos/{REPOSITORY}{suffix}":
        pytest.fail("Publisher route was not retained")


@pytest.mark.parametrize(
    "suffix",
    [
        "/actions/runs/51/attempts/2/other",
        "/actions/runs/51/attempts/2/jobs?per_page=2",
        "/actions/runs/51/attempts/2/../../deployments?environment=github-pages&per_page=3",
        "/git/ref/heads/main?extra=1",
        "/git/ref/heads/other",
        "/actions/workflows/other.yml/runs?branch=main&event=push&status=success&per_page=1",
        "/actions/workflows/compatibility.yml/runs?branch=other&event=push&status=success&per_page=1",
        "/actions/workflows/compatibility.yml/runs?branch=main&event=schedule&status=success&per_page=1",
        "/actions/workflows/compatibility.yml/runs?branch=main&event=push&status=failure&per_page=1",
        "/actions/workflows/compatibility.yml/runs?branch=main&event=push&status=success&per_page=2",
        "/actions/workflows/compatibility.yml/runs?branch=main&event=push&status=success&per_page=1&extra=1",
        "/deployments?environment=other&per_page=3",
        "/deployments?environment=github-pages&per_page=4",
        "/deployments",
        "/pages",
    ],
)
def test_publisher_neighboring_api_routes_are_refused(suffix: str) -> None:
    """Other branches, workflows, filters, and authenticated Pages access are refused."""
    with pytest.raises(DownloadError):
        _target(API_BASE + suffix, purpose="compatibility")


def test_redirect_abort_then_complete_response_closes_gracefully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect bodies are abandoned; a fully consumed success closes normally."""
    writers = [_ResponseWriter(unread=True), _ResponseWriter(unread=False)]
    responses = [
        b"HTTP/1.1 302 Found\r\nLocation: https://github.com/asset\r\nContent-Length: 3\r\n\r\nold",
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok",
    ]
    index = 0

    async def connect(
        *_args: object, **_kwargs: object
    ) -> tuple[asyncio.StreamReader, _ResponseWriter]:
        nonlocal index
        reader = asyncio.StreamReader()
        reader.feed_data(responses[index])
        reader.feed_eof()
        writer = writers[index]
        index += 1
        return reader, writer

    monkeypatch.setattr(download.asyncio, "open_connection", connect)

    async def run() -> None:
        data = bytearray()
        await HttpsTransport().get(
            "https://api.github.com/repos/example",
            limit=16,
            deadline=asyncio.get_running_loop().time() + 5,
            sink=data.extend,
        )
        if data != b"ok":
            pytest.fail("Successful response body changed")

    asyncio.run(run())
    first, second = writers
    if not first.aborted or first.closed or first.waited:
        pytest.fail("Redirect response did not abort")
    if second.aborted or not second.closed or not second.waited:
        pytest.fail("Complete response did not close gracefully")


def test_truncated_response_aborts(monkeypatch: pytest.MonkeyPatch) -> None:
    """A partially consumed success aborts rather than masking the read failure."""
    writer = _ResponseWriter(unread=True)

    async def connect(
        *_args: object, **_kwargs: object
    ) -> tuple[asyncio.StreamReader, _ResponseWriter]:
        reader = asyncio.StreamReader()
        reader.feed_data(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nx")
        reader.feed_eof()
        return reader, writer

    monkeypatch.setattr(download.asyncio, "open_connection", connect)

    async def run() -> None:
        with pytest.raises(DownloadError, match="transfer failed"):
            await HttpsTransport().get(
                "https://api.github.com/repos/example",
                limit=16,
                deadline=asyncio.get_running_loop().time() + 5,
                sink=lambda _: None,
            )

    asyncio.run(run())
    if not writer.aborted or writer.closed or writer.waited:
        pytest.fail("Truncated response did not abort")

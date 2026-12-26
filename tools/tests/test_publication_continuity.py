# Copyright (c) 2026

"""Rehearse staggered v1 clients against three successive controlled sites."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.catalog import parse_catalog
from codex_session_gc.compatibility.discovery import (
    API_BASE,
    PAGES_BASE,
    RAW_BASE,
    CatalogLimits,
    PublicationUnavailableError,
)
from codex_session_gc.compatibility.intake import check_catalog, update_catalog
from codex_session_gc.compatibility.store import SupportStoreError, read_selection
from codex_session_gc.installation.download import DownloadError, HttpNotFoundError
from codex_session_gc.installation.provenance import (
    CATALOG_SIGNER_WORKFLOW,
    PREDICATE_TYPE,
    REPOSITORY,
)
from tests.test_compatibility_catalog import _fixture
from tests.test_support_discovery import Transport, _responses
from tests.test_support_update import _installed_catalog, _qualified_context
from tools.compatibility import publication_overlap
from tools.compatibility.publication_documents import guide_paths, pack_guides
from tools.compatibility.publication_files import write_prepared_generation
from tools.compatibility.publication_history import SuccessfulPublication
from tools.compatibility.publication_overlap import OverlapReader, generations, restore
from tools.compatibility.publication_readback import (
    ReadbackError,
    observe_mutable,
    readback_generation,
)
from tools.tests.test_publication_floor import _attempt

if TYPE_CHECKING:
    from collections.abc import Callable

    from codex_session_gc.compatibility.catalog import Catalog
    from tools.compatibility.publication_overlap import Generation


_ROOT = Path(__file__).resolve().parents[2]
_MAIN = "a" * 40
_CURRENT = PAGES_BASE + "current.json"


def _limits() -> CatalogLimits:
    return CatalogLimits(asyncio.get_running_loop().time() + 90)


def _certificate(attempt: int, digest: str) -> str:
    cert = {
        "sourceRepositoryIdentifier": "1432041493",
        "sourceRepositoryOwnerIdentifier": "30294585",
        "sourceRepositoryDigest": _MAIN,
        "sourceRepositoryRef": "refs/heads/main",
        "runnerEnvironment": "github-hosted",
        "buildConfigURI": f"https://github.com/{CATALOG_SIGNER_WORKFLOW}@refs/heads/main",
        "runInvocationURI": f"https://github.com/{REPOSITORY}/actions/runs/51/attempts/{attempt}",
    }
    statement = {"predicateType": PREDICATE_TYPE, "subject": [{"digest": {"sha256": digest}}]}
    return json.dumps(
        [{"verificationResult": {"signature": {"certificate": cert}, "statement": statement}}]
    )


def _bundle(attempt: int) -> bytes:
    return json.dumps({"fixture": attempt}).encode()


def _verifier(path: Path, catalogs: list[Catalog]) -> None:
    answers = {
        _bundle(attempt): _certificate(attempt, catalog.sha256)
        for attempt, catalog in enumerate(catalogs, 1)
    }
    path.write_text(
        f"#!{sys.executable}\nimport sys\nif '--help' in sys.argv:\n"
        " print('--repo --signer-workflow --source-digest --source-ref --predicate-type "
        "--deny-self-hosted-runners --format --bundle')\nelse:\n"
        " bundle=sys.argv[sys.argv.index('--bundle')+1]\n"
        f" print({answers!r}[open(bundle,'rb').read()])\n"
    )
    path.chmod(0o700)


class _Site(Transport):
    """Expose individual cached pointers while keeping the deployed immutable tree."""

    def __init__(self, record: bytes) -> None:
        digest = hashlib.sha256(record).hexdigest()
        super().__init__({f"{RAW_BASE}/{_MAIN}/compatibility/records/{digest}.json": record})
        self.pointers: list[bytes] = []
        self.stale: bytes | None = None
        self.delay: str | None = None
        self.skew: dict[str, bytes] = {}

    def deploy(self, site: Path, attempt: int) -> None:
        """Replace the origin and provide separate successful job observations."""
        for url in list(self.responses):
            if url.startswith(PAGES_BASE):
                del self.responses[url]
        base = site / "compatibility"
        for entry in base.rglob("*"):
            if entry.is_file():
                self.responses[PAGES_BASE + str(entry.relative_to(base))] = entry.read_bytes()
        self.pointers.append(self.responses[_CURRENT])
        for url, raw in _responses().items():
            if url.startswith(API_BASE):
                self.responses[url.replace("attempts/2", f"attempts/{attempt}")] = raw.replace(
                    b'"run_attempt": 2', f'"run_attempt": {attempt}'.encode()
                )

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        """Serve only fixture bytes and a single controlled delayed observation."""
        if url in self.skew:
            sink(self.skew.pop(url))
            return
        if url == self.delay:
            self.delay = None
            raise HttpNotFoundError
        if url == _CURRENT and self.stale is not None:
            sink(self.stale)
            self.stale = None
        elif url not in self.responses:
            raise HttpNotFoundError
        else:
            await super().get(url, limit=limit, deadline=deadline, sink=sink)


def _write_site(site: Path, catalog: Catalog, attempt: int) -> None:
    write_prepared_generation(
        site,
        catalog.raw,
        f"badge {attempt}".encode(),
        f"page {attempt}".encode(),
        b"home",
        _bundle(attempt),
        51,
        attempt,
        root=_ROOT,
        guides=pack_guides(dict.fromkeys(guide_paths(_ROOT), "guide")),
    )


async def _switches(
    directory: Path, catalogs: list[Catalog], site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = directory / "gh"
    _verifier(gh, catalogs)
    observations: dict[str, object] = {}
    previous = None

    async def download(command: list[str], *, cwd: Path, **_kwargs: object) -> bytes:
        if f"compatibility-stage-{observations['publication_run_attempt']}" not in command:
            pytest.fail("Prior stage was fetched for a different attempt")
        (cwd / "observations.json").write_bytes(json.dumps(observations).encode())
        for path in ("badge.json", "index.html"):
            (cwd / path).write_bytes(site.responses[PAGES_BASE + path])
        return b""

    async def immediate(_seconds: float) -> None:
        return None

    monkeypatch.setattr(publication_overlap, "run_owned", download)
    for attempt, catalog in enumerate(catalogs, 1):
        scratch = directory / str(attempt)
        scratch.mkdir()
        output = scratch / "site"
        _write_site(output, catalog, attempt)
        reader = OverlapReader(gh, scratch, {}, site, _limits())
        retained: list[Generation] = [] if previous is None else await reader.acquire(previous)
        await restore(output / "compatibility", retained, site, _limits())
        observations = {
            "publication_run_id": 51,
            "publication_run_attempt": attempt,
            "publisher_source": _MAIN,
            "catalog_sha256": catalog.sha256,
            "previous": None
            if previous is None
            else {
                "run_id": 51,
                "run_attempt": previous.run_attempt,
                "source_commit": previous.source_commit,
                "catalog_sha256": previous.catalog.sha256,
            },
            "overlap": [asdict(entry) for entry in retained],
        }
        site.deploy(output, attempt)
        site.delay = PAGES_BASE + f"publications/51/{attempt}/catalog.sigstore.json"
        if retained:
            site.stale = site.pointers[0]
            site.skew = {
                PAGES_BASE + "badge.json": b"badge 1",
                PAGES_BASE + "index.html": b"page 1",
            }
        with monkeypatch.context() as scoped:
            scoped.setattr(asyncio, "sleep", immediate)
            await readback_generation(
                site,
                output,
                catalog_sha256=catalog.sha256,
                run_id=51,
                run_attempt=attempt,
                deadline=_limits().deadline,
                retained=tuple(retained),
                source=_MAIN,
            )
        previous = SuccessfulPublication(51, attempt, _MAIN, catalog, datetime.now(UTC))
    if previous is None:
        pytest.fail("Missing successful publisher")
    past = SuccessfulPublication(
        51, previous.run_attempt, _MAIN, previous.catalog, datetime.now(UTC) - timedelta(hours=1)
    )
    expired = await OverlapReader(gh, directory, {}, site, _limits()).acquire(past)
    if len(expired) != 1 or expired[0].attempt != previous.run_attempt:
        pytest.fail("Only the latest successful pointer should remain after expiry")


def test_installed_selection_survives_staggered_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Install an execution fixture and traverse all three signed publication paths."""
    context, budget = _qualified_context(tmp_path)
    document, record = _installed_catalog(context)
    first = parse_catalog(json.dumps(document, sort_keys=True).encode())
    document["revision"] = 2
    second = parse_catalog(json.dumps(document, sort_keys=True).encode())
    site = _Site(record)
    gh = tmp_path / "gh"

    async def run() -> None:
        await _switches(tmp_path, [first, second, second], site, monkeypatch)
        for attempt, pointer in enumerate(site.pointers, 1):
            site.responses[_CURRENT] = pointer
            check = await check_catalog(context, "0.177.1", gh, site, _limits())
            if check.outcome != "supported" or check.verified.publication.run_attempt != attempt:
                pytest.fail("A cached pointer failed to reach its own authenticated data")
        result = await update_catalog(
            context, check, site, _limits(), helper=context.release / "codex-session-gc-native"
        )
        if result != "selected":
            pytest.fail("Explicit update failed for the verified installed context")
        original = read_selection(context, budget)
        site.responses[_CURRENT] = site.pointers[0]
        with pytest.raises(SupportStoreError):
            await check_catalog(context, "0.177.1", gh, site, _limits())
        site.responses[_CURRENT] = site.pointers[-1]
        signature = PAGES_BASE + "publications/51/3/catalog.sigstore.json"
        site.responses[signature] = _bundle(2)
        with pytest.raises(DownloadError):
            await check_catalog(context, "0.177.1", gh, site, _limits())
        site.responses[signature] = _bundle(3)
        record_url = next(key for key in site.responses if key.startswith(RAW_BASE))
        saved = site.responses.pop(record_url)
        with pytest.raises(HttpNotFoundError):
            await check_catalog(context, "0.177.1", gh, site, _limits())
        site.responses[record_url] = saved
        endpoint = API_BASE + "/actions/runs/51/attempts/3/jobs?per_page=100&page=1"
        site.responses[endpoint] = site.responses[endpoint].replace(
            b'"completed"', b'"in_progress"'
        )
        with pytest.raises(PublicationUnavailableError):
            await check_catalog(context, "0.177.1", gh, site, _limits())
        if original.token != read_selection(context, budget).token:
            pytest.fail("Unavailability or contradictory evidence changed the explicit selection")

    asyncio.run(run())


def test_conflicting_retained_signature_is_rejected_before_signing() -> None:
    """A second valid signature by the same invocation cannot replace cached bytes."""
    entry = publication_overlap.Generation(51, 2, _MAIN, "c" * 64, "d" * 64, None)
    previous = {
        "run_id": 51,
        "run_attempt": 2,
        "source_commit": _MAIN,
        "catalog_sha256": entry.catalog,
    }
    observed: dict[str, object] = {
        "overlap": [asdict(entry)],
        "previous": previous,
        "visible": {**previous, "job_outcome": "success", "bundle": {"sha256": "e" * 64}},
    }
    with pytest.raises(ValueError, match="authenticated pointer"):
        generations(observed)


def test_missing_readback_expires_with_recovery_step(tmp_path: Path) -> None:
    """A successful upload is insufficient if the origin cannot return the required bytes."""
    document, record = _fixture()
    catalog = parse_catalog(json.dumps(document).encode())
    origin = tmp_path / "origin"
    _write_site(origin, catalog, 1)
    site = _Site(record)
    site.deploy(origin, 1)
    del site.responses[PAGES_BASE + "publications/51/1/catalog.sigstore.json"]

    async def read() -> None:
        await readback_generation(
            site,
            origin,
            catalog_sha256=catalog.sha256,
            run_id=51,
            run_attempt=1,
            deadline=asyncio.get_running_loop().time() + 5,
        )

    with pytest.raises(ReadbackError, match=r"catalog\.sigstore\.json.*Inspect"):
        asyncio.run(read())


def test_authenticated_failed_pointer_is_skew_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Allow the authenticated failed pointer and observed views to expire independently."""
    document, record = _fixture()
    catalog = parse_catalog(json.dumps(document).encode())
    origin = tmp_path / "origin"
    _write_site(origin, catalog, 1)
    site = _Site(record)
    site.deploy(origin, 1)
    failed = _attempt(catalog, "failed")
    pointer = {
        "locator_version": 1,
        "publication": {"run_id": 123, "run_attempt": 1},
        "catalog": asdict(failed.attempt.catalog),
        "bundle": asdict(failed.attempt.bundle),
    }
    delays = []

    async def delay(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", delay)

    async def run() -> None:
        site.responses[PAGES_BASE + "index.html"] = b"older known page"
        observed = await observe_mutable(site, failed, _limits())
        site.responses[PAGES_BASE + "index.html"] = b"page 1"
        site.stale = (json.dumps(pointer, sort_keys=True, separators=(",", ":")) + "\n").encode()
        site.skew[PAGES_BASE + "index.html"] = b"older known page"
        await readback_generation(
            site,
            origin,
            catalog_sha256=catalog.sha256,
            run_id=51,
            run_attempt=1,
            deadline=_limits().deadline,
            mutable=observed,
        )
        site.skew[PAGES_BASE + "index.html"] = b"unknown"
        with pytest.raises(ReadbackError, match="differs"):
            await readback_generation(
                site,
                origin,
                catalog_sha256=catalog.sha256,
                run_id=51,
                run_attempt=1,
                deadline=_limits().deadline,
                mutable=observed,
            )
        site.skew[PAGES_BASE + "publications/51/1/catalog.sigstore.json"] = _bundle(2)
        with pytest.raises(ReadbackError, match="differs"):
            await readback_generation(
                site,
                origin,
                catalog_sha256=catalog.sha256,
                run_id=51,
                run_attempt=1,
                deadline=_limits().deadline,
                mutable=observed,
            )

    asyncio.run(run())
    if delays != [10, 10]:
        pytest.fail("Only exact cached mutable observations may trigger convergence waits")

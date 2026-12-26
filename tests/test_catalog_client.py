# Copyright (c) 2026
"""Controlled channel publication and standard verifier integration tests."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import threading
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility import discovery, intake
from codex_session_gc.compatibility.catalog import CatalogError, parse_catalog, resolve_version
from codex_session_gc.compatibility.discovery import (
    API_BASE,
    PAGES_BASE,
    RAW_BASE,
    CatalogLimits,
    PublicationUnavailableError,
    discover_catalog_attempt,
    discover_catalog_publication,
)
from codex_session_gc.compatibility.intake import (
    check_catalog,
    read_catalog_assessment,
)
from codex_session_gc.compatibility.store import (
    ChannelMutation,
    SupportStoreError,
    observe_catalog,
    read_channel,
    read_selection,
)
from codex_session_gc.compatibility.verification import inspect_catalog_attempt, verify_catalog
from codex_session_gc.installation.provenance import (
    CATALOG_SIGNER_WORKFLOW,
    PREDICATE_TYPE,
    REPOSITORY,
    SIGNER_WORKFLOW,
    ProvenanceRefusalError,
    SuppliedAssemblyVerification,
    verify_supplied_assembly,
)
from tests.test_compatibility_catalog import MANIFEST, _fixture
from tests.test_support_discovery import Transport, _responses
from tests.test_support_update import _channel_responses, _installed_catalog, _qualified_context

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from codex_session_gc.compatibility.store import ChannelToken
    from codex_session_gc.installation.activation import SupportContext


def _setup(
    tmp_path: Path,
    *,
    identity: tuple[str, int, str] = ("1432041493", 2, "a" * 40),
    signer_workflow: str = CATALOG_SIGNER_WORKFLOW,
    mutate_bundle: bool = False,
) -> tuple[Transport, Path]:
    repository_id, attempt, source_digest = identity
    document, record = _fixture()
    catalog = json.dumps(document, sort_keys=True).encode()
    digest = hashlib.sha256(catalog).hexdigest()
    bundle = b"bounded fixture bundle"
    bundle_sha = hashlib.sha256(bundle).hexdigest()
    responses = _responses()
    locator = {
        "locator_version": 1,
        "catalog": {"sha256": digest, "size": len(catalog)},
        "bundle": {"sha256": bundle_sha, "size": len(bundle)},
        "publication": {"run_id": 51, "run_attempt": 2},
    }
    responses[PAGES_BASE + "current.json"] = json.dumps(locator).encode()
    responses[f"{PAGES_BASE}snapshots/{digest}/catalog.json"] = catalog
    responses[f"{PAGES_BASE}publications/51/2/catalog.sigstore.json"] = bundle
    record_sha = hashlib.sha256(record).hexdigest()
    responses[f"{RAW_BASE}/{'a' * 40}/compatibility/records/{record_sha}.json"] = record
    certificate = {
        "sourceRepositoryIdentifier": repository_id,
        "sourceRepositoryOwnerIdentifier": "30294585",
        "sourceRepositoryDigest": source_digest,
        "sourceRepositoryRef": "refs/heads/main",
        "runnerEnvironment": "github-hosted",
        "buildConfigURI": f"https://github.com/{signer_workflow}@refs/heads/main",
        "runInvocationURI": f"https://github.com/{REPOSITORY}/actions/runs/51/attempts/{attempt}",
    }
    output = [
        {
            "verificationResult": {
                "signature": {"certificate": certificate},
                "statement": {
                    "predicateType": PREDICATE_TYPE,
                    "subject": [{"digest": {"sha256": digest}}],
                },
            }
        }
    ]
    help_text = (
        "--repo --signer-workflow --source-digest --source-ref --predicate-type "
        "--deny-self-hosted-runners --format --bundle"
    )
    verifier = tmp_path / "gh"
    verifier.write_text(
        f"#!{sys.executable}\nimport sys\nif '--help' in sys.argv:\n"
        f" print({help_text!r})\nelse:\n assert '--bundle' in sys.argv\n"
        " bundle = sys.argv[sys.argv.index('--bundle') + 1]\n"
        " assert bundle.endswith(('.json', '.jsonl'))\n"
        " assert open(bundle, 'rb').read() == b'bounded fixture bundle'\n"
        + (" open(bundle, 'ab').write(b'changed')\n" if mutate_bundle else "")
        + f" print({json.dumps(output)!r})\n"
    )
    verifier.chmod(0o700)
    return Transport(responses), verifier


def test_verified_catalog_and_exact_membership(tmp_path: Path) -> None:
    """The verifier authenticates C; R remains catalog membership, not a direct signature."""
    transport, verifier = _setup(tmp_path)

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        publication = await discover_catalog_publication(transport, limits)
        verified = await verify_catalog(publication, verifier, transport, limits)
        lookup = resolve_version(verified.catalog, MANIFEST, "0.177.1")
        if lookup.decision is None:
            pytest.fail("Expected decision unavailable")
        assessment = await read_catalog_assessment(
            verified, MANIFEST, lookup.decision, transport, limits
        )
        if (
            assessment.record.target.source.ref != "refs/tags/rust-v0.177.1"
            or assessment.verified_catalog != verified
        ):
            pytest.fail("Authenticated membership was not retained")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("repository_id", "attempt", "source_digest"),
    [("wrong", 2, "a" * 40), ("1432041493", 3, "a" * 40), ("1432041493", 2, "b" * 40)],
)
def test_verified_certificate_rejects_wrong_project_or_attempt(
    tmp_path: Path, repository_id: str, attempt: int, source_digest: str
) -> None:
    """Untrusted locator or bundle fields cannot substitute for verified certificate identity."""
    transport, verifier = _setup(tmp_path, identity=(repository_id, attempt, source_digest))

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        publication = await discover_catalog_publication(transport, limits)
        with pytest.raises(ProvenanceRefusalError):
            await verify_catalog(publication, verifier, transport, limits)

    asyncio.run(run())


def test_failed_attempt_is_authenticated_only_for_publisher(tmp_path: Path) -> None:
    """A failed readback cannot become a client-accepted verified catalog."""
    transport, verifier = _setup(tmp_path)
    endpoint = f"{API_BASE}/actions/runs/51/attempts/2/jobs?per_page=100&page=1"
    jobs = json.loads(transport.responses[endpoint])
    jobs["jobs"][0]["conclusion"] = "failure"
    transport.responses[endpoint] = json.dumps(jobs).encode()

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        attempt = await discover_catalog_attempt(transport, limits)
        if attempt.job_outcome != "failed":
            pytest.fail("Failed publication outcome was not retained")
        authenticated = await inspect_catalog_attempt(attempt, verifier, transport, limits)
        if authenticated.attempt != attempt or authenticated.catalog.revision != 1:
            pytest.fail("Publisher did not retain authenticated attempt evidence")
        with pytest.raises(PublicationUnavailableError):
            await discover_catalog_publication(transport, limits)
        with pytest.raises(SupportStoreError):
            await verify_catalog(attempt, verifier, transport, limits)  # type: ignore[arg-type]

    asyncio.run(run())


def test_invalid_target_fails_before_network(tmp_path: Path) -> None:
    """Invalid producer versions cannot cause catalog acquisition."""
    transport, verifier = _setup(tmp_path)

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        with pytest.raises(CatalogError):
            await check_catalog(None, "latest", verifier, transport, limits)  # type: ignore[arg-type]
        if transport.urls:
            pytest.fail("Invalid target reached the network")

    asyncio.run(run())


@pytest.mark.parametrize("repository_id", ["1432041493", "wrong"])
@pytest.mark.parametrize("invocation", [None, (51, 2), (51, 1), (52, 2)])
def test_supplied_assembly_policy_binds_verified_project_identity(
    tmp_path: Path, repository_id: str, invocation: tuple[int, int] | None
) -> None:
    """The fixed assembly policy verifies its bundle and numeric certificate identity."""
    transport, verifier = _setup(
        tmp_path, identity=(repository_id, 2, "a" * 40), signer_workflow=SIGNER_WORKFLOW
    )

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        publication = await discover_catalog_publication(transport, limits)
        artifact = tmp_path / "assembly"
        artifact.write_bytes(
            transport.responses[f"{PAGES_BASE}snapshots/{publication.catalog.sha256}/catalog.json"]
        )
        bundle = tmp_path / "bundle.json"
        bundle.write_bytes(
            transport.responses[f"{PAGES_BASE}publications/51/2/catalog.sigstore.json"]
        )
        verification = SuppliedAssemblyVerification(
            publication.catalog, publication.bundle, publication.source, invocation
        )
        if repository_id == "wrong" or invocation not in (None, (51, 2)):
            with pytest.raises(ProvenanceRefusalError):
                await verify_supplied_assembly(
                    artifact, bundle, verification, trusted_gh=verifier, seconds=10
                )
            return
        with await verify_supplied_assembly(
            artifact, bundle, verification, trusted_gh=verifier, seconds=10
        ) as lease:
            if lease.read(publication.catalog.size + 1) != artifact.read_bytes():
                pytest.fail("Assembly lease did not preserve verified bytes")

    asyncio.run(run())


def _pause_channel(
    monkeypatch: pytest.MonkeyPatch, phase: str
) -> tuple[threading.Event, threading.Event]:
    started, finish = threading.Event(), threading.Event()

    def block() -> None:
        started.set()
        if not finish.wait(15):
            msg = "Timed out waiting for cancellation control"
            raise TimeoutError(msg)

    def observe(
        context: SupportContext,
        verified: discovery.VerifiedCatalog,
        head: ChannelToken,
        cancellation: threading.Event | None = None,
    ) -> ChannelMutation:
        if phase == "before":
            block()
        result = observe_catalog(context, verified, head, cancellation)
        if phase != "before":
            block()
        if phase == "unknown":
            return ChannelMutation("unknown", result.observation)
        return result

    monkeypatch.setattr(intake, "observe_catalog", observe)
    return started, finish


@pytest.mark.parametrize("phase", ["before", "observed", "unknown"])
def test_cancelled_check_never_fetches_record_after_channel_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    """Cancellation stops at the channel boundary while preserving its real outcome."""
    context, budget = _qualified_context(tmp_path)
    document, record = _installed_catalog(context)
    transport = Transport(_channel_responses(document, record))
    started, finish = _pause_channel(monkeypatch, phase)
    before = read_selection(context, budget)

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        publication = await discover_catalog_publication(transport, limits)
        raw = json.dumps(document, sort_keys=True).encode()
        token = discovery._AUTH_TOKEN  # noqa: SLF001
        verified = discovery.VerifiedCatalog(publication, raw, parse_catalog(raw), token)

        async def verify(*_args: object) -> discovery.VerifiedCatalog:
            return verified

        monkeypatch.setattr(intake, "verify_catalog", verify)
        transport.urls.clear()
        task = asyncio.create_task(
            intake.check_catalog(context, "0.177.1", tmp_path / "gh", transport, limits)
        )
        try:
            if not await asyncio.to_thread(started.wait, 15):
                pytest.fail("Channel operation did not reach the controlled boundary")
            task.cancel()
            await asyncio.sleep(0)
        finally:
            finish.set()
        if phase == "before":
            with pytest.raises(asyncio.CancelledError):
                await task
            if read_channel(context, budget).status != "not_observed":
                pytest.fail("Precommit cancellation changed channel head")
        else:
            check = await task
            if check.outcome != phase or check.assessment is not None:
                pytest.fail("Completed channel outcome was not preserved")
        if any(url.startswith(RAW_BASE) for url in transport.urls):
            pytest.fail("Cancelled check fetched the assessment record")
        if read_selection(context, budget).token != before.token:
            pytest.fail("Cancelled check changed the selected pin")

    asyncio.run(run())


def _interrupt(
    task: asyncio.Task[intake.CatalogCheck], scope: asyncio.Timeout | None, trigger: str
) -> None:
    if trigger == "cancel":
        task.cancel()
    elif scope is None:
        pytest.fail("Timeout scope unavailable")
    else:
        scope.reschedule(asyncio.get_running_loop().time())


@pytest.mark.parametrize("trigger", ["cancel", "timeout"])
def test_cancel_during_record_fetch_returns_observed_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    """A channel commit remains visible if record acquisition is interrupted."""
    context, budget = _qualified_context(tmp_path)
    document, record = _installed_catalog(context)
    started = asyncio.Event()

    class BlockedTransport(Transport):
        async def get(
            self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
        ) -> None:
            if url.startswith(RAW_BASE):
                self.urls.append(url)
                started.set()
                await asyncio.Event().wait()
            await super().get(url, limit=limit, deadline=deadline, sink=sink)

    transport = BlockedTransport(_channel_responses(document, record))
    before = read_selection(context, budget)

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        publication = await discover_catalog_publication(transport, limits)
        raw = json.dumps(document, sort_keys=True).encode()
        token = discovery._AUTH_TOKEN  # noqa: SLF001
        verified = discovery.VerifiedCatalog(publication, raw, parse_catalog(raw), token)

        async def verify(*_args: object) -> discovery.VerifiedCatalog:
            return verified

        monkeypatch.setattr(intake, "verify_catalog", verify)
        timeout_scope: asyncio.Timeout | None = None

        async def check() -> intake.CatalogCheck:
            nonlocal timeout_scope
            async with asyncio.timeout(None) as scope:
                timeout_scope = scope
                return await intake.check_catalog(
                    context, "0.177.1", tmp_path / "gh", transport, limits
                )

        transport.urls.clear()
        task = asyncio.create_task(check())
        await asyncio.wait_for(started.wait(), 15)
        _interrupt(task, timeout_scope, trigger)
        result = await task
        if result.outcome != "observed" or result.assessment is not None:
            pytest.fail("Committed channel observation was hidden")
        if read_channel(context, budget).catalog is None:
            pytest.fail("Committed channel was not readable offline")
        if read_selection(context, budget).token != before.token:
            pytest.fail("Interrupted check changed selected pin")
        if sum(url.startswith(RAW_BASE) for url in transport.urls) != 1:
            pytest.fail("Interrupted record acquisition was retried")

    asyncio.run(run())


def test_bundle_changed_during_verifier_is_refused(tmp_path: Path) -> None:
    """A changed named bundle cannot inherit the pre-verification identity."""
    transport, verifier = _setup(tmp_path, mutate_bundle=True)

    async def run() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 30)
        publication = await discover_catalog_publication(transport, limits)
        with pytest.raises(ProvenanceRefusalError):
            await verify_catalog(publication, verifier, transport, limits)

    asyncio.run(run())

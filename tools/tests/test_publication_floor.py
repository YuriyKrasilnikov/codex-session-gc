# Copyright (c) 2026
# ruff: noqa: D100, D103, S101, SLF001

from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.compatibility import discovery
from codex_session_gc.compatibility.catalog import Catalog, CatalogError
from codex_session_gc.installation.discovery import Release
from codex_session_gc.installation.download import HttpsTransport
from tests.test_compatibility_catalog import _fixture, _parse
from tools.compatibility import publication, publication_floor, publication_visibility
from tools.compatibility.publication_history import SuccessfulPublication
from tools.compatibility.publication_overlap import OverlapReader
from tools.tests.test_publication_assembly import _observe as observe_run
from tools.tests.test_publication_visibility import listing

if TYPE_CHECKING:
    from pathlib import Path

    from tools.compatibility.publication_assembly import AssemblyRun


def _attempt(catalog: Catalog, outcome: str) -> discovery.AuthenticatedCatalogAttempt:
    attempt = discovery.CatalogAttempt(
        123,
        1,
        456,
        SourceIdentity("a" * 40, "refs/heads/main"),
        ArtifactIdentity(catalog.sha256, catalog.size),
        ArtifactIdentity("b" * 64, 1),
        "2026-12-11T00:00:00Z",
        discovery.PublicationJobOutcome(outcome),
        discovery._ATTEMPT_TOKEN,
    )
    return discovery.AuthenticatedCatalogAttempt(
        attempt, catalog.raw, catalog, discovery._AUTH_TOKEN
    )


def test_failed_visible_attempt_is_a_floor_not_a_success() -> None:
    document, _ = _fixture()
    old = _parse(document)
    next_data = copy.deepcopy(document)
    next_data["revision"] = 2
    next_catalog = _parse(next_data)
    visible = _attempt(next_catalog, "failed")
    publication_floor.validate_floors(next_catalog, old, visible)
    with pytest.raises(CatalogError):
        publication_floor.validate_floors(old, old, visible)
    assert visible.attempt.job_outcome == "failed"


def test_stale_visible_attempt_cannot_lower_success_floor() -> None:
    document, _ = _fixture()
    old = _parse(document)
    newer = copy.deepcopy(document)
    newer["revision"] = 2
    latest = _parse(newer)
    publication_floor.validate_floors(latest, latest, _attempt(old, "success"))
    with pytest.raises(CatalogError):
        publication_floor.validate_floors(old, latest, _attempt(old, "success"))


def test_visible_genesis_recovery_is_exact_and_does_not_claim_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = _parse(_fixture()[0])
    monkeypatch.setattr(publication_floor, "GENESIS_SHA256", catalog.sha256)
    failed = _attempt(catalog, "failed")
    publication_floor.validate_genesis_recovery(catalog, failed)
    assert failed.attempt.job_outcome == "failed"
    monkeypatch.setattr(publication_floor, "GENESIS_SHA256", "0" * 64)
    with pytest.raises(publication_floor.PublicationFloorError):
        publication_floor.validate_genesis_recovery(catalog, failed)


def test_observe_returns_successful_admission_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document, _ = _fixture()
    old = _parse(document)
    newer = copy.deepcopy(document)
    newer["revision"] = 2
    candidate = _parse(newer)
    visible = _attempt(candidate, "failed")
    source = tmp_path / "compatibility"
    source.mkdir()
    (source / "catalog.json").write_bytes(candidate.raw)
    previous = SuccessfulPublication(120, 1, "a" * 40, old, datetime.now(UTC))
    release = Release(
        "v1.0.0",
        "1.0.0",
        "",
        ArtifactIdentity("c" * 64, 1),
        SourceIdentity("a" * 40, "refs/heads/main"),
    )

    async def noop(*_args: object, **_kwargs: object) -> None:
        return None

    async def get_previous(*_args: object) -> SuccessfulPublication:
        return previous

    async def get_visible(*_args: object) -> discovery.CatalogAttempt:
        return visible.attempt

    async def authenticate(*_args: object) -> discovery.AuthenticatedCatalogAttempt:
        return visible

    async def get_release(*_args: object, **_kwargs: object) -> Release:
        return release

    async def empty(*_args: object) -> list[object]:
        return []

    monkeypatch.setattr(OverlapReader, "acquire", empty)
    monkeypatch.setattr(publication, "resolve_released_version", noop)
    monkeypatch.setattr(publication, "observe_mutable", noop)
    monkeypatch.setattr(publication, "_check_checkout", noop)
    monkeypatch.setattr(publication, "_current_source", noop)
    monkeypatch.setattr(publication, "preflight_gh", noop)
    monkeypatch.setattr(publication, "latest_success", get_previous)
    monkeypatch.setattr(publication, "discover_catalog_attempt", get_visible)
    monkeypatch.setattr(publication, "inspect_catalog_attempt", authenticate)
    monkeypatch.setattr(publication, "discover_release", get_release)
    monkeypatch.setattr(publication, "load_candidate", lambda _root, floor: (floor, {}))
    observed = asyncio.run(
        publication._observe(tmp_path, "a" * 40, "push", tmp_path / "gh", tmp_path, 123, 1, "token")
    )
    assert observed[0] == candidate
    assert observed[2] == old
    assert observed[4]["visible"] == {
        "run_id": 123,
        "run_attempt": 1,
        "job_id": 456,
        "bundle": {"sha256": "b" * 64, "size": 1},
        "source_commit": "a" * 40,
        "job_outcome": "failed",
        "catalog_sha256": candidate.sha256,
        "catalog_revision": 2,
    }


@pytest.mark.parametrize("source", ["b" * 40, "missing"])
def test_supersession_needs_a_valid_current_main(
    source: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def ref(*_args: object) -> dict[str, object]:
        return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": source}}

    monkeypatch.setattr(publication, "_object", ref)

    async def observe() -> None:
        await publication._current_source(
            HttpsTransport(purpose="compatibility"),
            discovery.CatalogLimits(asyncio.get_running_loop().time() + 10),
            "a" * 40,
        )

    with pytest.raises(publication.PublicationError) as exc:
        asyncio.run(observe())
    assert isinstance(exc.value, publication.SupersededSourceError) == (source != "missing")


@pytest.mark.parametrize("scenario", ["earlier", "expired", "replaced"])
def test_predeploy_cannot_extend_acquisition_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    expiry = datetime.now(UTC) + timedelta(seconds=-1 if scenario == "expired" else 60)
    staged: dict[str, object] = {
        "artifact_id": 14,
        "expires_at": expiry.isoformat(),
        "run_id": 123,
        "run_attempt": 1,
        "source_commit": "a" * 40,
    }
    calls = []

    async def job(*_args: object, **_kwargs: object) -> AssemblyRun:
        calls.append("job")
        return await observe_run("omitted")

    async def evidence(*_args: object, **_kwargs: object) -> bytes:
        calls.append("artifact")
        return listing("matched-artifacts-123-1", identifier=15 if scenario == "replaced" else 14)

    monkeypatch.setattr(publication, "observe_assembly_run", job)
    monkeypatch.setattr(publication_visibility, "run_owned", evidence)

    async def verify() -> None:
        deadline = await publication._recheck_assembly(
            staged,
            HttpsTransport(purpose="compatibility"),
            discovery.CatalogLimits(asyncio.get_running_loop().time() + 900),
            tmp_path / "gh",
            {"HOME": str(tmp_path)},
        )
        bound = 60
        assert deadline.remaining() <= bound

    if scenario == "earlier":
        asyncio.run(verify())
        assert calls == ["job", "artifact"]
    else:
        with pytest.raises(publication_visibility.ArtifactEvidenceError):
            asyncio.run(verify())
        assert calls == ([] if scenario == "expired" else ["job", "artifact"])

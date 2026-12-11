# Copyright (c) 2026
# ruff: noqa: D100, D103, S101, SLF001

from __future__ import annotations

import copy

import pytest

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.compatibility import discovery
from codex_session_gc.compatibility.catalog import Catalog, CatalogError
from tests.test_compatibility_catalog import _fixture, _parse
from tools.compatibility import publication_floor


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

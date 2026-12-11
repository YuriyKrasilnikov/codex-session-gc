# Copyright (c) 2026
# ruff: noqa: D100, D103, S101, PLC0415, SLF001

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation.download import HttpNotFoundError
from tests.test_compatibility_catalog import _fixture, _parse
from tools.compatibility import publication_genesis

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _Transport:
    def __init__(self, mode: str) -> None:
        self.mode = mode

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        assert deadline > 0
        if url.endswith("/pages"):
            if self.mode == "missing_site":
                raise HttpNotFoundError
            value = {
                "build_type": "workflow",
                "html_url": "https://yuriykrasilnikov.github.io/codex-session-gc/",
            }
        elif "/deployments?" in url:
            value = [{"id": 1}] if self.mode == "prior" else []
        else:
            if self.mode == "timeout":
                raise TimeoutError
            raise HttpNotFoundError
        raw = json.dumps(value).encode()
        assert len(raw) <= limit
        sink(raw)


def _observe(mode: str, catalog: object, event: str) -> None:
    async def run() -> None:
        await publication_genesis.observe_genesis(
            _Transport(mode),
            CatalogLimits(asyncio.get_running_loop().time() + 10),
            catalog,
            event=event,
            latest_success=None,  # type: ignore[arg-type]
        )

    asyncio.run(run())


def test_only_exact_manual_genesis_with_configured_empty_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = _parse(_fixture()[0])
    monkeypatch.setattr(publication_genesis, "GENESIS_SHA256", catalog.sha256)
    _observe("empty", catalog, "workflow_dispatch")
    with pytest.raises(publication_genesis.GenesisUnavailableError):
        _observe("empty", catalog, "push")
    with pytest.raises(publication_genesis.GenesisUnavailableError):
        _observe("prior", catalog, "workflow_dispatch")
    with pytest.raises(HttpNotFoundError):
        _observe("missing_site", catalog, "workflow_dispatch")
    with pytest.raises(TimeoutError):
        _observe("timeout", catalog, "workflow_dispatch")


def test_predeploy_reuses_exact_prepare_genesis_after_own_deployment_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
    from codex_session_gc.installation.discovery import Release
    from tools.compatibility import publication
    from tools.compatibility.publication_stage import StageFiles
    from tools.tests.test_publication_candidate import _write

    document, record = _fixture()
    _write(tmp_path, document, record)
    catalog, _ = publication.load_candidate(tmp_path, None)
    monkeypatch.setattr(publication, "GENESIS_SHA256", catalog.sha256)
    deployments: list[str] = []
    genesis_checks: list[object] = []

    async def noop(*_args: object, **_kwargs: object) -> None:
        return None

    async def no_previous(*_args: object) -> None:
        return None

    async def no_visible(*_args: object) -> None:
        raise HttpNotFoundError

    async def genesis(*_args: object, **_kwargs: object) -> publication_genesis.GenesisObservation:
        assert deployments == []
        genesis_checks.append(True)
        return publication_genesis.GenesisObservation(
            "https://yuriykrasilnikov.github.io/codex-session-gc/", "workflow", 0, 404
        )

    async def latest(*_args: object, **_kwargs: object) -> Release:
        return Release(
            "v0.8.0",
            "0.8.0",
            "fixed",
            ArtifactIdentity("b" * 64, 1),
            SourceIdentity("a" * 40, "refs/heads/main"),
        )

    monkeypatch.setattr(publication, "_check_checkout", noop)
    monkeypatch.setattr(publication, "_current_source", noop)
    monkeypatch.setattr(publication, "preflight_gh", noop)
    monkeypatch.setattr(publication, "latest_success", no_previous)
    monkeypatch.setattr(publication, "discover_catalog_attempt", no_visible)
    monkeypatch.setattr(publication, "observe_genesis", genesis)
    monkeypatch.setattr(publication, "discover_release", latest)

    async def run() -> None:
        prepared = await publication._observe(
            tmp_path, "a" * 40, "workflow_dispatch", tmp_path / "gh", tmp_path, 123, 1
        )
        observations = prepared[4]
        stage = StageFiles(
            catalog.raw, b"badge", b"page", publication._observation_bytes(observations)
        )
        deployments.append("the current github-pages environment job")
        checked = await publication._observe(
            tmp_path,
            "a" * 40,
            "workflow_dispatch",
            tmp_path / "gh",
            tmp_path,
            123,
            1,
            genesis_stage=stage,
        )
        assert checked[4] == observations
        with pytest.raises(publication.PublicationError):
            await publication._observe(
                tmp_path,
                "a" * 40,
                "workflow_dispatch",
                tmp_path / "gh",
                tmp_path,
                124,
                1,
                genesis_stage=stage,
            )

    asyncio.run(run())
    assert len(genesis_checks) == 1

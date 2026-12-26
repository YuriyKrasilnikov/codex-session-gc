# Copyright (c) 2026
# ruff: noqa: D100, D103, S101, PLC0415, SLF001

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation.download import HttpNotFoundError
from codex_session_gc.installation.process import OwnedProcessError, ProcessFailure
from tests.test_compatibility_catalog import _fixture, _parse
from tools.compatibility import publication_genesis
from tools.compatibility.publication_candidate import load_candidate

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _Transport:
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.requests: list[str] = []

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        assert deadline > 0
        self.requests.append(url)
        if url.endswith("/pages"):
            msg = "Pages settings must not be fetched anonymously"
            raise AssertionError(msg)
        if "/deployments?" in url:
            value = [{"id": 1}] if self.mode == "prior" else []
        else:
            if self.mode == "timeout":
                raise TimeoutError
            raise HttpNotFoundError
        raw = json.dumps(value).encode()
        assert len(raw) <= limit
        sink(raw)


def test_only_exact_manual_genesis_with_authenticated_site_and_public_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = _parse(_fixture()[0])
    monkeypatch.setattr(publication_genesis, "GENESIS_SHA256", catalog.sha256)
    mode = "empty"
    token = "test-token"  # noqa: S105
    calls: list[list[str]] = []

    async def fake_owned(
        command: list[str],
        *,
        cwd: Path,
        environment: dict[str, str],
        limits: object,
    ) -> bytes:
        assert command == [
            str(tmp_path / "gh"),
            "api",
            "--hostname",
            "github.com",
            "repos/YuriyKrasilnikov/codex-session-gc/pages",
        ]
        assert cwd == tmp_path
        assert environment["GH_TOKEN"] == token
        assert token not in command
        assert limits is not None
        calls.append(command)
        if mode == "auth_failure":
            raise OwnedProcessError(ProcessFailure.FAILED)
        return json.dumps(
            {
                "build_type": "workflow",
                "html_url": "https://yuriykrasilnikov.github.io/codex-session-gc/",
            }
        ).encode()

    monkeypatch.setattr(publication_genesis, "run_owned", fake_owned)

    def observe(transport: _Transport, event: str) -> None:
        async def run() -> None:
            await publication_genesis.observe_genesis(
                transport,
                CatalogLimits(asyncio.get_running_loop().time() + 10),
                catalog,
                event=event,
                latest_success=None,
                trusted_gh=tmp_path / "gh",
                token=token,
                scratch=tmp_path,
            )

        asyncio.run(run())

    transport = _Transport("empty")
    observe(transport, "workflow_dispatch")
    assert len(calls) == 1
    assert len(transport.requests) == len(("deployments", "current"))
    assert "/deployments?" in transport.requests[0]
    assert transport.requests[1].endswith("/current.json")
    with pytest.raises(publication_genesis.GenesisUnavailableError):
        observe(_Transport("empty"), "push")
    with pytest.raises(publication_genesis.GenesisUnavailableError):
        observe(_Transport("prior"), "workflow_dispatch")
    with pytest.raises(TimeoutError):
        observe(_Transport("timeout"), "workflow_dispatch")
    mode = "auth_failure"
    no_fallback = _Transport("empty")
    with pytest.raises(OwnedProcessError):
        observe(no_fallback, "workflow_dispatch")
    assert no_fallback.requests == []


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
    catalog, _ = load_candidate(tmp_path, None)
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
    monkeypatch.setattr(publication, "resolve_released_version", latest)

    async def run() -> None:
        prepared = await publication._observe(
            tmp_path, "a" * 40, "workflow_dispatch", tmp_path / "gh", tmp_path, 123, 1, "test-token"
        )
        observations = prepared[4]
        stage = StageFiles(
            catalog.raw,
            b"badge",
            b"page",
            b"home",
            b"guides",
            publication._observation_bytes(observations),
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
            "test-token",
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
                "test-token",
                genesis_stage=stage,
            )

    asyncio.run(run())
    assert len(genesis_checks) == 1

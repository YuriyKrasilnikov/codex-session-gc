# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from tools.compatibility import publication_assembly
from tools.compatibility.publication_assembly import (
    AssemblyRun,
    AssemblyRunError,
    observe_assembly_run,
)
from tools.compatibility.publication_candidate import PublicationInputError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _Transport:
    def __init__(self, scenario: str) -> None:
        self.scenario = scenario

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        assert deadline > 0
        if "/jobs?" in url:
            jobs = [
                {
                    "name": name,
                    "run_id": 123,
                    "head_sha": "a" * 40,
                    "status": "completed",
                    "conclusion": "success",
                }
                for name in (
                    "Qualified native and installed artifacts",
                    "Attest qualified assembly (bundle)",
                )
            ]
            if self.scenario == "missing_job":
                jobs.pop()
            if self.scenario == "unrelated_skipped":
                jobs.append({"name": "Other", "status": "completed", "conclusion": "skipped"})
            value = {"jobs": jobs, "total_count": len(jobs)}
        else:
            value = {
                "id": 123,
                "run_attempt": 1,
                "head_sha": "a" * 40,
                "head_branch": "main",
                "event": "workflow_dispatch" if self.scenario == "event" else "push",
                "status": "completed",
                "conclusion": "success",
                "path": ".github/workflows/artifacts.yml",
                "repository": {"id": 1432041493, "owner": {"id": 30294585}},
            }
        raw = json.dumps(value).encode()
        assert len(raw) <= limit
        sink(raw)


async def _observe(scenario: str) -> AssemblyRun:
    return await observe_assembly_run(
        _Transport(scenario),
        CatalogLimits(asyncio.get_running_loop().time() + 10),
        run_id=123,
        run_attempt=1,
        source_commit="a" * 40,
    )


@pytest.mark.parametrize("scenario", ["success", "unrelated_skipped"])
def test_assembly_run_accepts_only_required_successes(scenario: str) -> None:
    run = asyncio.run(_observe(scenario))
    assert run.artifact_name == "matched-artifacts-123-1"


@pytest.mark.parametrize("scenario", ["event", "missing_job"])
def test_assembly_run_refuses_wrong_event_or_missing_job(scenario: str) -> None:
    with pytest.raises(AssemblyRunError):
        asyncio.run(_observe(scenario))


def test_standard_gh_uses_fixed_run_and_bundle_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = asyncio.run(_observe("success"))
    archive_dir = tmp_path / "archive"
    bundle_dir = tmp_path / "bundle"
    archive_dir.mkdir()
    bundle_dir.mkdir()
    token = "test-token"  # noqa: S105
    calls = []

    async def fake_owned(
        command: list[str], *, cwd: Path, environment: dict[str, str], limits: object
    ) -> bytes:
        assert limits is not None
        assert token not in command
        assert environment["GH_TOKEN"] == token
        calls.append(command)
        if command[1:3] == ["run", "download"]:
            (cwd / "codex-session-gc-0.9.0-linux-x86_64.tar.gz").write_bytes(b"assembly")
        else:
            digest = hashlib.sha256(b"assembly").hexdigest()
            (cwd / f"sha256:{digest}.jsonl").write_bytes(b"synthetic bundle")
        return b""

    monkeypatch.setattr(publication_assembly, "run_owned", fake_owned)

    async def acquire() -> None:
        limits = CatalogLimits(asyncio.get_running_loop().time() + 10)
        archive = await publication_assembly.download_assembly_artifact(
            run,
            archive_dir,
            version="0.9.0",
            trusted_gh=tmp_path / "gh",
            token=token,
            limits=limits,
        )
        archive_info = archive.stat()
        os.utime(archive, ns=(1_000_000_000, archive_info.st_mtime_ns))
        identity, bundle, bundle_identity = await publication_assembly.download_assembly_bundle(
            archive, bundle_dir, trusted_gh=tmp_path / "gh", token=token, limits=limits
        )
        assert identity.sha256 == hashlib.sha256(b"assembly").hexdigest()
        assert bundle.read_bytes() == b"synthetic bundle"
        assert bundle_identity.size == len(b"synthetic bundle")

    asyncio.run(acquire())
    assert "matched-artifacts-123-1" in calls[0]
    assert calls[1][1:3] == ["attestation", "download"]


def test_windows_bundle_name_is_not_accepted_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Linux output identity cannot silently use a different filename."""
    artifact = tmp_path / "assembly.tar.gz"
    artifact.write_bytes(b"assembly")
    destination = tmp_path / "bundle"
    destination.mkdir()

    async def fake_owned(
        command: list[str], *, cwd: Path, environment: dict[str, str], limits: object
    ) -> bytes:
        assert command[1:3] == ["attestation", "download"]
        assert environment["GH_TOKEN"]
        assert limits is not None
        digest = hashlib.sha256(b"assembly").hexdigest()
        (cwd / f"sha256-{digest}.jsonl").write_bytes(b"wrong platform name")
        return b""

    monkeypatch.setattr(publication_assembly, "run_owned", fake_owned)

    token = "test-token"  # noqa: S105

    async def acquire() -> None:
        await publication_assembly.download_assembly_bundle(
            artifact,
            destination,
            trusted_gh=tmp_path / "gh",
            token=token,
            limits=CatalogLimits(asyncio.get_running_loop().time() + 10),
        )

    with pytest.raises(PublicationInputError):
        asyncio.run(acquire())

# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.catalog import parse_catalog
from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation import provenance
from tests import test_installation_payload
from tools.compatibility import publication, publication_assembly, publication_visibility
from tools.compatibility.publication_assembly import (
    AssemblyRun,
    AssemblyRunError,
    observe_assembly_run,
)
from tools.compatibility.publication_candidate import PublicationInputError
from tools.compatibility.publication_views import prove_assembly
from tools.tests import test_publication_views
from tools.tests.test_publication_views import _candidate, _catalog_fixture
from tools.tests.test_publication_visibility import listing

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
                    "run_attempt": 1,
                    "head_sha": "a" * 40,
                    "status": "completed",
                    "conclusion": "success",
                }
                for name in (
                    "Qualified native and installed artifacts",
                    "Attest qualified assembly (bundle)",
                )
            ]
            if self.scenario == "omitted":
                for job in jobs:
                    job.pop("run_attempt")
            if self.scenario == "conflict":
                jobs[0]["run_attempt"] = 2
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
                "run_started_at": (
                    datetime.now(UTC) - timedelta(days=4 if self.scenario == "too_old" else 0)
                ).isoformat(),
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


@pytest.mark.parametrize("scenario", ["success", "unrelated_skipped", "omitted"])
def test_assembly_run_accepts_only_required_successes(scenario: str) -> None:
    run = asyncio.run(_observe(scenario))
    assert run.artifact_name == "matched-artifacts-123-1"


@pytest.mark.parametrize("scenario", ["event", "missing_job", "too_old", "conflict"])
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


def _acquisition(
    monkeypatch: pytest.MonkeyPatch, archive: bytes, scenario: str, calls: list[str]
) -> None:
    name = "matched-artifacts-123-1"

    async def owned(
        command: list[str], *, cwd: Path, environment: dict[str, str], limits: object
    ) -> bytes:
        assert limits is not None
        calls.append(command[1])
        if command[1] == "api":
            assert environment["HOME"] == str(cwd)
            (cwd / "cli-state").touch()
            if scenario == "expired":
                return listing(name, age=3)
            if len(calls) == 1:
                return b'{"total_count":0,"artifacts":[]}'
            return listing(name)
        if command[1] == "run":
            assert name in command
            (cwd / "codex-session-gc-0.4.2-linux-x86_64.tar.gz").write_bytes(
                archive + (b"x" if scenario == "changed" else b"")
            )
        else:
            digest = hashlib.sha256(archive + (b"x" if scenario == "changed" else b"")).hexdigest()
            (cwd / f"sha256:{digest}.jsonl").write_bytes(b"synthetic evidence")
        return b""

    async def certificate(*_args: object, **_kwargs: object) -> bytes:
        attempt = 2 if scenario == "wrong_attempt" else 1
        cert = {
            "sourceRepositoryIdentifier": "1432041493",
            "sourceRepositoryOwnerIdentifier": "30294585",
            "sourceRepositoryDigest": "a" * 40,
            "sourceRepositoryRef": "refs/heads/main",
            "runnerEnvironment": "github-hosted",
            "buildConfigURI": f"https://github.com/{provenance.SIGNER_WORKFLOW}@refs/heads/main",
            "runInvocationURI": f"https://github.com/{provenance.REPOSITORY}/actions/runs/123/attempts/{attempt}",
        }
        statement = {
            "predicateType": provenance.PREDICATE_TYPE,
            "subject": [{"digest": {"sha256": hashlib.sha256(archive).hexdigest()}}],
        }
        return json.dumps(
            [{"verificationResult": {"signature": {"certificate": cert}, "statement": statement}}]
        ).encode()

    monkeypatch.setattr(publication_visibility, "run_owned", owned)
    monkeypatch.setattr(publication_assembly, "run_owned", owned)
    monkeypatch.setattr(provenance, "_run_verifier", certificate)


def _setup_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str, calls: list[str]
) -> tuple[bytes, str]:
    stable = tmp_path / "stable"
    stable.mkdir()
    released, _, _ = _candidate(stable, monkeypatch)
    current = prove_assembly(released)
    with monkeypatch.context() as scoped:
        scoped.setattr(test_installation_payload, "VERSION", "0.4.2")
        scoped.setattr(test_publication_views, "VERSION", "0.4.2")
        for key in ("ROOT", "WHEEL"):
            scoped.setattr(
                test_installation_payload,
                key,
                getattr(test_installation_payload, key).replace("0.4.1", "0.4.2"),
            )
        staged, manifest, execution = _candidate(tmp_path, scoped)
    staged.lease.close()
    archive = (tmp_path / "synthetic-assembly.tar.gz").read_bytes()
    document, record = _catalog_fixture(manifest, execution)
    document["consumers"][0]["version"] = "0.4.2"
    catalog = parse_catalog(json.dumps(document).encode())

    async def observe(*_args: object) -> tuple[object, ...]:
        return (
            catalog,
            {hashlib.sha256(record).hexdigest(): record},
            None,
            released.release,
            {},
            CatalogLimits(asyncio.get_running_loop().time() + 30),
            _Transport("success"),
            {released.release.version: released.release, "0.4.2": None},
        )

    async def stable_proof(*_args: object, **_kwargs: object) -> object:
        return current

    async def immediate(_seconds: float) -> None:
        return None

    monkeypatch.setattr(publication, "_observe", observe)
    monkeypatch.setattr(publication, "verify_released_assembly", stable_proof)
    monkeypatch.setattr(asyncio, "sleep", immediate)
    _acquisition(monkeypatch, archive, scenario, calls)
    return archive, manifest


@pytest.mark.parametrize(
    "scenario", ["pending", "qualified", "expired", "changed", "wrong_attempt"]
)
def test_preparation_requires_exact_staged_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    """A push cannot sign, while dispatch must prove the exact archive and invocation."""
    calls: list[str] = []
    archive, manifest = _setup_dispatch(tmp_path, monkeypatch, scenario, calls)
    event = "push" if scenario == "pending" else "workflow_dispatch"
    monkeypatch.setattr(
        publication,
        "_environment",
        lambda: (tmp_path, "b" * 40, 55, 1, event, tmp_path / "gh", "fixture"),
    )
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    stage = tmp_path / "stage"
    args = ["publication", "prepare", "--stage", str(stage)]
    if scenario != "pending":
        args.extend(["--assembly-run-id", "123", "--assembly-run-attempt", "1"])
    monkeypatch.setattr("sys.argv", args)
    if scenario == "pending":
        with pytest.raises(SystemExit) as exc:
            publication.main()
        assert exc.value.code != 0
        assert "Admission pending" in summary.read_text()
        assert not calls
    elif scenario == "qualified":
        monkeypatch.setattr(publication, "prepare_guides", lambda *_args: b"{}")
        publication.main()
        observed = json.loads((stage / "observations.json").read_bytes())
        expiry = datetime.fromisoformat(observed["assembly"].pop("expires_at"))
        assert (
            datetime.now(UTC) + timedelta(hours=1)
            < expiry
            <= datetime.now(UTC) + timedelta(hours=2)
        )
        assert observed["assembly"] == {
            "artifact_id": 14,
            "run_id": 123,
            "run_attempt": 1,
            "source_commit": "a" * 40,
            "manifest": manifest,
            "archive": {"sha256": hashlib.sha256(archive).hexdigest(), "size": len(archive)},
        }
        assert calls == ["api", "api", "run", "attestation"]
        return
    elif scenario == "expired":
        with pytest.raises(publication_visibility.ArtifactEvidenceError, match="expired"):
            publication.main()
        assert calls == ["api"]
    else:
        with pytest.raises(provenance.ProvenanceRefusalError):
            publication.main()
    assert not stage.exists()


def test_download_preserves_unexpected_contents(tmp_path: Path) -> None:
    """Reject a populated archive destination without clearing existing files."""
    marker = tmp_path / "existing"
    marker.write_bytes(b"keep")

    async def download() -> None:
        await publication_assembly.download_assembly_artifact(
            await _observe("success"),
            tmp_path,
            version="0.4.2",
            trusted_gh=tmp_path / "gh",
            token=tmp_path.name,
            limits=CatalogLimits(asyncio.get_running_loop().time() + 10),
        )

    with pytest.raises(AssemblyRunError, match="acquisition input"):
        asyncio.run(download())
    assert marker.read_bytes() == b"keep"

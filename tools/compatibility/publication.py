# Copyright (c) 2026

"""Prepare, check and read back one compatibility Pages publication."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import parse_catalog
from codex_session_gc.compatibility.discovery import (
    API_BASE,
    CatalogLimits,
    _object,
    discover_catalog_attempt,
)
from codex_session_gc.compatibility.verification import inspect_catalog_attempt
from codex_session_gc.installation.discovery import discover_release
from codex_session_gc.installation.download import HttpNotFoundError, HttpsTransport
from codex_session_gc.installation.process import ProcessLimits, run_owned
from codex_session_gc.installation.provenance import (
    REPOSITORY,
    VERIFIER_OUTPUT_LIMIT,
    CatalogVerification,
    preflight_gh,
    verify_catalog_artifact,
)
from tools.compatibility.publication_admission import _same_consumer, validate_consumer_assemblies
from tools.compatibility.publication_assembly import _environment as artifact_environment
from tools.compatibility.publication_assembly import observe_assembly_run
from tools.compatibility.publication_candidate import _read, load_candidate
from tools.compatibility.publication_documents import guide_paths, prepare_guides, unpack_guides
from tools.compatibility.publication_files import write_prepared_generation
from tools.compatibility.publication_floor import (
    GENESIS_SHA256,
    validate_floors,
    validate_genesis_recovery,
)
from tools.compatibility.publication_genesis import (
    observe_genesis,
    validate_genesis_observation,
)
from tools.compatibility.publication_history import latest_success
from tools.compatibility.publication_overlap import OverlapReader, generations, inventory, restore
from tools.compatibility.publication_readback import observe_mutable, readback_generation
from tools.compatibility.publication_releases import (
    resolve_released_version,
    verify_released_assembly,
    verify_staged_assembly,
)
from tools.compatibility.publication_stage import StageFiles, read_stage, write_stage
from tools.compatibility.publication_views import render_views
from tools.compatibility.publication_visibility import (
    ArtifactObservation,
    ArtifactPendingError,
    ArtifactRequest,
    await_artifact,
)

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog, CatalogConsumer
    from codex_session_gc.installation.discovery import Release
    from tools.compatibility.publication_views import ProvenAssembly, ReleasedAssembly


class PublicationError(ValueError):
    """The intended publication cannot be established from current evidence."""


class SupersededSourceError(PublicationError):
    """A fresh main observation names another valid commit."""


class PublicationPendingError(PublicationError):
    """A new unreleased consumer awaits its exact assembly inputs."""


def _fail(message: str) -> NoReturn:
    raise PublicationError(message)


def _pending() -> NoReturn:
    message = (
        "Admission pending: dispatch this workflow with the exact assembly "
        "run ID and attempt before its artifacts expire. No catalog was signed."
    )
    raise PublicationPendingError(message)


def _environment() -> tuple[Path, str, int, int, str, Path, str]:
    workspace = Path(os.environ.get("GITHUB_WORKSPACE", ""))
    commit = os.environ.get("GITHUB_SHA", "")
    run_raw, attempt_raw = (
        os.environ.get("GITHUB_RUN_ID", ""),
        os.environ.get("GITHUB_RUN_ATTEMPT", ""),
    )
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    token = os.environ.get("GH_TOKEN", "")
    gh_path = shutil.which("gh")
    if (
        not workspace.is_absolute()
        or not workspace.is_dir()
        or workspace.is_symlink()
        or re.fullmatch(r"[0-9a-f]{40}", commit) is None
        or re.fullmatch(r"[1-9][0-9]*", run_raw) is None
        or re.fullmatch(r"[1-9][0-9]*", attempt_raw) is None
        or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
        or os.environ.get("GITHUB_REF") != "refs/heads/main"
        or event not in ("push", "workflow_dispatch")
        or not token
        or "\n" in token
        or "\r" in token
        or gh_path is None
    ):
        _fail("The fixed trusted-main publication context is unavailable.")
    return workspace, commit, int(run_raw), int(attempt_raw), event, Path(gh_path), token


async def _current_source(transport: HttpsTransport, limits: CatalogLimits, commit: str) -> None:
    ref = await _object(transport, f"{API_BASE}/git/ref/heads/main", limits)
    obj = ref.get("object")
    if (
        ref.get("ref") != "refs/heads/main"
        or not isinstance(obj, dict)
        or obj.get("type") != "commit"
        or not isinstance(obj.get("sha"), str)
        or re.fullmatch(r"[0-9a-f]{40}", obj["sha"]) is None
    ):
        _fail("Current main source is unavailable.")
    if obj["sha"] != commit:
        msg = "Publisher source superseded on main. Check the replacement publication."
        raise SupersededSourceError(msg)


async def _check_checkout(root: Path, commit: str, scratch: Path, limits: CatalogLimits) -> None:
    git = shutil.which("git")
    if git is None:
        _fail("Git is unavailable.")
    output = await run_owned(
        [git, "rev-parse", "HEAD"],
        cwd=root,
        environment={"PATH": "/usr/bin:/bin", "HOME": str(scratch)},
        limits=ProcessLimits(limits.remaining(), 1024),
    )
    if output.strip().decode("ascii") != commit:
        _fail("Checkout does not match the publisher source.")


async def _observe(  # noqa: PLR0913, PLR0917
    root: Path,
    commit: str,
    event: str,
    gh: Path,
    scratch: Path,
    publication_run_id: int,
    publication_run_attempt: int,
    token: str,
    *,
    genesis_stage: StageFiles | None = None,
) -> tuple[
    Catalog,
    dict[str, bytes],
    Catalog | None,
    Release,
    dict[str, object],
    CatalogLimits,
    HttpsTransport,
    dict[str, Release | None],
]:
    limits = CatalogLimits(asyncio.get_running_loop().time() + 900)
    channel = HttpsTransport(purpose="compatibility", publisher_token=token)
    releases = HttpsTransport(publisher_token=token)
    await _check_checkout(root, commit, scratch, limits)
    await _current_source(channel, limits, commit)
    await preflight_gh(
        gh, scratch, ProcessLimits(limits.remaining(), VERIFIER_OUTPUT_LIMIT), require_bundle=True
    )
    candidate = parse_catalog(_read(root / "compatibility/catalog.json", MANIFEST_MAX_BYTES))
    previous = await latest_success(channel, limits)
    authenticated = None
    genesis_observation = None
    try:
        visible = await discover_catalog_attempt(channel, limits)
    except HttpNotFoundError:
        if previous is not None:
            _fail("A prior publication exists but the visible locator is unavailable.")
        if genesis_stage is None:
            genesis_observation = await observe_genesis(
                channel,
                limits,
                candidate,
                event=event,
                latest_success=None,
                trusted_gh=gh,
                token=token,
                scratch=scratch,
            )
        else:
            observed = json.loads(genesis_stage.observations)
            if (
                not isinstance(observed, dict)
                or _observation_bytes(observed) != genesis_stage.observations
                or observed.get("publisher_source") != commit
                or observed.get("catalog_sha256") != candidate.sha256
                or observed.get("catalog_revision") != candidate.revision
                or genesis_stage.catalog != candidate.raw
                or candidate.sha256 != GENESIS_SHA256
                or candidate.revision != 1
                or event != "workflow_dispatch"
                or observed.get("publication_run_id") != publication_run_id
                or observed.get("publication_run_attempt") != publication_run_attempt
            ):
                _fail("The stage does not preserve this run's exact genesis observation.")
            genesis_observation = validate_genesis_observation(observed.get("genesis"))
        floor = None
    else:
        authenticated = await inspect_catalog_attempt(visible, gh, channel, limits)
        if visible.job_outcome == "publication_pending":
            _fail("Publication readback is still pending. Inspect its outcome before retrying.")
        if visible.job_outcome == "success" and (
            previous is None
            or (previous.run_id, previous.run_attempt) != (visible.run_id, visible.run_attempt)
        ):
            _fail("Visible publication and successful history disagree. Wait for convergence.")
        floor = (
            validate_genesis_recovery(candidate, authenticated)
            if previous is None
            else validate_floors(candidate, previous.catalog, authenticated)
        )
    catalog, records = load_candidate(root, floor)
    latest = await discover_release(
        releases,
        "latest",
        max_metadata_bytes=MANIFEST_MAX_BYTES,
        network_seconds=limits.remaining(),
    )
    releases_by_version: dict[str, Release | None] = {}
    for version in sorted({item.version for item in catalog.consumers} | {latest.version}):
        release = await resolve_released_version(releases, version, limits)
        releases_by_version[version] = release
    if genesis_stage is None:
        reader = OverlapReader(gh, scratch, artifact_environment(scratch, token), channel, limits)
        overlap = (
            [] if previous is None else [asdict(item) for item in await reader.acquire(previous)]
        )
    else:
        overlap = json.loads(genesis_stage.observations)["overlap"]
    observations: dict[str, object] = {
        "overlap": overlap,
        "mutable": {}
        if authenticated is None
        else await observe_mutable(channel, authenticated, limits),
        "releases": {v: None if r is None else asdict(r) for v, r in releases_by_version.items()},
        "format": "codex-session-gc-publication-observations-v1",
        "publisher_source": commit,
        "publication_run_id": publication_run_id,
        "publication_run_attempt": publication_run_attempt,
        "genesis": None if genesis_observation is None else asdict(genesis_observation),
        "catalog_sha256": catalog.sha256,
        "catalog_revision": catalog.revision,
        "latest": asdict(latest),
        "previous": None
        if previous is None
        else {
            "run_id": previous.run_id,
            "run_attempt": previous.run_attempt,
            "source_commit": previous.source_commit,
            "completed": previous.completed.isoformat(),
            "catalog_sha256": previous.catalog.sha256,
            "catalog_revision": previous.catalog.revision,
        },
        "visible": None
        if authenticated is None
        else {
            "run_id": authenticated.attempt.run_id,
            "run_attempt": authenticated.attempt.run_attempt,
            "job_id": authenticated.attempt.job_id,
            "bundle": asdict(authenticated.attempt.bundle),
            "source_commit": authenticated.attempt.source.commit,
            "job_outcome": authenticated.attempt.job_outcome.value,
            "catalog_sha256": authenticated.catalog.sha256,
            "catalog_revision": authenticated.catalog.revision,
        },
    }
    return (
        catalog,
        records,
        None if previous is None else previous.catalog,
        latest,
        observations,
        limits,
        channel,
        releases_by_version,
    )


def _admission_inputs(
    missing: list[CatalogConsumer],
    by_version: dict[str, ProvenAssembly],
    event: str,
    run_id: int | None,
    run_attempt: int | None,
) -> tuple[int, int]:
    if any(item.version in by_version for item in missing):
        _fail("A released consumer conflicts with its verified assembly.")
    if len(missing) != 1:
        _fail("Only one new unreleased consumer can be admitted at a time.")
    if event == "push" and run_id is None and run_attempt is None:
        _pending()
    if run_id is None or run_attempt is None or event != "workflow_dispatch":
        _fail("A newly admitted consumer requires its exact assembly run and attempt.")
    return run_id, run_attempt


async def _prepare(  # noqa: PLR0913, PLR0917
    root: Path,
    commit: str,
    event: str,
    gh: Path,
    token: str,
    scratch: Path,
    run_id: int | None,
    run_attempt: int | None,
    publication_run_id: int,
    publication_run_attempt: int,
) -> tuple[
    Catalog,
    dict[str, bytes],
    tuple[ProvenAssembly, ...],
    ReleasedAssembly,
    list[ProvenAssembly],
    dict[str, object],
]:
    catalog, records, previous, latest, observations, limits, channel, releases = await _observe(
        root, commit, event, gh, scratch, publication_run_id, publication_run_attempt, token
    )
    proofs: list[ProvenAssembly] = []
    try:
        by_version = {}
        transport = HttpsTransport(publisher_token=token)
        for version, release in releases.items():
            if release is None:
                continue
            index = len(proofs)
            archive = scratch / f"released-{index}.tar.gz"
            bundle_dir = scratch / f"bundle-{index}"
            bundle_dir.mkdir(mode=0o700)
            proof = await verify_released_assembly(
                transport, release, archive, bundle_dir, trusted_gh=gh, token=token, limits=limits
            )
            proofs.append(proof)
            by_version[version] = proof
        latest_proof = by_version.get(latest.version)
        if latest_proof is None or latest_proof.assembly.release != latest:
            _fail("Latest release changed or its verified assembly is unavailable.")
        prior = (
            {} if previous is None else {item.manifest_sha256: item for item in previous.consumers}
        )
        missing = [
            consumer
            for consumer in catalog.consumers
            if not (
                consumer.manifest_sha256 in prior
                and _same_consumer(consumer, prior[consumer.manifest_sha256])
            )
            and not any(
                proof.identity.manifest_sha256 == consumer.manifest_sha256
                and proof.identity.execution == consumer.execution
                and proof.assembly.release.source == consumer.gc_source
                and proof.assembly.release.version == consumer.version
                for proof in proofs
            )
        ]
        if missing:
            run_id, run_attempt = _admission_inputs(missing, by_version, event, run_id, run_attempt)
            archive_dir, bundle_dir = scratch / "staged-assembly", scratch / "staged-bundle"
            archive_dir.mkdir(mode=0o700)
            bundle_dir.mkdir(mode=0o700)
            proof, artifact = await verify_staged_assembly(
                channel,
                run_id=run_id,
                run_attempt=run_attempt,
                source_commit=missing[0].gc_source.commit,
                version=missing[0].version,
                archive_dir=archive_dir,
                bundle_dir=bundle_dir,
                trusted_gh=gh,
                token=token,
                limits=limits,
            )
            proofs.append(proof)
            observations["assembly"] = {
                "run_id": run_id,
                "run_attempt": run_attempt,
                "source_commit": missing[0].gc_source.commit,
                "archive": asdict(proof.assembly.release.artifact),
                "manifest": proof.identity.manifest_sha256,
                "artifact_id": artifact.artifact_id,
                "expires_at": artifact.expires_at.isoformat(),
            }
        elif run_id is not None or run_attempt is not None:
            _fail("No new unreleased consumer matches the supplied assembly inputs.")
        validate_consumer_assemblies(catalog, previous, tuple(proofs))
        public = tuple(proof for proof in proofs if proof.assembly.release.asset_url)
    except BaseException:
        for proof in proofs:
            proof.assembly.lease.close()
        raise
    else:
        return catalog, records, public, latest_proof.assembly, proofs, observations


def _positive_optional(value: str | None) -> int | None:
    if value is None:
        return None
    if re.fullmatch(r"[1-9][0-9]*", value) is None:
        _fail("Assembly run inputs must be positive integers.")
    return int(value)


def _site_files(
    root: Path, site: Path, catalog_hash: str, run_id: int, attempt: int
) -> dict[str, Path]:
    base = site / "compatibility"
    return {
        "root_page": site / "index.html",
        **{path: site / path for path in guide_paths(root).values()},
        "current": base / "current.json",
        "catalog": base / "snapshots" / catalog_hash / "catalog.json",
        "bundle": base / "publications" / str(run_id) / str(attempt) / "catalog.sigstore.json",
        "badge": base / "badge.json",
        "page": base / "index.html",
    }


def _check_site_shape(site: Path, expected: dict[str, Path]) -> None:
    if not site.is_absolute() or site.is_symlink() or not site.is_dir():
        _fail("The prepared site is unavailable.")
    required = {path.relative_to(site) for path in expected.values()}
    directories = {parent for path in required for parent in path.parents if parent != Path()}
    actual_files: set[Path] = set()
    actual_directories: set[Path] = set()
    for path in site.rglob("*"):
        if path.is_symlink():
            _fail("The prepared site contains a symlink.")
        relative = path.relative_to(site)
        if path.is_dir():
            actual_directories.add(relative)
        elif path.is_file():
            actual_files.add(relative)
        else:
            _fail("The prepared site contains a nonregular entry.")
    if actual_files != required or actual_directories != directories:
        _fail("The prepared site contains missing or unexpected entries.")


def _observation_bytes(value: dict[str, object]) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _validate_stage_context(
    stage: StageFiles, root: Path, commit: str, run_id: int, attempt: int
) -> Catalog:
    catalog = parse_catalog(stage.catalog)
    if _read(root / "compatibility/catalog.json", MANIFEST_MAX_BYTES) != stage.catalog:
        _fail("The stage catalog differs from the current source.")
    try:
        observation = json.loads(stage.observations)
    except (ValueError, UnicodeError, RecursionError) as error:
        msg = "Stage observations are malformed."
        raise PublicationError(msg) from error
    if (
        not isinstance(observation, dict)
        or _observation_bytes(observation) != stage.observations
        or observation.get("publisher_source") != commit
        or observation.get("publication_run_id") != run_id
        or observation.get("publication_run_attempt") != attempt
        or observation.get("catalog_sha256") != catalog.sha256
        or observation.get("catalog_revision") != catalog.revision
    ):
        _fail("The stage observations do not match this source and catalog.")
    return catalog


async def _verify_stage_bundle(  # noqa: PLR0913, PLR0917
    stage: StageFiles,
    stage_path: Path,
    bundle_path: Path,
    catalog: Catalog,
    commit: str,
    run_id: int,
    attempt: int,
    gh: Path,
) -> bytes:
    bundle = _read(bundle_path, VERIFIER_OUTPUT_LIMIT)
    verification = CatalogVerification(
        ArtifactIdentity(catalog.sha256, catalog.size),
        ArtifactIdentity(hashlib.sha256(bundle).hexdigest(), len(bundle)),
        SourceIdentity(commit, "refs/heads/main"),
        run_id,
        attempt,
    )
    lease = await verify_catalog_artifact(
        stage_path / "catalog.json", bundle_path, verification, trusted_gh=gh, seconds=120
    )
    with lease:
        if lease.read(catalog.size + 1) != stage.catalog:
            _fail("The verified catalog differs from the stage.")
    return bundle


def _check_generation(
    root: Path,
    output: Path,
    site: Path,
    identity: tuple[str, int, int],
    retained_files: dict[str, str],
) -> None:
    digest, run_id, attempt = identity
    expected = _site_files(root, output, digest, run_id, attempt)
    actual = _site_files(root, site, digest, run_id, attempt)
    actual.update({name: site / "compatibility" / name for name in retained_files})
    _check_site_shape(site, actual)
    for name, digest in retained_files.items():
        if hashlib.sha256(_read(actual[name], MANIFEST_MAX_BYTES)).hexdigest() != digest:
            _fail("Retained content differs from the authenticated stage.")
    for key in expected:
        bound = VERIFIER_OUTPUT_LIMIT if key == "bundle" else MANIFEST_MAX_BYTES
        if _read(actual[key], bound) != _read(expected[key], bound):
            _fail("Prepared static generation differs from the prepared stage.")


def _stage_verified(
    path: Path,
    root: Path,
    commit: str,
    prepared: tuple[
        Catalog,
        dict[str, bytes],
        tuple[ProvenAssembly, ...],
        ReleasedAssembly,
        list[ProvenAssembly],
        dict[str, object],
    ],
) -> None:
    catalog, records, public, latest, proofs, observations = prepared
    try:
        badge, page, home = render_views(catalog, records, public, latest, commit)
        stage = StageFiles(
            catalog.raw,
            badge,
            page,
            home,
            prepare_guides(root, commit),
            _observation_bytes(observations),
        )
        stage_sha = write_stage(path, stage)
        sys.stdout.write(json.dumps({"stage_sha256": stage_sha}, separators=(",", ":")) + "\n")
    finally:
        for proof in proofs:
            with contextlib.suppress(OSError):
                proof.assembly.lease.close()


def _staged_artifact(observation: dict[str, object]) -> ArtifactObservation:
    identifier = observation.get("artifact_id")
    expiry = observation.get("expires_at")
    if type(identifier) is not int or identifier <= 0 or not isinstance(expiry, str):
        _fail("The staged assembly artifact identity or expiration is missing.")
    return ArtifactObservation(identifier, datetime.fromisoformat(expiry))


async def _recheck_assembly(
    assembly: dict[str, object],
    channel: HttpsTransport,
    limits: CatalogLimits,
    gh: Path,
    environment: dict[str, str],
) -> CatalogLimits:
    evidence = _staged_artifact(assembly)
    limits = evidence.bound(limits)
    run_id = assembly["run_id"]
    attempt = assembly["run_attempt"]
    source = assembly["source_commit"]
    if type(run_id) is not int or type(attempt) is not int or not isinstance(source, str):
        _fail("Staged assembly identity is invalid.")
    run = await observe_assembly_run(
        channel, limits, run_id=run_id, run_attempt=attempt, source_commit=source
    )
    fresh = await await_artifact(
        ArtifactRequest(run.run_id, run.artifact_name, run.source_commit, evidence.artifact_id),
        gh,
        Path(environment["HOME"]),
        environment,
        limits,
    )
    return fresh.bound(limits)


def _pages_request(
    identifier: str | None, run_id: int, attempt: int, commit: str
) -> ArtifactRequest:
    artifact_id = _positive_optional(identifier)
    if artifact_id is None:
        _fail("The Pages upload identity is unavailable.")
    return ArtifactRequest(
        run_id, f"github-pages-{run_id}-{attempt}", commit, artifact_id, retention_days=1
    )


async def _run(args: argparse.Namespace) -> None:  # noqa: C901, PLR0912
    root, commit, run_id, attempt, event, gh, token = _environment()
    assembly_id = _positive_optional(args.assembly_run_id)
    assembly_attempt = _positive_optional(args.assembly_run_attempt)
    if (assembly_id is None) != (assembly_attempt is None):
        _fail("Both assembly run and attempt are required together.")
    runner_temp = Path(os.environ.get("RUNNER_TEMP", ""))
    if not runner_temp.is_absolute() or not runner_temp.is_dir() or runner_temp.is_symlink():  # noqa: ASYNC240
        _fail("Runner temporary storage is unavailable.")
    with tempfile.TemporaryDirectory(prefix="gc-compat-publisher-", dir=runner_temp) as temp:
        scratch = Path(temp)
        if args.command == "await-pages":
            await await_artifact(
                _pages_request(args.pages_artifact_id, run_id, attempt, commit),
                gh,
                scratch,
                artifact_environment(scratch, token),
                CatalogLimits(asyncio.get_running_loop().time() + 180),
            )
            return
        if args.command == "prepare":
            prepared = await _prepare(
                root,
                commit,
                event,
                gh,
                token,
                scratch,
                assembly_id,
                assembly_attempt,
                run_id,
                attempt,
            )
            _stage_verified(args.stage, root, commit, prepared)
            return
        stage = read_stage(args.stage, args.stage_sha256)
        catalog = _validate_stage_context(stage, root, commit, run_id, attempt)
        staged = json.loads(stage.observations)
        retained = generations(staged)
        if any((entry.run_id, entry.attempt) == (run_id, attempt) for entry in retained):
            _fail("Publisher attempt already belongs to the retained site.")
        await _check_checkout(
            root, commit, scratch, CatalogLimits(asyncio.get_running_loop().time() + 120)
        )
        if args.command == "verify-stage":
            if "assembly" in staged:
                _staged_artifact(staged["assembly"]).bound(
                    CatalogLimits(asyncio.get_running_loop().time() + 120)
                )
            unpack_guides(root, stage.guides)
            return
        if args.command == "finalize":
            bundle_path = args.bundle
        else:
            bundle_path = _site_files(root, args.site, catalog.sha256, run_id, attempt)["bundle"]
        bundle = await _verify_stage_bundle(
            stage, args.stage, bundle_path, catalog, commit, run_id, attempt, gh
        )
        output = args.site if args.command == "finalize" else scratch / "expected-site"
        write_prepared_generation(
            output,
            catalog.raw,
            stage.badge,
            stage.index,
            stage.home,
            bundle,
            run_id,
            attempt,
            root=root,
            guides=stage.guides,
        )
        if args.command == "finalize":
            await restore(
                output / "compatibility",
                retained,
                HttpsTransport(purpose="compatibility"),
                CatalogLimits(asyncio.get_running_loop().time() + 300),
            )
        if args.command in ("predeploy", "readback"):
            _check_generation(
                root, output, args.site, (catalog.sha256, run_id, attempt), inventory(retained)
            )
        if args.command == "predeploy":
            *_, observations, limits, channel, _ = await _observe(
                root, commit, event, gh, scratch, run_id, attempt, token, genesis_stage=stage
            )
            if "assembly" in staged:
                limits = await _recheck_assembly(
                    staged["assembly"], channel, limits, gh, artifact_environment(scratch, token)
                )
                observations["assembly"] = staged["assembly"]
            if _observation_bytes(observations) != stage.observations:
                _fail("Source, release or publication floor changed before deployment.")
            await _current_source(channel, limits, commit)
            limits.remaining()
        if args.command == "readback":
            limits = CatalogLimits(asyncio.get_running_loop().time() + 900)
            await readback_generation(
                HttpsTransport(purpose="compatibility"),
                args.site,
                catalog_sha256=catalog.sha256,
                run_id=run_id,
                run_attempt=attempt,
                deadline=limits.deadline,
                retained=tuple(retained),
                mutable=staged["mutable"],
                source=commit,
            )


def main() -> None:
    """Run the explicitly selected publisher step without changing remote state."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("await-pages", "prepare", "verify-stage", "finalize", "predeploy", "readback"),
    )
    parser.add_argument("--pages-artifact-id")
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--stage-sha256")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--site", type=Path)
    parser.add_argument("--assembly-run-id")
    parser.add_argument("--assembly-run-attempt")
    args = parser.parse_args()
    if args.command != "await-pages" and args.stage is None:
        parser.error("--stage is required")
    if args.command not in ("prepare", "await-pages") and args.stage_sha256 is None:
        parser.error("--stage-sha256 is required")
    if args.command in ("finalize", "predeploy", "readback") and args.site is None:
        parser.error("--site is required")
    if args.command == "finalize" and args.bundle is None:
        parser.error("--bundle is required for finalize")
    try:
        asyncio.run(_run(args))
    except (PublicationPendingError, ArtifactPendingError, SupersededSourceError) as error:
        title = "Compatibility admission pending"
        if isinstance(error, SupersededSourceError):
            title = "Publication superseded"
        elif args.command == "await-pages":
            title = "Pages artifact pending"
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with Path(summary).open("a", encoding="utf-8") as output:
                output.write(f"## {title}\n\n{error}\n")
        sys.stderr.write(f"{error}\n")
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()

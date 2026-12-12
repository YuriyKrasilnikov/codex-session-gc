# Copyright (c) 2026

"""Render the public view from catalog decisions and verified release assemblies."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NoReturn

from codex_session_gc.artifacts.ustar import UstarReader
from codex_session_gc.compatibility.catalog import (
    validate_assessment,
    validate_record,
)
from codex_session_gc.compatibility.record import ExecutionIdentity
from codex_session_gc.installation.payload import _LeaseReader, _manifest_first
from codex_session_gc.installation.provenance import VerifiedArtifact
from tools.compatibility.publication_home import render_home
from tools.compatibility.publication_matrix import Build, render_matrix, summarize

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog, CatalogConsumer
    from codex_session_gc.installation.discovery import Release


class PublicationViewError(ValueError):
    """Public presentation cannot be bound to qualified release bytes."""


@dataclass(frozen=True, slots=True)
class ReleasedAssembly:
    """Release metadata paired with the verifier's live descriptor lease."""

    release: Release
    lease: VerifiedArtifact


_PROOF_TOKEN = object()


@dataclass(frozen=True, slots=True)
class ProvenAssembly:
    """Manifest facts tied to an open verified assembly lease."""

    assembly: ReleasedAssembly
    identity: AssemblyIdentity
    _token: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        """Require construction from a live, verified assembly."""
        if self._token is not _PROOF_TOKEN:
            _fail("An assembly proof requires the verified lease.")
        self.validate()

    def validate(self) -> None:
        """Refuse if the original verified descriptor is no longer valid."""
        self.assembly.lease.validate()
        if (
            self.assembly.lease.artifact_identity != self.assembly.release.artifact
            or self.assembly.lease.source_identity != self.assembly.release.source
        ):
            _fail("Assembly proof no longer matches its release.")


def _fail(message: str) -> NoReturn:
    raise PublicationViewError(message)


@dataclass(frozen=True, slots=True)
class AssemblyIdentity:
    """Facts from the manifest of one verified assembly."""

    manifest_sha256: str
    execution: ExecutionIdentity


def _manifest_identity(assembly: ReleasedAssembly) -> AssemblyIdentity:
    release, lease = assembly.release, assembly.lease
    if type(lease) is not VerifiedArtifact:
        _fail("A verified assembly lease is required.")
    if lease.artifact_identity != release.artifact or lease.source_identity != release.source:
        _fail("Release metadata and verified assembly identity differ.")
    with gzip.GzipFile(fileobj=io.BufferedReader(_LeaseReader(lease)), mode="rb") as compressed:
        _, raw, manifest = _manifest_first(UstarReader(compressed))
    lease.validate()
    if manifest.version != release.version:
        _fail("Release version and verified manifest differ.")
    try:
        source_provenance = manifest.raw["source_provenance"]
        if not isinstance(source_provenance, dict):
            _fail("Assembly native provenance is invalid.")
        current_inputs = source_provenance["current_delivery_inputs"]
        if not isinstance(current_inputs, dict):
            _fail("Assembly native inputs are invalid.")
        profile = manifest.raw["wheel_contract_sha256"]
        if not isinstance(profile, str):
            _fail("Assembly profile identity is invalid.")
        native_inputs = current_inputs["manifest_sha256"]
        if not isinstance(native_inputs, str):
            _fail("Assembly native input identity is invalid.")
        execution = ExecutionIdentity(
            manifest.files["codex-session-gc-native"].sha256, profile, native_inputs
        )
    except (KeyError, TypeError, ValueError) as error:
        msg = "Assembly execution identity is unavailable."
        raise PublicationViewError(msg) from error
    return AssemblyIdentity(hashlib.sha256(raw).hexdigest(), execution)


def prove_assembly(assembly: ReleasedAssembly) -> ProvenAssembly:
    """Read manifest identities once and retain their verified descriptor lease."""
    return ProvenAssembly(assembly, _manifest_identity(assembly), _PROOF_TOKEN)


def _consumer_matches(
    consumer: CatalogConsumer, assembly: ReleasedAssembly, identity: AssemblyIdentity
) -> bool:
    return (
        consumer.manifest_sha256 == identity.manifest_sha256
        and consumer.execution == identity.execution
        and consumer.version == assembly.release.version
        and consumer.gc_source == assembly.release.source
    )


def render_views(  # noqa: C901
    catalog: Catalog,
    records: dict[str, bytes],
    assemblies: tuple[ProvenAssembly, ...],
    latest: ReleasedAssembly,
    publisher_source: str,
) -> tuple[bytes, bytes, bytes]:
    """Render the Codex version badge, released-consumer matrix and project home.

    Each assembly must already have passed provenance verification. The caller is
    responsible for resolving `latest` from GitHub's current stable release and
    for qualifying catalog consumers independently before signing the catalog.
    """
    if re.fullmatch(r"[0-9a-f]{40}", publisher_source) is None:
        _fail("Publisher source commit is invalid.")
    identities: dict[str, tuple[ReleasedAssembly, AssemblyIdentity]] = {}
    for proof in assemblies:
        if type(proof) is not ProvenAssembly:
            _fail("A verified assembly proof is required.")
        proof.validate()
        assembly, identity = proof.assembly, proof.identity
        expected_url = (
            "https://github.com/YuriyKrasilnikov/codex-session-gc/releases/download/"
            f"v{assembly.release.version}/codex-session-gc-{assembly.release.version}"
            "-linux-x86_64.tar.gz"
        )
        if (
            assembly.release.tag != f"v{assembly.release.version}"
            or assembly.release.asset_url != expected_url
        ):
            _fail("Public presentation requires a resolved stable release asset.")
        if identity.manifest_sha256 in identities:
            _fail("Duplicate released manifest identity.")
        identities[identity.manifest_sha256] = (assembly, identity)
    latest_candidates = [
        manifest
        for manifest, (assembly, _) in identities.items()
        if assembly.release == latest.release
    ]
    if len(latest_candidates) != 1:
        _fail("Latest release is absent from the verified releases.")
    latest_manifest = latest_candidates[0]
    if set(records) != {record.sha256 for record in catalog.records}:
        _fail("Catalog record set differs.")
    for record_entry in catalog.records:
        validate_record(catalog, record_entry.sha256, records[record_entry.sha256])
    # A reissued release can leave an older manifest only in the catalog.
    manifests: dict[str, set[str]] = {}
    for manifest, (assembly, _) in identities.items():
        manifests.setdefault(assembly.release.version, set()).add(manifest)
    assessments = {}
    for consumer in catalog.consumers:
        manifests.setdefault(consumer.version, set()).add(consumer.manifest_sha256)
        for decision in consumer.decisions:
            assessments[decision.record_sha256] = validate_assessment(
                catalog, consumer.manifest_sha256, decision, records[decision.record_sha256]
            )
    matched = {
        consumer.manifest_sha256: (consumer.decisions, consumer.catalog_client_version)
        for consumer in catalog.consumers
        if (match := identities.get(consumer.manifest_sha256))
        and _consumer_matches(consumer, *match)
    }
    builds = [
        Build(
            assembly.release,
            manifest,
            *matched.get(manifest, ((), None)),
            shared_version=len(manifests[assembly.release.version]) > 1,
        )
        for manifest, (assembly, _) in identities.items()
    ]
    current = next(build for build in builds if build.manifest == latest_manifest)
    summary = summarize(current, catalog)
    badge = {
        "schemaVersion": 1,
        "label": "Codex",
        "message": summary.codex,
        "color": "lightgrey" if summary.codex == "—" else "blue",
    }
    document = render_matrix(builds, summary, publisher_source, catalog.revision, assessments)
    badge_json = json.dumps(badge, ensure_ascii=False, separators=(",", ":")) + "\n"
    return badge_json.encode(), document.encode(), render_home(summary, publisher_source)

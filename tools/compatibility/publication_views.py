# Copyright (c) 2026

"""Render the public view from catalog decisions and verified release assemblies."""

from __future__ import annotations

import gzip
import hashlib
import html
import io
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, NoReturn

from codex_session_gc.artifacts.ustar import UstarReader
from codex_session_gc.compatibility.catalog import (
    DecisionState,
    validate_assessment,
    validate_record,
)
from codex_session_gc.compatibility.record import ExecutionIdentity
from codex_session_gc.installation.payload import _LeaseReader, _manifest_first
from codex_session_gc.installation.provenance import VerifiedArtifact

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


def _producer_version(ref: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"refs/tags/rust-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", ref)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _consumer_matches(
    consumer: CatalogConsumer, assembly: ReleasedAssembly, identity: AssemblyIdentity
) -> bool:
    return (
        consumer.manifest_sha256 == identity.manifest_sha256
        and consumer.execution == identity.execution
        and consumer.version == assembly.release.version
        and consumer.gc_source == assembly.release.source
    )


def render_views(  # noqa: C901, PLR0912
    catalog: Catalog,
    records: dict[str, bytes],
    assemblies: tuple[ProvenAssembly, ...],
    latest: ReleasedAssembly,
    publisher_source: str,
) -> tuple[bytes, bytes]:
    """Render a paired badge and full released-consumer matrix without mutating inputs.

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
    for consumer in catalog.consumers:
        for decision in consumer.decisions:
            validate_assessment(
                catalog, consumer.manifest_sha256, decision, records[decision.record_sha256]
            )
    rendered: list[tuple[CatalogConsumer, ReleasedAssembly]] = []
    for consumer in catalog.consumers:
        match = identities.get(consumer.manifest_sha256)
        if match and _consumer_matches(consumer, *match):
            rendered.append((consumer, match[0]))
    latest_row = next((row for row, _ in rendered if row.manifest_sha256 == latest_manifest), None)
    versions = (
        []
        if latest_row is None
        else [
            version
            for item in latest_row.decisions
            if item.state is DecisionState.SUPPORTED
            if (version := _producer_version(item.target.source.ref)) is not None
        ]
    )
    target = ".".join(str(n) for n in max(versions)) if versions else "—"
    badge = {
        "schemaVersion": 1,
        "label": "GC / Codex",
        "message": f"{latest.release.version} / {target}",
        "color": "blue" if versions else "lightgrey",
    }
    rows: list[str] = []
    matched_manifests: set[str] = set()
    for consumer, assembly in rendered:
        matched_manifests.add(consumer.manifest_sha256)
        if not consumer.decisions:
            rows.append(_unassessed_row(assembly.release.version, consumer.manifest_sha256))
        for decision in consumer.decisions:
            target_ref = decision.target.source.ref
            record = decision.record_sha256
            source_url = f"https://github.com/openai/codex/tree/{decision.target.source.commit}"
            record_url = (
                "https://github.com/YuriyKrasilnikov/codex-session-gc/blob/"
                f"{publisher_source}/compatibility/records/{record}.json"
            )
            cells = (
                _esc(assembly.release.version),
                _esc(consumer.manifest_sha256),
                _esc(target_ref),
                f'<a href="{_esc(source_url)}">{_esc(decision.target.source.commit)}</a>',
                _esc(decision.state.value),
                f'<a href="{_esc(record_url)}">{_esc(record)}</a>',
                _esc(decision.qualification.scope),
                _esc(decision.reason or ""),
            )
            rows.append("<tr>" + "".join(f"<td>{value}</td>" for value in cells) + "</tr>")
    for manifest, (assembly, _) in identities.items():
        if manifest not in matched_manifests:
            rows.append(_unassessed_row(assembly.release.version, manifest))
    document = _document(catalog, badge, rows)
    return (
        json.dumps(badge, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode(), document.encode()


def _unassessed_row(version: str, manifest: str) -> str:
    return (
        f"<tr><td>{_esc(version)}</td><td>{_esc(manifest)}</td>"
        '<td colspan="6">No assessment for this release.</td></tr>'
    )


def _document(catalog: Catalog, badge: dict[str, object], rows: list[str]) -> str:
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        "<title>Compatibility</title></head><body><h1>Compatibility</h1>"
        f"<p>Catalog revision {_esc(catalog.revision)}; "
        f"latest GC / Codex: {_esc(badge['message'])}.</p>"
        "<p>These are scoped assessments for exact versions. The record and its "
        "conditions remain authoritative.</p>"
        "<table><thead><tr><th>GC</th><th>Manifest</th><th>Producer ref</th>"
        "<th>Producer source</th><th>Status</th><th>Record</th><th>Scope</th>"
        "<th>Withdrawal reason</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></body></html>\n"
    )

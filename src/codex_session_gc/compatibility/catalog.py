# Copyright (c) 2026

"""Strict, non-authorizing catalog data and exact compatibility decisions."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, NoReturn

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.record import (
    MAX_RECORD_BYTES,
    ExecutionIdentity,
    SupportRecord,
    SupportRecordError,
    SupportStatus,
    _digest,
    _fields,
    _repository,
    _source,
    _text,
    parse_record,
)

if TYPE_CHECKING:
    from codex_session_gc.artifacts import SourceIdentity

_STABLE_VERSION = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"


class CatalogError(ValueError):
    """Catalog data or a requested catalog relation is invalid."""


class DecisionState(StrEnum):
    """Current endorsement in one catalog snapshot."""

    SUPPORTED = "supported"
    WITHDRAWN = "withdrawn"


class LookupState(StrEnum):
    """A decision or a precise reason no decision can be selected."""

    SUPPORTED = "supported"
    WITHDRAWN = "withdrawn"
    CONSUMER_UNASSESSED = "consumer_unassessed"
    TARGET_UNASSESSED = "target_unassessed"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True, slots=True)
class CatalogRecord:
    """A bounded immutable record identified by its exact bytes."""

    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class CatalogTarget:
    """One producer repository and exact source identity."""

    repository: str
    source: SourceIdentity


@dataclass(frozen=True, slots=True)
class CatalogQualification:
    """A separately scoped qualification for this decision."""

    report_sha256: str
    scope: str


@dataclass(frozen=True, slots=True)
class CatalogDecision:
    """A current decision for one consumer and exact target."""

    manifest_sha256: str
    catalog_sha256: str
    revision: int
    target: CatalogTarget
    record_sha256: str
    state: DecisionState
    qualification: CatalogQualification
    reason: str | None


@dataclass(frozen=True, slots=True)
class CatalogConsumer:
    """A distribution manifest and the decisions explicitly made for it."""

    manifest_sha256: str
    version: str
    gc_source: SourceIdentity
    execution: ExecutionIdentity
    catalog_client_version: int | None
    decisions: tuple[CatalogDecision, ...]


@dataclass(frozen=True, slots=True)
class Catalog:
    """One exact parsed snapshot, without any claim of authentication."""

    raw: bytes
    sha256: str
    revision: int
    records: tuple[CatalogRecord, ...]
    consumers: tuple[CatalogConsumer, ...]

    @property
    def size(self) -> int:
        """Return the exact byte count of the parsed snapshot."""
        return len(self.raw)


@dataclass(frozen=True, slots=True)
class CatalogLookup:
    """An exact consumer/target result, separate from signature verification."""

    state: LookupState
    consumer: CatalogConsumer | None
    decision: CatalogDecision | None


def _fail(message: str) -> NoReturn:
    raise CatalogError(message)


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            _fail("Duplicate catalog key.")
        result[key] = value
    return result


def _non_json_constant(_value: str) -> NoReturn:
    _fail("Catalog contains a non-JSON number.")


def _array(value: object) -> list[object]:
    if not isinstance(value, list):
        _fail("Catalog collection must be an array.")
    return value


def _positive(value: object) -> int:
    if type(value) is not int or value <= 0:
        _fail("Catalog integer must be positive and exact.")
    return value


def _version(value: object) -> str:
    try:
        text = _text(value)
    except SupportRecordError as error:
        message = "A stable exact version is required."
        raise CatalogError(message) from error
    if re.fullmatch(_STABLE_VERSION, text) is None:
        _fail("A stable exact version is required.")
    return text


def _record(value: object) -> CatalogRecord:
    data = _fields(value, {"sha256", "size"})
    size = _positive(data["size"])
    if size > MAX_RECORD_BYTES:
        _fail("Catalog record exceeds its byte bound.")
    return CatalogRecord(_digest(data["sha256"]), size)


def _target(value: object) -> CatalogTarget:
    data = _fields(value, {"repository", "source"})
    return CatalogTarget(_repository(data["repository"]), _source(data["source"]))


def _execution(value: object) -> ExecutionIdentity:
    data = _fields(value, {"helper_sha256", "profile_sha256", "native_inputs_sha256"})
    return ExecutionIdentity(
        _digest(data["helper_sha256"]),
        _digest(data["profile_sha256"]),
        _digest(data["native_inputs_sha256"]),
    )


def _decision(
    value: object, manifest_sha256: str, catalog_sha256: str, revision: int
) -> CatalogDecision:
    data = _fields(value, {"target", "record_sha256", "state", "qualification", "reason"})
    qualification = _fields(data["qualification"], {"report_sha256", "scope"})
    raw_state = data["state"]
    if not isinstance(raw_state, str):
        _fail("Invalid catalog decision state.")
    state = DecisionState(raw_state)
    reason = data["reason"]
    if state is DecisionState.WITHDRAWN:
        reason = _text(reason)
    elif reason is not None:
        _fail("A supported decision has no withdrawal reason.")
    return CatalogDecision(
        manifest_sha256,
        catalog_sha256,
        revision,
        _target(data["target"]),
        _digest(data["record_sha256"]),
        state,
        CatalogQualification(
            _digest(qualification["report_sha256"]), _text(qualification["scope"])
        ),
        reason,
    )


def _consumer(value: object, catalog_sha256: str, revision: int) -> CatalogConsumer:
    data = _fields(
        value,
        {
            "manifest_sha256",
            "version",
            "gc_source",
            "execution",
            "catalog_client_version",
            "decisions",
        },
    )
    client = data["catalog_client_version"]
    if client is not None and (type(client) is not int or client != 1):
        _fail("Unsupported catalog client capability.")
    source = _source(data["gc_source"])
    manifest = _digest(data["manifest_sha256"])
    decisions = tuple(
        _decision(item, manifest, catalog_sha256, revision) for item in _array(data["decisions"])
    )
    targets: set[CatalogTarget] = set()
    active_refs: set[tuple[str, str]] = set()
    for decision in decisions:
        if decision.target in targets:
            _fail("Duplicate exact consumer target decision.")
        targets.add(decision.target)
        key = (decision.target.repository, decision.target.source.ref)
        if decision.state is DecisionState.SUPPORTED:
            if key in active_refs:
                _fail("A producer ref has multiple active source identities.")
            active_refs.add(key)
    return CatalogConsumer(
        manifest,
        _version(data["version"]),
        source,
        _execution(data["execution"]),
        client,
        decisions,
    )


def parse_catalog(raw: bytes) -> Catalog:
    """Parse exact bounded catalog bytes without authenticating their origin."""
    if type(raw) is not bytes or not raw or len(raw) > MANIFEST_MAX_BYTES:
        _fail("Catalog size is outside its allowed bound.")
    try:
        value = _fields(
            json.loads(raw, object_pairs_hook=_pairs, parse_constant=_non_json_constant),
            {"catalog_version", "channel", "revision", "records", "consumers"},
        )
        if type(value["catalog_version"]) is not int or value["catalog_version"] != 1:
            _fail("Unsupported catalog version.")
        if value["channel"] != "stable":
            _fail("Unsupported catalog channel.")
        revision = _positive(value["revision"])
        digest = hashlib.sha256(raw).hexdigest()
        records = tuple(_record(item) for item in _array(value["records"]))
        consumers = tuple(_consumer(item, digest, revision) for item in _array(value["consumers"]))
        hashes = {item.sha256 for item in records}
        if len(hashes) != len(records):
            _fail("Duplicate catalog record identity.")
        if len({item.manifest_sha256 for item in consumers}) != len(consumers):
            _fail("Duplicate consumer manifest identity.")
        if any(d.record_sha256 not in hashes for c in consumers for d in c.decisions):
            _fail("A catalog decision refers to an unlisted record.")
        return Catalog(raw, digest, revision, records, consumers)
    except CatalogError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        message = "Catalog data is malformed."
        raise CatalogError(message) from error


def _consumer_for(catalog: Catalog, manifest_sha256: str) -> CatalogConsumer | None:
    try:
        _digest(manifest_sha256)
    except SupportRecordError as error:
        message = "Invalid consumer manifest identity."
        raise CatalogError(message) from error
    return next((c for c in catalog.consumers if c.manifest_sha256 == manifest_sha256), None)


def resolve_decision(
    catalog: Catalog, manifest_sha256: str, target: CatalogTarget
) -> CatalogLookup:
    """Find only the decision for the exact manifest and producer source."""
    consumer = _consumer_for(catalog, manifest_sha256)
    if consumer is None:
        return CatalogLookup(LookupState.CONSUMER_UNASSESSED, None, None)
    decision = next((d for d in consumer.decisions if d.target == target), None)
    if decision is None:
        return CatalogLookup(LookupState.TARGET_UNASSESSED, consumer, None)
    return CatalogLookup(LookupState(decision.state.value), consumer, decision)


def resolve_version(catalog: Catalog, manifest_sha256: str, version: str) -> CatalogLookup:
    """Resolve one exact stable Codex tag without expanding it into a version range."""
    version = _version(version)
    consumer = _consumer_for(catalog, manifest_sha256)
    if consumer is None:
        return CatalogLookup(LookupState.CONSUMER_UNASSESSED, None, None)
    ref = f"refs/tags/rust-v{version}"
    matches = tuple(
        d
        for d in consumer.decisions
        if d.target.repository == "openai/codex" and d.target.source.ref == ref
    )
    supported = tuple(d for d in matches if d.state is DecisionState.SUPPORTED)
    if supported:
        return CatalogLookup(LookupState.SUPPORTED, consumer, supported[0])
    if not matches:
        return CatalogLookup(LookupState.TARGET_UNASSESSED, consumer, None)
    if len(matches) != 1:
        return CatalogLookup(LookupState.AMBIGUOUS, consumer, None)
    return CatalogLookup(LookupState.WITHDRAWN, consumer, matches[0])


def _validate_consumer_transition(old: CatalogConsumer, new: CatalogConsumer) -> None:
    if (old.version, old.gc_source, old.execution, old.catalog_client_version) != (
        new.version,
        new.gc_source,
        new.execution,
        new.catalog_client_version,
    ):
        _fail("A consumer manifest has conflicting identity or capability.")
    decisions = {d.target: d for d in new.decisions}
    for prior in old.decisions:
        successor = decisions.get(prior.target)
        if successor is None:
            _fail("A previously observed target decision disappeared.")


def validate_observed_transition(previous: Catalog, current: Catalog) -> None:
    """Compare observed snapshots without assuming intervening revisions were seen."""
    if current.revision < previous.revision:
        _fail("Catalog revision regressed.")
    if current.revision == previous.revision:
        if current.raw != previous.raw:
            _fail("Catalog revision has conflicting bytes.")
        return
    new_consumers = {c.manifest_sha256: c for c in current.consumers}
    current_records = {r.sha256: r.size for r in current.records}
    for old in previous.consumers:
        new = new_consumers.get(old.manifest_sha256)
        if new is None:
            _fail("A previously observed consumer disappeared.")
        _validate_consumer_transition(old, new)
    for record in previous.records:
        if record.sha256 in current_records and current_records[record.sha256] != record.size:
            _fail("A record identity has conflicting byte lengths.")


def validate_publication_transition(previous: Catalog | None, current: Catalog) -> None:
    """Check withdrawals against the authoritative preceding published snapshot."""
    if previous is not None:
        validate_observed_transition(previous, current)
        if previous.revision == current.revision:
            return
    prior_consumers = (
        {} if previous is None else {item.manifest_sha256: item for item in previous.consumers}
    )
    for consumer in current.consumers:
        prior = prior_consumers.get(consumer.manifest_sha256)
        prior_decisions = {} if prior is None else {item.target: item for item in prior.decisions}
        for decision in consumer.decisions:
            if decision.state is DecisionState.WITHDRAWN:
                earlier = prior_decisions.get(decision.target)
                if earlier is None or earlier.record_sha256 != decision.record_sha256:
                    _fail("Withdrawal must retain the preceding published record identity.")


def validate_record(catalog: Catalog, record_sha256: str, raw: bytes) -> SupportRecord:
    """Validate listed record bytes and their v1 shape without endorsing a decision."""
    record = next((item for item in catalog.records if item.sha256 == record_sha256), None)
    if record is None or type(raw) is not bytes or len(raw) != record.size:
        _fail("The record bytes do not match catalog membership.")
    if hashlib.sha256(raw).hexdigest() != record.sha256:
        _fail("The record digest differs from the catalog.")
    try:
        return parse_record(raw)
    except SupportRecordError as error:
        message = "The catalog record is malformed."
        raise CatalogError(message) from error


def validate_assessment(
    catalog: Catalog, manifest_sha256: str, decision: CatalogDecision, raw: bytes
) -> SupportRecord:
    """Check membership and cross-bind exact record bytes before using their claim."""
    lookup = resolve_decision(catalog, manifest_sha256, decision.target)
    if lookup.consumer is None or lookup.decision != decision:
        _fail("The decision does not belong to the named consumer.")
    parsed = validate_record(catalog, decision.record_sha256, raw)
    if (
        parsed.target.repository != decision.target.repository
        or parsed.target.source != decision.target.source
        or parsed.execution != lookup.consumer.execution
    ):
        _fail("The assessment target or execution identity differs from its catalog decision.")
    if (
        decision.state is DecisionState.SUPPORTED
        and parsed.status is not SupportStatus.SUPPORTED_WITHIN_SCOPE
    ):
        _fail("A supported decision requires a complete supported assessment.")
    return parsed

# Copyright (c) 2026

"""Exact catalog decisions and observed versus publication continuity."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

import pytest

from codex_session_gc.compatibility.catalog import (
    Catalog,
    CatalogError,
    CatalogTarget,
    DecisionState,
    LookupState,
    parse_catalog,
    resolve_decision,
    resolve_version,
    validate_assessment,
    validate_observed_transition,
    validate_publication_transition,
    validate_record,
)
from tests.test_compatibility_record import _record

if TYPE_CHECKING:
    from collections.abc import Callable


MANIFEST = "1" * 64


def _require(condition: object, message: str) -> None:
    if not condition:
        pytest.fail(message)


def _fixture() -> tuple[dict[str, Any], bytes]:
    record = cast("dict[str, Any]", _record())
    record["target"]["repository"] = "openai/codex"
    record["target"]["source"]["ref"] = "refs/tags/rust-v0.177.1"
    raw = json.dumps(record, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    document = {
        "catalog_version": 1,
        "channel": "stable",
        "revision": 1,
        "records": [{"sha256": digest, "size": len(raw)}],
        "consumers": [
            {
                "manifest_sha256": MANIFEST,
                "version": "0.9.0",
                "gc_source": {"commit": "a" * 40, "ref": "refs/heads/main"},
                "execution": record["execution"],
                "catalog_client_version": 1,
                "decisions": [
                    {
                        "target": {
                            "repository": record["target"]["repository"],
                            "source": record["target"]["source"],
                        },
                        "record_sha256": digest,
                        "state": "supported",
                        "qualification": {"report_sha256": "7" * 64, "scope": "Selected consumer."},
                        "reason": None,
                    }
                ],
            }
        ],
    }
    return document, raw


def _parse(document: object) -> Catalog:
    return parse_catalog(json.dumps(document, sort_keys=True).encode())


def test_exact_consumer_target_and_record_binding() -> None:
    """Exact consumer target and record binding."""
    document, raw = _fixture()
    catalog = _parse(document)
    lookup = resolve_version(catalog, MANIFEST, "0.177.1")
    _require(
        lookup.state is LookupState.SUPPORTED, "Expected lookup.state is LookupState.SUPPORTED"
    )
    if lookup.consumer is None:
        pytest.fail("Expected lookup.consumer to be present.")
    if lookup.decision is None:
        pytest.fail("Expected lookup.decision to be present.")
    _require(
        lookup.decision.catalog_sha256 == catalog.sha256,
        "Expected lookup.decision.catalog_sha256 == catalog.sha256",
    )
    _require(
        lookup.decision.manifest_sha256 == MANIFEST,
        "Expected lookup.decision.manifest_sha256 == MANIFEST",
    )
    _require(lookup.decision.revision == 1, "Expected lookup.decision.revision == 1")
    _require(
        validate_assessment(catalog, MANIFEST, lookup.decision, raw).coverage_complete,
        "Expected validate_assessment(catalog, MANIFEST, lookup.decision, raw).coverage_complete",
    )
    _require(
        validate_record(catalog, lookup.decision.record_sha256, raw).coverage_complete,
        "Expected validate_record(catalog, lookup.decision.record_sha256, raw).coverage_complete",
    )
    with pytest.raises(CatalogError):
        validate_record(catalog, "0" * 64, raw)
    _require(
        resolve_version(catalog, "2" * 64, "0.177.1").state is LookupState.CONSUMER_UNASSESSED,
        "Unexpected catalog lookup result.",
    )
    _require(
        resolve_version(catalog, MANIFEST, "0.177.2").state is LookupState.TARGET_UNASSESSED,
        "Unexpected catalog lookup result.",
    )
    _require(
        resolve_decision(catalog, MANIFEST, lookup.decision.target) == lookup,
        "Expected resolve_decision(catalog, MANIFEST, lookup.decision.target) == lookup",
    )
    with pytest.raises(CatalogError):
        validate_assessment(catalog, MANIFEST, lookup.decision, raw + b" ")
    with pytest.raises(CatalogError):
        validate_assessment(catalog, "2" * 64, lookup.decision, raw)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(catalog_version=True),
        lambda d: d.update(channel="other"),
        lambda d: d.update(revision=True),
        lambda d: d.update(revision=0),
        lambda d: d.update(extra=True),
        lambda d: d["records"][0].update(size=1.0),
        lambda d: d["records"][0].update(size=0),
        lambda d: d["records"][0].update(sha256="A" * 64),
        lambda d: d["records"].append(copy.deepcopy(d["records"][0])),
        lambda d: d["consumers"].append(copy.deepcopy(d["consumers"][0])),
        lambda d: d["consumers"][0].update(catalog_client_version=True),
        lambda d: d["consumers"][0].update(catalog_client_version=2),
        lambda d: d["consumers"][0].update(version="0.9"),
        lambda d: d["consumers"][0]["gc_source"].update(ref="not-a-git-ref"),
        lambda d: d["consumers"][0]["decisions"][0].update(record_sha256="0" * 64),
        lambda d: d["consumers"][0]["decisions"][0].update(state="unknown"),
        lambda d: d["consumers"][0]["decisions"][0].update(state="withdrawn"),
        lambda d: d["consumers"][0]["decisions"].append(
            copy.deepcopy(d["consumers"][0]["decisions"][0])
        ),
    ],
)
def test_refuse_invalid_catalog(mutate: Callable[[dict[str, Any]], None]) -> None:
    """Refuse invalid catalog."""
    document, _ = _fixture()
    mutate(document)
    with pytest.raises(CatalogError):
        _parse(document)


def test_refuse_duplicate_keys_and_non_json_numbers() -> None:
    """Refuse duplicate keys and non json numbers."""
    raw = json.dumps(_fixture()[0]).encode()
    with pytest.raises(CatalogError):
        parse_catalog(raw.replace(b'"revision": 1', b'"revision": 1, "revision": 1'))
    with pytest.raises(CatalogError):
        parse_catalog(raw.replace(b'"revision": 1', b'"revision": NaN'))


def test_active_tag_conflict_and_withdrawal_resolution() -> None:
    """Active tag conflict and withdrawal resolution."""
    document, raw = _fixture()
    prior = document["consumers"][0]["decisions"][0]
    retargeted = copy.deepcopy(prior)
    retargeted["target"]["source"]["commit"] = "b" * 40
    document["consumers"][0]["decisions"].append(retargeted)
    with pytest.raises(CatalogError):
        _parse(document)
    prior.update(state="withdrawn", reason="Replaced source identity.")
    catalog = _parse(document)
    _require(
        resolve_version(catalog, MANIFEST, "0.177.1").state is LookupState.SUPPORTED,
        "Unexpected catalog lookup result.",
    )
    withdrawn = catalog.consumers[0].decisions[0]
    _require(
        resolve_decision(catalog, MANIFEST, withdrawn.target).state is LookupState.WITHDRAWN,
        "Unexpected catalog lookup result.",
    )
    _require(
        validate_assessment(catalog, MANIFEST, withdrawn, raw).coverage_complete,
        "Expected validate_assessment(catalog, MANIFEST, withdrawn, raw).coverage_complete",
    )
    retargeted.update(state="withdrawn", reason="Also withdrawn.")
    _require(
        resolve_version(_parse(document), MANIFEST, "0.177.1").state is LookupState.AMBIGUOUS,
        "Unexpected catalog lookup result.",
    )


def test_revision_and_retained_decision_rules() -> None:
    """Revision and retained decision rules."""
    document, _ = _fixture()
    first = _parse(document)
    validate_observed_transition(first, first)
    different = copy.deepcopy(document)
    different["consumers"][0]["version"] = "0.9.1"
    with pytest.raises(CatalogError):
        validate_observed_transition(first, _parse(different))
    different["revision"] = 2
    with pytest.raises(CatalogError):
        validate_observed_transition(first, _parse(different))
    missing = copy.deepcopy(document)
    missing["revision"] = 2
    missing["consumers"][0]["decisions"] = []
    with pytest.raises(CatalogError):
        validate_observed_transition(first, _parse(missing))
    withdrawal = copy.deepcopy(document)
    withdrawal["revision"] = 2
    withdrawal["consumers"][0]["decisions"][0].update(state="withdrawn", reason="Withdrawn.")
    second = _parse(withdrawal)
    validate_observed_transition(first, second)
    with pytest.raises(CatalogError):
        validate_observed_transition(second, first)


def test_cross_binding_and_supported_claim_are_not_inferred() -> None:
    """Cross binding and supported claim are not inferred."""
    document, raw = _fixture()
    catalog = _parse(document)
    decision = catalog.consumers[0].decisions[0]
    with pytest.raises(CatalogError):
        validate_assessment(
            catalog, MANIFEST, replace(decision, state=DecisionState.WITHDRAWN), raw
        )
    target = CatalogTarget("different/project", decision.target.source)
    _require(
        resolve_decision(catalog, MANIFEST, target).state is LookupState.TARGET_UNASSESSED,
        "Unexpected catalog lookup result.",
    )
    different = json.loads(raw)
    different["status"] = "review_required"
    altered = json.dumps(different).encode()
    digest = hashlib.sha256(altered).hexdigest()
    document["records"][0] = {"sha256": digest, "size": len(altered)}
    document["consumers"][0]["decisions"][0]["record_sha256"] = digest
    catalog = _parse(document)
    with pytest.raises(CatalogError):
        validate_assessment(catalog, MANIFEST, catalog.consumers[0].decisions[0], altered)


@pytest.mark.parametrize("changed", ["source_commit", "source_ref", "repository", "execution"])
def test_record_cross_binding_refuses_changed_exact_identity(changed: str) -> None:
    """Record cross binding refuses changed exact identity."""
    document, original = _fixture()
    record = json.loads(original)
    if changed == "source_commit":
        record["target"]["source"]["commit"] = "3" * 40
    elif changed == "source_ref":
        record["target"]["source"]["ref"] = "refs/tags/rust-v0.177.2"
    elif changed == "repository":
        record["target"]["repository"] = "different/project"
    else:
        record["execution"]["helper_sha256"] = "3" * 64
    raw = json.dumps(record).encode()
    digest = hashlib.sha256(raw).hexdigest()
    document["records"][0] = {"sha256": digest, "size": len(raw)}
    document["consumers"][0]["decisions"][0]["record_sha256"] = digest
    catalog = _parse(document)
    with pytest.raises(CatalogError):
        validate_assessment(catalog, MANIFEST, catalog.consumers[0].decisions[0], raw)


def test_same_version_and_execution_do_not_merge_manifest_rows() -> None:
    """Same version and execution do not merge manifest rows."""
    document, raw = _fixture()
    other = copy.deepcopy(document["consumers"][0])
    other["manifest_sha256"] = "2" * 64
    other["catalog_client_version"] = None
    other["decisions"] = []
    document["consumers"].append(other)
    catalog = _parse(document)
    _require(
        resolve_version(catalog, MANIFEST, "0.177.1").state is LookupState.SUPPORTED,
        "Unexpected catalog lookup result.",
    )
    other_lookup = resolve_version(catalog, "2" * 64, "0.177.1")
    _require(
        other_lookup.state is LookupState.TARGET_UNASSESSED,
        "Expected other_lookup.state is LookupState.TARGET_UNASSESSED",
    )
    if other_lookup.consumer is None:
        pytest.fail("Expected other_lookup.consumer to be present.")
    _require(
        other_lookup.consumer.catalog_client_version is None,
        "Expected other_lookup.consumer.catalog_client_version is None",
    )
    decision = catalog.consumers[0].decisions[0]
    with pytest.raises(CatalogError):
        validate_assessment(catalog, "2" * 64, decision, raw)


def test_withdrawal_cannot_replace_prior_record_or_drop_consumer() -> None:
    """Withdrawal cannot replace prior record or drop consumer."""
    document, _ = _fixture()
    previous = _parse(document)
    changed = copy.deepcopy(document)
    changed["revision"] = 2
    other = {"sha256": "9" * 64, "size": 1}
    changed["records"].append(other)
    changed["consumers"][0]["decisions"][0].update(
        state="withdrawn", reason="No longer endorsed.", record_sha256=other["sha256"]
    )
    validate_observed_transition(previous, _parse(changed))
    with pytest.raises(CatalogError):
        validate_publication_transition(previous, _parse(changed))
    changed["consumers"] = []
    with pytest.raises(CatalogError):
        validate_observed_transition(previous, _parse(changed))


def test_consumer_source_is_not_confused_with_publication_source() -> None:
    """Consumer source is not confused with publication source."""
    document, _ = _fixture()
    document["consumers"][0]["gc_source"]["ref"] = "refs/tags/v0.9.0"
    catalog = _parse(document)
    _require(
        catalog.consumers[0].gc_source.ref == "refs/tags/v0.9.0",
        'Expected catalog.consumers[0].gc_source.ref == "refs/tags/v0.9.0"',
    )


def test_skipped_revision_can_observe_replaced_record_withdrawal() -> None:
    """A client can miss an intermediate supported record before withdrawal."""
    document, _ = _fixture()
    first = _parse(document)
    second_document = copy.deepcopy(document)
    second_document["revision"] = 2
    new_record = {"sha256": "9" * 64, "size": 1}
    second_document["records"].append(new_record)
    second_document["consumers"][0]["decisions"][0]["record_sha256"] = new_record["sha256"]
    second = _parse(second_document)
    third_document = copy.deepcopy(second_document)
    third_document["revision"] = 3
    third_document["consumers"][0]["decisions"][0].update(
        state="withdrawn", reason="No longer endorsed."
    )
    third = _parse(third_document)
    validate_publication_transition(first, second)
    validate_publication_transition(second, third)
    validate_observed_transition(first, third)
    with pytest.raises(CatalogError):
        validate_publication_transition(first, third)


def test_publication_refuses_initial_or_new_withdrawal() -> None:
    """A publisher cannot invent a withdrawal without an authoritative predecessor."""
    document, _ = _fixture()
    previous = _parse(document)
    validate_publication_transition(None, previous)
    initial = copy.deepcopy(document)
    initial["consumers"][0]["decisions"][0].update(
        state="withdrawn", reason="Not previously endorsed."
    )
    with pytest.raises(CatalogError):
        validate_publication_transition(None, _parse(initial))
    new = copy.deepcopy(document)
    new["revision"] = 2
    decision = copy.deepcopy(new["consumers"][0]["decisions"][0])
    decision["target"]["source"]["ref"] = "refs/tags/rust-v0.177.2"
    decision.update(state="withdrawn", reason="Not previously endorsed.")
    new["consumers"][0]["decisions"].append(decision)
    validate_observed_transition(previous, _parse(new))
    with pytest.raises(CatalogError):
        validate_publication_transition(previous, _parse(new))

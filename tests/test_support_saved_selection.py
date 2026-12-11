# Copyright (c) 2026
"""Saved support choices preserve installation identity and concurrent updates."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

import codex_session_gc
from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.compatibility import discovery, store
from codex_session_gc.compatibility.catalog import (
    parse_catalog,
    resolve_version,
    validate_assessment,
)
from codex_session_gc.compatibility.observation import BundledSupport, ImportedSupport
from codex_session_gc.compatibility.store import (
    SupportConflictError,
    read_selection,
    reset_selection,
)
from codex_session_gc.installation.activation import resolve_support_context
from codex_session_gc.installation.helper_observation import observe_helper
from codex_session_gc.installation.read_budget import ReadBudget
from codex_session_gc.installation.transaction import InstallationBusyError, installation_lock
from tests.test_compatibility_catalog import _fixture as catalog_fixture
from tests.test_support_intake import _fixture

if TYPE_CHECKING:
    from collections.abc import Iterator


def test_reset_compares_observed_pin_and_can_repair_malformed_owned_pin(tmp_path: Path) -> None:
    """Repair an owned malformed pin while rejecting stale comparisons."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    resolution = resolve_support_context((layout, identifier), budget)
    context = resolution.context
    if resolution.status != "resolved" or context is None:
        pytest.fail("Completed context unavailable")
    initial = read_selection(context, budget)
    if (
        initial.status != "bundled"
        or not isinstance(initial.selection, BundledSupport)
        or initial.token is None
    ):
        pytest.fail("Initial bundled state unavailable")
    if reset_selection(context, initial.token) != "bundled":
        pytest.fail("Bundled reset failed")
    with pytest.raises(SupportConflictError, match="changed"):
        reset_selection(context, initial.token)
    path = layout.base / "support" / str(identifier) / "selection.json"
    path.write_bytes(b"invalid")
    damaged = read_selection(context, budget)
    if damaged.status != "unavailable" or damaged.token is None:
        pytest.fail("Malformed pin was not safely captured")
    if reset_selection(context, damaged.token) != "bundled":
        pytest.fail("Malformed pin reset failed")
    if not isinstance(read_selection(context, budget).selection, BundledSupport):
        pytest.fail("Reset pin did not resolve as bundled")


def test_failed_directory_sync_reports_unknown_and_offline_pin_is_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed durability boundary is unknown even when a complete pin is visible."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Installed context unavailable")
    before = read_selection(context, budget)
    if before.token is None:
        pytest.fail("Initial selection token unavailable")
    original = os.fsync
    original_replace = os.replace
    replaced = False

    def replace(*args: object, **kwargs: object) -> None:
        nonlocal replaced
        original_replace(*args, **kwargs)
        replaced = True

    def fail_directory(fd: int) -> None:
        if replaced and stat.S_ISDIR(os.fstat(fd).st_mode):
            msg = "fixture directory sync failure"
            raise OSError(msg)
        original(fd)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "fsync", fail_directory)
    if reset_selection(context, before.token) != "unknown":
        pytest.fail("Directory sync failure was represented as durable success")
    after = read_selection(context, budget)
    if not isinstance(after.selection, BundledSupport) or after.status != "configured":
        pytest.fail("Offline read did not observe the complete replacement")


def test_running_context_uses_interpreter_release_and_rejects_ambiguous_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running environment, not the active launcher, defines its installation."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    explicit = resolve_support_context((layout, identifier), budget)
    if explicit.context is None:
        pytest.fail("Explicit fixture context unavailable")
    root = explicit.context.release
    package = root / "venv" / "lib" / "codex_session_gc" / "__init__.py"
    package.parent.mkdir(parents=True)
    package.write_text("")
    monkeypatch.setattr(sys, "prefix", str(root / "venv"))
    monkeypatch.setattr(codex_session_gc, "__file__", str(package))
    inferred = resolve_support_context(None, budget)
    if inferred.context != explicit.context:
        pytest.fail("Running environment did not identify its completed receipt")
    receipt = json.loads((layout.receipts / f"{identifier}.json").read_bytes())
    second = uuid4()
    receipt["installation_id"] = str(second)
    path = layout.receipts / f"{second}.json"
    path.write_text(json.dumps(receipt))
    path.chmod(0o600)
    if resolve_support_context(None, budget).status != "ambiguous":
        pytest.fail("Two matching receipts were silently resolved")


def test_lock_contention_is_typed(tmp_path: Path) -> None:
    """A concurrent installation lock has a distinct conflict category."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Installed context unavailable")
    before = read_selection(context, budget)
    if before.token is None:
        pytest.fail("Selection token unavailable")
    with installation_lock(layout), pytest.raises(InstallationBusyError):
        reset_selection(context, before.token)


@pytest.mark.parametrize("level", ["base", "support"])
def test_parent_sync_failure_never_writes_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, level: str
) -> None:
    """New store parents must be durable before a selection can be replaced."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Installed context unavailable")
    before = read_selection(context, budget)
    if before.token is None:
        pytest.fail("Selection token unavailable")
    target = layout.base if level == "base" else layout.base / "support"
    original = os.fsync

    def fail_parent(fd: int) -> None:
        if Path(f"/proc/self/fd/{fd}").readlink() == target:
            msg = "fixture parent sync failure"
            raise OSError(msg)
        original(fd)

    monkeypatch.setattr(os, "fsync", fail_parent)
    with pytest.raises(OSError, match="parent sync"):
        reset_selection(context, before.token)
    if read_selection(context, budget).token != before.token:
        pytest.fail("Parent sync failure changed the selection")


def test_pin_rejects_float_launcher_size(tmp_path: Path) -> None:
    """JSON numeric equality cannot substitute a float for the integer binding."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Installed context unavailable")
    initial = read_selection(context, budget)
    if initial.token is None:
        pytest.fail("Selection token unavailable")
    reset_selection(context, initial.token)
    path = layout.base / "support" / str(identifier) / "selection.json"
    value = json.loads(path.read_bytes())
    value["installation_binding"]["launcher_size"] = float(context.binding.launcher_size)
    path.write_text(json.dumps(value))
    if read_selection(context, budget).status != "unavailable":
        pytest.fail("Floating-point binding size was accepted")


def test_reset_honors_cancellation_signal(tmp_path: Path) -> None:
    """A cancelled reset does not replace the caller's observed pin."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(32 * 1024 * 1024, time.monotonic() + 30)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Installed context unavailable")
    before = read_selection(context, budget)
    if before.token is None:
        pytest.fail("Selection token unavailable")
    cancellation = threading.Event()
    cancellation.set()
    if reset_selection(context, before.token, cancellation) != "cancelled":
        pytest.fail("Cancelled reset did not stop")
    if read_selection(context, budget).token != before.token:
        pytest.fail("Cancelled reset changed the pin")


def _verified_catalog(value: dict) -> discovery.VerifiedCatalog:
    raw = json.dumps(value, sort_keys=True).encode()
    catalog = parse_catalog(raw)
    publication = discovery.CatalogPublication(
        1,
        1,
        1,
        SourceIdentity("a" * 40, "refs/heads/main"),
        ArtifactIdentity(catalog.sha256, len(raw)),
        ArtifactIdentity("b" * 64, 1),
        "2026-12-11T00:00:00+00:00",
        vars(discovery)["_PUBLICATION_TOKEN"],
    )
    return discovery.VerifiedCatalog(publication, raw, catalog, vars(discovery)["_AUTH_TOKEN"])


def _catalog_record_fixture(context: object) -> tuple[dict, bytes]:
    document, record_raw = catalog_fixture()
    record = json.loads(record_raw)
    helper = context.release / "codex-session-gc-native"
    record["execution"]["helper_sha256"] = hashlib.sha256(helper.read_bytes()).hexdigest()
    record_raw = json.dumps(record, sort_keys=True).encode()
    digest = hashlib.sha256(record_raw).hexdigest()
    document["records"] = [{"sha256": digest, "size": len(record_raw)}]
    consumer = document["consumers"][0]
    consumer["manifest_sha256"] = context.binding.manifest_sha256
    consumer["execution"] = record["execution"]
    consumer["decisions"][0]["record_sha256"] = digest
    return document, record_raw


def _promote_fixture(context: object, budget: ReadBudget, document: dict, raw: bytes) -> tuple:
    initial = store.read_channel(context, budget)
    if initial.token is None:
        pytest.fail("Initial channel unavailable")
    verified = _verified_catalog(document)
    admitted = store.observe_catalog(context, verified, initial.token)
    if admitted.outcome != "observed" or admitted.observation.token is None:
        pytest.fail("Catalog admission failed")
    lookup = resolve_version(verified.catalog, context.binding.manifest_sha256, "0.177.1")
    if lookup.decision is None:
        pytest.fail("Assessment unavailable")
    parsed = validate_assessment(
        verified.catalog, context.binding.manifest_sha256, lookup.decision, raw
    )
    assessment = discovery.CatalogAssessment(
        verified,
        context.binding.manifest_sha256,
        lookup.decision,
        raw,
        parsed,
        vars(discovery)["_AUTH_TOKEN"],
    )
    receipt = store.promote_catalog_assessment(context, assessment)
    choice = ImportedSupport(
        context.layout, context.installation_id, receipt.artifact.sha256, receipt.context_sha256
    )
    return verified, admitted, choice


def _check_membership_origin(choice: object, budget: ReadBudget, helper: object) -> None:
    saved = store.read_selected_support(choice, budget, helper)
    origin = store.recorded_origin(saved.receipt)
    publication = origin.get("catalog_verification")
    if not isinstance(publication, dict) or publication["source"]["commit"] != "a" * 40:
        pytest.fail("Catalog publication source was not preserved in its membership receipt")
    if "asset_id" in origin or origin["origin"] != "catalog_authenticated_membership":
        pytest.fail("Catalog membership was misrepresented as a direct record signature")


def test_catalog_head_and_membership_cas_survive_withdrawal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refresh preserves the pin; withdrawal survives offline reset and stale CAS refuses."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    document, raw = _catalog_record_fixture(context)
    first, admitted, choice = _promote_fixture(context, budget, document, raw)
    before = read_selection(context, budget)
    if before.token is None:
        pytest.fail("Selection unavailable")
    monkeypatch.setattr(store, "_check_execution_agreement", lambda *_args: None)
    with observe_helper(context.release / "codex-session-gc-native", budget) as observed_helper:
        guard = store.CatalogSelectionGuard(admitted.observation.token, observed_helper, budget)
        if store.save_selection(context, choice, before.token, catalog_guard=guard) != "selected":
            pytest.fail("Catalog selection failed")
        selected = read_selection(context, budget)
        if selected.token is None:
            pytest.fail("Saved selection unavailable")
        _check_membership_origin(choice, budget, observed_helper)
        document["revision"] = 3
        later_raw = raw + b" "
        later_digest = hashlib.sha256(later_raw).hexdigest()
        document["records"].append({"sha256": later_digest, "size": len(later_raw)})
        decision = document["consumers"][0]["decisions"][0]
        decision.update(
            state="withdrawn", reason="Qualification withdrawn.", record_sha256=later_digest
        )
        advanced = store.observe_catalog(
            context, _verified_catalog(document), admitted.observation.token
        )
        if (
            advanced.outcome != "observed"
            or read_selection(context, budget).token != selected.token
        ):
            pytest.fail("Withdrawal failed or unexpectedly changed selection")
        if store.resolve_channel_disposition(context, choice, budget).status != "withdrawn":
            pytest.fail("Offline withdrawal was not preserved")
        with pytest.raises(SupportConflictError):
            store.save_selection(context, choice, selected.token, catalog_guard=guard)
        if reset_selection(context, selected.token) != "bundled":
            pytest.fail("Reset failed")
        if store.resolve_channel_disposition(context, choice, budget).status != "withdrawn":
            pytest.fail("Reset erased learned withdrawal")
        with pytest.raises(SupportConflictError):
            store.observe_catalog(context, first, advanced.observation.token)


def test_catalog_head_rejects_conflicts_and_corruption(tmp_path: Path) -> None:
    """Same-revision conflicts and damaged heads cannot replace or invent observations."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    document, _ = _catalog_record_fixture(context)
    initial = store.read_channel(context, budget)
    admitted = store.observe_catalog(context, _verified_catalog(document), initial.token)
    before = admitted.observation
    document["consumers"][0]["decisions"][0]["qualification"]["scope"] = "Different scope."
    with pytest.raises(SupportConflictError):
        store.observe_catalog(context, _verified_catalog(document), before.token)
    if store.read_channel(context, budget).token != before.token:
        pytest.fail("Conflicting snapshot changed the head")
    path = layout.base / "support" / str(identifier) / "channel.json"
    path.write_bytes(b"invalid")
    if store.read_channel(context, budget).status != "unavailable":
        pytest.fail("A corrupt channel head was treated as an empty channel")


def test_catalog_head_directory_sync_uncertainty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replaced head with failed directory fsync reports unknown even if readable."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    document, _ = _catalog_record_fixture(context)
    before = store.read_channel(context, budget)
    original_fsync, original_replace = os.fsync, os.replace
    replaced = False

    def replace(*args: object, **kwargs: object) -> None:
        nonlocal replaced
        original_replace(*args, **kwargs)
        replaced = True

    def fail_directory(fd: int) -> None:
        if replaced and stat.S_ISDIR(os.fstat(fd).st_mode):
            msg = "fixture directory sync failure"
            raise OSError(msg)
        original_fsync(fd)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "fsync", fail_directory)
    outcome = store.observe_catalog(context, _verified_catalog(document), before.token)
    if outcome.outcome != "unknown" or outcome.observation.status != "observed":
        pytest.fail("Uncertain durability was not preserved with offline evidence")


def test_channel_result_is_captured_before_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successor cannot replace the returned observation after the first lock releases."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    document, _ = _catalog_record_fixture(context)
    first = _verified_catalog(document)
    initial = store.read_channel(context, budget)
    original_lock = store.installation_lock
    successor_done = False

    @contextmanager
    def interleaving_lock(*args: object, **kwargs: object) -> Iterator[None]:
        nonlocal successor_done
        with original_lock(*args, **kwargs):
            yield
        if not successor_done:
            successor_done = True
            current = store.read_channel(context, budget)
            document["revision"] = 2
            store.observe_catalog(context, _verified_catalog(document), current.token)

    monkeypatch.setattr(store, "installation_lock", interleaving_lock)
    mutation = store.observe_catalog(context, first, initial.token)
    if (
        mutation.observation.catalog is None
        or mutation.observation.catalog.sha256 != first.catalog.sha256
    ):
        pytest.fail("Returned observation came from a later mutation")
    successor_revision = 2
    if store.read_channel(context, budget).catalog.revision != successor_revision:
        pytest.fail("The successor was not observed")


def test_post_replace_lease_failure_reports_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lease exit failure after either head or pin replacement cannot report precommit failure."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    document, _ = _catalog_record_fixture(context)
    head = store.read_channel(context, budget)
    original = store.completed_installation

    @contextmanager
    def expire_after_exit(*args: object, **kwargs: object) -> Iterator[object]:
        with original(*args, **kwargs) as installed:
            yield installed
        msg = "fixture lease expired"
        raise ValueError(msg)

    monkeypatch.setattr(store, "completed_installation", expire_after_exit)
    result = store.observe_catalog(context, _verified_catalog(document), head.token)
    if result.outcome != "unknown":
        pytest.fail("Committed head with failed lease exit was not unknown")
    pin = store.SelectionToken(None, None)
    if store.reset_selection(context, pin) != "unknown":
        pytest.fail("Committed pin with failed lease exit was not unknown")


def test_missing_head_with_catalog_pin_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing valid membership proves a missing channel head is not a virgin installation."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    document, raw = _catalog_record_fixture(context)
    _, admitted, choice = _promote_fixture(context, budget, document, raw)
    before = read_selection(context, budget)
    monkeypatch.setattr(store, "_check_execution_agreement", lambda *_args: None)
    with observe_helper(context.release / "codex-session-gc-native", budget) as helper:
        guard = store.CatalogSelectionGuard(admitted.observation.token, helper, budget)
        if store.save_selection(context, choice, before.token, catalog_guard=guard) != "selected":
            pytest.fail("Catalog selection failed")
    (layout.base / "support" / str(identifier) / "channel.json").unlink()
    missing = store.read_channel(context, budget)
    if missing.status != "unavailable" or missing.token is not None:
        pytest.fail("A lost head was misclassified as a virgin channel")


def test_precommit_lease_failure_remains_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lease failure before replacement is not reported as uncertain mutation."""
    layout, identifier, *_ = _fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    head = store.read_channel(context, budget)
    document, _ = _catalog_record_fixture(context)

    @contextmanager
    def refuse_lease(*_args: object, **_kwargs: object) -> Iterator[object]:
        msg = "fixture precommit failure"
        raise ValueError(msg)
        yield

    monkeypatch.setattr(store, "completed_installation", refuse_lease)
    with pytest.raises(ValueError, match="precommit"):
        store.observe_catalog(context, _verified_catalog(document), head.token)
    with pytest.raises(ValueError, match="precommit"):
        store.reset_selection(context, store.SelectionToken(None, None))

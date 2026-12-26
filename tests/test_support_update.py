# Copyright (c) 2026
# ruff: noqa: S101, C901, PLR0915, TC003
"""A verified record may be pinned only to its matching installed execution."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self
from unittest.mock import patch

import pytest

from codex_session_gc.compatibility import discovery, intake, store, verification
from codex_session_gc.compatibility.catalog import (
    LookupState,
    parse_catalog,
    resolve_version,
    validate_assessment,
)
from codex_session_gc.compatibility.observation import ImportedSupport, _profile_native_inputs
from codex_session_gc.installation.activation import SupportContext, resolve_support_context
from codex_session_gc.installation.model import InstallLayout
from codex_session_gc.installation.provenance import REPOSITORY
from codex_session_gc.installation.read_budget import ReadBudget
from tests import test_installation_transaction as transaction_fixture
from tests.test_compatibility_catalog import _fixture as _catalog_document
from tests.test_installation_payload import _bundle

if TYPE_CHECKING:
    from collections.abc import Callable


def _qualified_context(tmp_path: Path) -> tuple[SupportContext, ReadBudget]:
    data = _bundle(native_inputs_sha256="b" * 64)
    with patch.object(transaction_fixture, "_bundle", return_value=data):
        receipt = transaction_fixture._run(tmp_path)  # noqa: SLF001
    layout = InstallLayout(tmp_path / "app")
    identifier = receipt.installation_id
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 60)
    context = resolve_support_context((layout, identifier), budget).context
    if context is None:
        pytest.fail("Installed context unavailable")
    return context, budget


def _installed_catalog(context: SupportContext) -> tuple[dict[str, Any], bytes]:
    """Bind a valid catalog fixture to the actual installed manifest and execution."""
    document, raw = _catalog_document()
    record = json.loads(raw)
    wheel = context.release / f"codex_session_gc-{context.consumer_version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        profile = archive.read("codex_session_gc/execution/closed_work_contract.json")
    native_inputs = _profile_native_inputs(profile)
    if native_inputs is None:
        pytest.fail("Synthetic installation profile declaration is unavailable")
    record["execution"] = {
        "helper_sha256": hashlib.sha256(
            (context.release / "codex-session-gc-native").read_bytes()
        ).hexdigest(),
        "profile_sha256": hashlib.sha256(profile).hexdigest(),
        "native_inputs_sha256": native_inputs,
    }
    raw = json.dumps(record, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    document["records"] = [{"sha256": digest, "size": len(raw)}]
    consumer = document["consumers"][0]
    consumer["manifest_sha256"] = context.binding.manifest_sha256
    consumer["version"] = context.consumer_version
    consumer["execution"] = record["execution"]
    consumer["decisions"][0]["record_sha256"] = digest
    return document, raw


def test_catalog_fixture_is_bound_to_installed_manifest(tmp_path: Path) -> None:
    """Sharing execution bytes alone does not establish consumer qualification."""
    context, _ = _qualified_context(tmp_path)
    document, raw = _installed_catalog(context)
    catalog = parse_catalog(json.dumps(document, sort_keys=True).encode())
    matching = resolve_version(catalog, context.binding.manifest_sha256, "0.177.1")
    assert matching.state is LookupState.SUPPORTED
    assert matching.decision is not None
    assert validate_assessment(catalog, context.binding.manifest_sha256, matching.decision, raw)
    other_manifest = "0" * 64 if context.binding.manifest_sha256 != "0" * 64 else "1" * 64
    other = resolve_version(catalog, other_manifest, "0.177.1")
    assert other.state is LookupState.CONSUMER_UNASSESSED


def _channel_responses(document: dict[str, Any], record: bytes) -> dict[str, bytes]:
    """Serve fixed publication endpoints; verifier output is a separate test double."""
    raw = json.dumps(document, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    bundle = b"fixture bundle"
    locator = {
        "locator_version": 1,
        "catalog": {"sha256": digest, "size": len(raw)},
        "bundle": {"sha256": hashlib.sha256(bundle).hexdigest(), "size": len(bundle)},
        "publication": {"run_id": 123, "run_attempt": 1},
    }
    run = {
        "id": 123,
        "run_attempt": 1,
        "repository": {"id": 1432041493, "full_name": REPOSITORY, "owner": {"id": 30294585}},
        "path": ".github/workflows/compatibility.yml",
        "head_branch": "main",
        "head_sha": "a" * 40,
        "event": "push",
    }
    jobs = {
        "total_count": 1,
        "jobs": [
            {
                "id": 456,
                "name": "Publish compatibility",
                "run_id": 123,
                "run_attempt": 1,
                "status": "completed",
                "conclusion": "success",
            }
        ],
    }
    endpoint = discovery.API_BASE + "/actions/runs/123/attempts/1"
    record_digest = hashlib.sha256(record).hexdigest()
    return {
        discovery.PAGES_BASE + "current.json": json.dumps(locator).encode(),
        endpoint: json.dumps(run).encode(),
        endpoint + "/jobs?per_page=100&page=1": json.dumps(jobs).encode(),
        discovery.PAGES_BASE + f"snapshots/{digest}/catalog.json": raw,
        discovery.PAGES_BASE + "publications/123/1/catalog.sigstore.json": bundle,
        discovery.RAW_BASE + f"/{'a' * 40}/compatibility/records/{record_digest}.json": record,
    }


def test_catalog_check_update_and_offline_withdrawal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A local verifier double exercises acquisition, installation binding and persisted state."""
    context, budget = _qualified_context(tmp_path)
    document, record = _installed_catalog(context)
    responses = _channel_responses(document, record)
    verifier = tmp_path / "gh-double"

    class VerifiedLease:
        def __init__(self, path: Path) -> None:
            self.path = path

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def read(self, size: int) -> bytes:
            return self.path.read_bytes()[:size]

        def validate(self) -> None:
            pass

    async def verify(path: Path, *_args: object, **_kwargs: object) -> VerifiedLease:
        # This double attests only the local flow; it does not establish a signature.
        return VerifiedLease(path)

    class Transport:
        async def get(
            self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
        ) -> None:
            data = responses[url]
            assert len(data) <= limit
            assert deadline > 0
            sink(data)

    async def preflight(*args: object, **kwargs: object) -> None:
        pass

    monkeypatch.setattr(verification, "preflight_gh", preflight)
    monkeypatch.setattr(verification, "verify_catalog_artifact", verify)
    verifier.write_text("test verifier")
    verifier.chmod(0o700)
    transport = Transport()
    helper = context.release / "codex-session-gc-native"

    async def run() -> None:
        def limits() -> discovery.CatalogLimits:
            return discovery.CatalogLimits(asyncio.get_running_loop().time() + 60)

        before = store.read_selection(context, budget)
        check = await intake.check_catalog(context, "0.177.1", verifier, transport, limits())
        assert check.outcome == "supported"
        assert store.read_selection(context, budget).token == before.token
        with pytest.raises(store.SupportStoreError, match="Observed helper differs"):
            await intake.update_catalog(context, check, transport, limits(), helper=verifier)
        assert store.read_selection(context, budget).token == before.token
        started, finish = threading.Event(), threading.Event()
        replace = store._replace_pin  # noqa: SLF001

        def pause_replace(
            directory: int,
            encoded: bytes,
            cancellation: threading.Event | None,
            name: str = "selection.json",
        ) -> str:
            started.set()
            if not finish.wait(15):
                msg = "Pin cancellation fixture timed out"
                raise TimeoutError(msg)
            return replace(directory, encoded, cancellation, name)

        with monkeypatch.context() as scoped:
            scoped.setattr(store, "_replace_pin", pause_replace)
            task = asyncio.create_task(
                intake.update_catalog(context, check, transport, limits(), helper=helper)
            )
            try:
                assert await asyncio.to_thread(started.wait, 15)
                task.cancel()
                await asyncio.sleep(0)
            finally:
                finish.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert store.read_selection(context, budget).token == before.token
        started.clear()
        finish.clear()

        def pause_after_replace(
            directory: int,
            encoded: bytes,
            cancellation: threading.Event | None,
            name: str = "selection.json",
        ) -> str:
            outcome = replace(directory, encoded, cancellation, name)
            started.set()
            if not finish.wait(15):
                msg = "Completed pin cancellation fixture timed out"
                raise TimeoutError(msg)
            return outcome

        with monkeypatch.context() as scoped:
            scoped.setattr(store, "_replace_pin", pause_after_replace)
            task = asyncio.create_task(
                intake.update_catalog(context, check, transport, limits(), helper=helper)
            )
            try:
                assert await asyncio.to_thread(started.wait, 15)
                task.cancel()
                await asyncio.sleep(0)
            finally:
                finish.set()
            assert await task == "selected"
        selected = store.read_selection(context, budget)
        assert isinstance(selected.selection, ImportedSupport)
        assert selected.selection.record_sha256 == hashlib.sha256(record).hexdigest()
        assert (
            store.resolve_channel_disposition(context, selected.selection, budget).status
            == "supported_as_observed"
        )
        document["revision"] = 2
        decision = document["consumers"][0]["decisions"][0]
        decision["state"] = "withdrawn"
        decision["reason"] = "Fixture withdrawal"
        responses.clear()
        responses.update(_channel_responses(document, record))
        withdrawn = await intake.check_catalog(context, "0.177.1", verifier, transport, limits())
        assert withdrawn.outcome == "withdrawn"
        assert store.read_selection(context, budget).token == selected.token
        responses.clear()
        offline = store.resolve_channel_disposition(context, selected.selection, budget)
        assert offline.status == "withdrawn"
        assert offline.revision == document["revision"]
        assert store.read_selection(context, budget).token == selected.token

    asyncio.run(run())

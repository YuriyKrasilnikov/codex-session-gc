# Copyright (c) 2026
"""Registry storage and per-request maintenance limits on disposable data."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, cast

import pytest

from codex_session_gc.resources.access import Grant, Right
from codex_session_gc.resources.maintenance import request
from codex_session_gc.resources.maintenance._storage import Storage
from codex_session_gc.resources.registry import Registry, version_id

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext


def _check(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, got {actual!r}")


def test_maintenance_budget(tmp_path: Path) -> None:
    """A free page is reusable, but still counts in the journal and temporary reserves."""
    service = tmp_path / "service"
    service.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    artifact = work / "result"
    artifact.write_bytes(b"data")
    registry = Registry.create(service / "registry", ())
    rights = frozenset({Right.OBSERVE, Right.ADMINISTER, Right.REGISTER, Right.PROTECT})
    actor = registry.provision(Grant("operator", "one", "", rights, (work,)))
    manifest: dict[str, object] = {
        "request_key": "first",
        "group": "outputs",
        "task": "build",
        "producer": "builder",
        "purpose": "short",
        "items": [{"path": str(artifact)}],
    }
    receipt = registry.request(actor, "register", manifest)
    version: dict[str, object] = {"version_id": version_id(artifact.stat())}
    registry.request(actor, "decide", {**version, "request_key": "hold", "decision": "keep"})
    _check_page_costs(registry, actor)
    usage = request(registry, actor, "maintenance_usage", version)
    _check("budget_bytes" in usage, expected=False)
    reserve = cast("int", usage["temporary_reserve_bytes"])
    exact = {**version, "budget_bytes": reserve}
    approved = request(registry, actor, "maintenance_preview", exact)
    _check(approved["temporary_budget_shortfall_bytes"], 0)
    _check(approved["stopped"], None)
    _check(approved["temporary_reserve_bytes"], reserve)
    low = {**version, "budget_bytes": reserve - 1}
    decision = {"decision": "erase_purpose", "confirmation": approved["confirmation"]}
    for result in (
        request(registry, actor, "maintenance_preview", low),
        request(registry, actor, "maintenance_apply", {**low, **decision}),
    ):
        _check(result["stopped"], "temporary_limit")
        _check(result["budget_bytes"], reserve - 1)
        _check(result["temporary_budget_shortfall_bytes"], 1)
        _check(result["journal_reserve_excess_bytes"], 0)
        _check(result["confirmation"], None)
        _check(result["removed"], 0)
    reopened = Registry(registry.path)
    _check(reopened.request(actor, "register", manifest), receipt)
    lookup = reopened.request(actor, "lookup", version)
    row = cast("list[dict[str, object]]", lookup["items"])[0]
    _check(row["purpose"], "short")
    _check(row["keep"], expected=True)
    _check(artifact.read_bytes(), b"data")


def _check_page_costs(registry: Registry, actor: AccessContext) -> None:
    with registry.transaction() as db:
        db.execute("CREATE TABLE scratch(data BLOB)")
        db.execute("INSERT INTO scratch VALUES(zeroblob(32768))")
        db.execute("DROP TABLE scratch")
    with registry.read() as db:
        ((pages,),) = db.execute("PRAGMA page_count").fetchall()
        ((size,),) = db.execute("PRAGMA page_size").fetchall()
        ((free,),) = db.execute("PRAGMA freelist_count").fetchall()
        modules = {name for (name,) in db.execute("PRAGMA module_list")}
    if not free:
        pytest.fail("Expected reusable pages")
    usage = request(registry, actor, "maintenance_usage", {})
    _check("budget_bytes" in usage, expected=False)
    _check(usage["storage_scope"], "registry")
    _check(usage["in_use_page_bytes"], (pages - free) * size)
    _check(usage["free_page_bytes"], free * size)
    _check(usage["physical_index_bytes"], None)
    _check(usage["physical_primary_bytes"], None)
    _check(usage["temporary_peak_bytes"], None)
    _check(
        usage["physical_breakdown_reason"],
        "not_measured" if "dbstat" in modules else "dbstat_unavailable",
    )


def test_journal_excess(tmp_path: Path) -> None:
    """Model one page beyond the journal limit without allocating a large database."""
    registry = Registry.create(tmp_path / "registry", ())
    with registry.read() as db:
        storage = Storage.measure(db)
    limit = cast("int", storage.report(registry.path)["journal_page_limit"])
    over = replace(storage, pages=limit + 1)
    report = over.report(registry.path)
    excess = over.journal_reserve - cast("int", report["journal_reserve_limit_bytes"])
    if excess <= 0:
        pytest.fail("Expected the next page to exceed the journal limit")
    _check(report["journal_reserve_excess_bytes"], excess)
    _check(over.stop(registry.path, over.temporary_reserve), "journal_limit")

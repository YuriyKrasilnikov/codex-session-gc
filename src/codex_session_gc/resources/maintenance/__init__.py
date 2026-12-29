# Copyright (c) 2026
"""Bounded logical purpose erasure, independent of file removal authority."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.resources.access import Right
from codex_session_gc.resources.registry import authorize
from codex_session_gc.resources.registry._model import Session
from codex_session_gc.resources.registry._validation import fields, number, require, text

from ._selection import Selection
from ._storage import MAX_BUDGET, Storage, bounded_work, sidecars

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.resources.registry._validation import Object


def request(registry: Registry, context: AccessContext, action: str, data: Object) -> Object:
    """Measure, preview, or commit one approved project version in a fresh transaction."""
    write = action == "maintenance_apply"
    require(condition=write or action in {"maintenance_preview", "maintenance_usage"})
    with registry.transaction() if write else registry.read() as db, bounded_work(db):
        authorize(db, context, Right.ADMINISTER)
        session = Session(db, authorize(db, context, Right.OBSERVE))
        storage = Storage.measure(db)
        result = storage.report(registry.path)
        if action == "maintenance_usage":
            fields(data, "version_id")
            if not data:
                return result
        elif write:
            fields(data, "version_id", "budget_bytes", "decision", "confirmation")
            require(condition=data.get("decision") == "erase_purpose")
            text(data.get("confirmation"))
        else:
            fields(data, "version_id", "budget_bytes")
        budget = number(data.get("budget_bytes", MAX_BUDGET), MAX_BUDGET)
        if action != "maintenance_usage":
            result.update(
                budget_bytes=budget,
                temporary_budget_shortfall_bytes=max(0, storage.temporary_reserve - budget),
            )
        selection = Selection(session, text(data.get("version_id")))
        selection.scan()
        result.update(selection.describe())
        stop = selection.stopped or storage.stop(registry.path, budget)
        if not selection.changes and not stop:
            stop = "nothing_eligible"
        result.update(stopped=stop, confirmation=None)
        if stop or action == "maintenance_usage":
            return result
        confirmation = selection.confirmation(budget)
        result["confirmation"] = confirmation
        if write:
            require(condition=confirmation == data["confirmation"])
            storage.constrain(db)
            initial = sidecars(registry.path)
            selection.erase(confirmation)
            current = sidecars(registry.path)
            result.update(
                removed=len(selection.changes),
                before_commit=current,
                sampled_sidecar_growth_bytes=sum(
                    max(0, size - initial[name]) for name, size in current.items()
                ),
            )
        return result

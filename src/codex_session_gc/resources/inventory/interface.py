# Copyright (c) 2026
"""Expose bounded metadata observations within a project's current visibility."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessPolicy, Right
from codex_session_gc.resources.registry import authorize, no_hidden_claims
from codex_session_gc.resources.registry._access import allowed
from codex_session_gc.resources.registry._query import PAGE_LIMIT
from codex_session_gc.resources.registry._validation import fields, number, require, text

from .scan import Inventory

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.registry import Registry

    from .observation import Report


def _inspect(inventory: Inventory, data: dict[str, object]) -> Report:
    if "paths" in data:
        fields(data, "paths")
        names = data["paths"]
        if isinstance(names, list) and 0 < len(names) <= PAGE_LIMIT:
            return inventory.observe(Path(text(name)) for name in names)
        raise ValueError
    fields(data, "directory", "limit")
    limit = number(data.get("limit", PAGE_LIMIT), PAGE_LIMIT)
    return inventory.directory(Path(text(data.get("directory"))), limit=limit)


def request(
    registry: Registry, context: AccessContext, action: str, data: dict[str, object]
) -> dict[str, object]:
    """Observe names once and refuse a mixed reply if a version is no longer visible."""
    require(condition=action == "scan")
    inventory = Inventory(AccessPolicy(registry, registry.service_roots), context)
    report = _inspect(inventory, data)
    versions = tuple(item.binding.version_id for item in report.items if item.binding)
    with registry.read() as db:
        authorize(db, context, Right.OBSERVE)
        if versions:
            allowed(condition=no_hidden_claims(db, context, versions))
    return {
        "observed_ns": report.observed_ns,
        "gaps": sorted(report.gaps),
        "totals": asdict(report.totals),
        "items": [
            {
                "path": str(item.path),
                "status": item.status,
                "version_id": item.binding.version_id if item.binding else None,
                "logical_bytes": item.logical_bytes,
                "allocated_bytes": item.allocated_bytes,
                "links": item.links,
                "modified_ns": item.mtime_ns,
            }
            for item in report.items
        ],
    }

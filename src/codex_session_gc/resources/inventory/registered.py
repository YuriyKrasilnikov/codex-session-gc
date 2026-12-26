# Copyright (c) 2026

"""Review registered groups through a read-only snapshot per request."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, AccessPolicy, Right
from codex_session_gc.resources.registry import (
    group_items,
    guard,
    no_hidden_claims,
    visible_versions,
)

from .planning import Claim, Manifest, Planner, Protection
from .scan import Inventory

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.sqlite_engine import Connection

    from .observation import Binding


@dataclass(frozen=True, slots=True, kw_only=True)
class RegisteredPlanner(Planner):
    """Read complete groups and holds in the same registry snapshot."""

    db: Connection

    def group(self, group_id: str) -> Manifest:
        """Collapse repeat declarations and flag conflicting version claims."""
        by_path: dict[Path, set[str]] = {}
        for row in group_items(self.db, self.inventory.context, group_id):
            name = row["path"]
            version = row["version_id"]
            if not isinstance(name, str) or not isinstance(version, str):
                raise AccessDeniedError
            by_path.setdefault(Path(name), set()).add(version)
        claims = tuple(
            Claim(
                path,
                next(iter(versions)) if len(versions) == 1 else None,
                disputed=len(versions) > 1,
                registered_versions=tuple(sorted(versions)),
            )
            for path, versions in by_path.items()
        )
        return Manifest(claims, len(claims), complete=True)


@contextmanager
def registered_planner(registry: Registry, context: AccessContext) -> Iterator[RegisteredPlanner]:
    """Open one read request. Reopen for the next page or revalidation."""
    inventory = Inventory(AccessPolicy(registry, registry.service_roots), context)
    inventory.grant()
    with registry.read() as db:

        def protections(binding: Binding) -> Protection:
            try:
                current = guard(db, context, binding.version_id, binding.path, right=Right.OBSERVE)
            except AccessDeniedError:
                return Protection(None, ())
            if current.blocked and not current.reasons:
                return Protection(current.revision, ("protected",))
            return Protection(current.revision, current.reasons)

        def versions_visible(required: tuple[str, ...], observed: tuple[str, ...]) -> bool:
            return (not required or visible_versions(db, context, required)) and (
                not observed or no_hidden_claims(db, context, observed)
            )

        yield RegisteredPlanner(inventory, protections, versions_visible, db=db)

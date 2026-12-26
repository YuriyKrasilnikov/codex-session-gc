# Copyright (c) 2026
"""Transaction-bound access and project membership checks."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, AccessPolicy, Grant, Right

from ._validation import encode

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.sqlite_engine import Connection


def allowed(*, condition: bool) -> None:
    if not condition:
        raise AccessDeniedError


@dataclass(frozen=True, slots=True)
class Source:
    db: Connection

    def current(self, actor: str) -> Grant | None:
        row = self.db.execute(
            "SELECT project,revision,rights,roots,sessions,current_session,current_actor "
            "FROM grants WHERE actor=?",
            (actor,),
        ).fetchone()
        if row is None:
            return None
        return Grant(
            actor,
            row[0],
            row[1],
            frozenset(map(Right, json.loads(row[2]))),
            tuple(map(Path, json.loads(row[3]))),
            frozenset(json.loads(row[4])),
            row[5],
            row[6],
        )


def authorize(db: Connection, context: AccessContext, right: Right) -> Grant:
    """Check the current grant in the caller's existing transaction."""
    return AccessPolicy(Source(db), ()).authorize(context, right)


def current(db: Connection, context: AccessContext) -> Grant:
    grant = Source(db).current(context.actor)
    if grant is None or grant.revision != context.revision or grant.project != context.project:
        raise AccessDeniedError
    return grant


def scope(grant: Grant) -> tuple[str, str, str]:
    return (
        grant.project,
        encode([str(root) for root in grant.roots]),
        encode(sorted(grant.sessions)),
    )


def visible(db: Connection, context: AccessContext, version: str) -> bool:
    """Check project membership without granting an operation capability."""
    return accessible(db, current(db, context), version)


def visible_versions(db: Connection, context: AccessContext, versions: tuple[str, ...]) -> bool:
    """Revalidate an entire selection under one current grant and snapshot."""
    return _all_visible(db, current(db, context), versions)


def accessible(db: Connection, grant: Grant, version: str) -> bool:
    """Require full visibility before revealing version-wide labels and events."""
    return _all_visible(db, grant, (version,))


def _all_visible(db: Connection, grant: Grant, versions: tuple[str, ...]) -> bool:
    return _permitted(db, grant, encode(versions), None)


def _permitted(
    db: Connection,
    grant: Grant,
    versions: str | None,
    group: str | None,
    *,
    registered: bool = True,
) -> bool:
    return (
        db.execute(
            """WITH requested(version) AS (
            SELECT value FROM json_each(?4)
            UNION ALL SELECT version_id FROM claims WHERE group_id=?5
        )
        SELECT 1 FROM requested
        LEFT JOIN claims AS x ON x.project=?1 AND x.version_id=requested.version
        WHERE (x.seq IS NULL AND ?6) OR (x.seq IS NOT NULL AND NOT EXISTS(
               SELECT 1 FROM json_each(?2) AS root
               WHERE instr(x.path,rtrim(root.value,'/') || '/')=1))
           OR (x.session IS NOT NULL AND x.session NOT IN (SELECT value FROM json_each(?3)))
        LIMIT 1""",
            (*scope(grant), versions, group, registered),
        ).fetchone()
        is None
    )


def group_access(db: Connection, grant: Grant, group: str) -> bool:
    row = db.execute(
        "SELECT done FROM batches WHERE project=? AND group_id=?",
        (grant.project, group),
    ).fetchone()
    if row is None or not _permitted(db, grant, None, group):
        raise AccessDeniedError
    return bool(row[0])


def no_hidden_claims(db: Connection, context: AccessContext, versions: tuple[str, ...]) -> bool:
    """Check direct observations for newly restricted claims, without proving membership."""
    return _permitted(db, current(db, context), encode(versions), None, registered=False)

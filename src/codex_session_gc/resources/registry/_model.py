# Copyright (c) 2026
"""Version-level holds and append-only events."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right, removal_blocked

from ._access import accessible, allowed, authorize
from ._validation import encode, require, uid

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext, Grant
    from codex_session_gc.sqlite_engine import Connection

    from ._validation import Object


@dataclass(frozen=True, slots=True)
class Guard:
    """Opaque revision and only the caller-visible reasons for retention."""

    version_id: str
    revision: str
    blocked: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Session:
    db: Connection
    grant: Grant

    @property
    def project(self) -> str:
        return self.grant.project

    def check(self, version: str) -> None:
        allowed(condition=accessible(self.db, self.grant, version))

    def record(self, version: str, detail: Object) -> None:
        self.db.execute("UPDATE versions SET revision=? WHERE version_id=?", (uid(), version))
        self.db.execute(
            "INSERT INTO facts(event_key,project,actor,version_id,observed_at,detail) "
            "VALUES(?,?,?,?,?,?)",
            (
                uid(),
                self.project,
                self.grant.actor,
                version,
                datetime.now(UTC).isoformat(),
                encode(detail),
            ),
        )

    def inspect(self, version: str, *, dispatching: bool = False) -> Guard:
        row = self.db.execute(
            _SINGLE,
            {"project": self.project, "version": version, "dispatching": dispatching},
        ).fetchone()
        if row is None:
            raise AccessDeniedError
        return guard_from_flags(version, row[0], row[1:])


# Both guard forms share the project and dependency predicate.
_DEPENDENCY_SCOPE = "kind='depend' AND project=:project"
_STREAM_DEPENDENCY = "v.version_id IN (SELECT target FROM links WHERE {scope})"
_SINGLE_DEPENDENCY = "EXISTS(SELECT 1 FROM links WHERE target=v.version_id AND {scope})"
_GUARD_TEMPLATE = """
 v.revision,v.removed,v.reserved AND NOT :dispatching,v.ambiguous,
 v.owner<>:project,v.pending IS NOT NULL,
 EXISTS(SELECT 1 FROM decisions WHERE version_id=v.version_id AND project=:project AND keep),
 EXISTS(SELECT 1 FROM uses WHERE version_id=v.version_id AND project=:project),
 {incoming},
 EXISTS(SELECT 1 FROM claims JOIN batches USING(group_id)
     WHERE version_id=v.version_id AND claims.project=:project AND NOT done),
 EXISTS(SELECT 1 FROM links WHERE version_id=v.version_id AND kind='dispute' AND project=:project),
 EXISTS(SELECT 1 FROM decisions WHERE version_id=v.version_id AND project<>:project AND keep
 UNION ALL SELECT 1 FROM uses WHERE version_id=v.version_id AND project<>:project
 UNION ALL SELECT 1 FROM links WHERE target=v.version_id AND kind='depend' AND project<>:project
 UNION ALL SELECT 1 FROM links WHERE version_id=v.version_id AND kind='dispute'
         AND project<>:project
 UNION ALL SELECT 1 FROM claims JOIN batches USING(group_id)
         WHERE version_id=v.version_id AND claims.project<>:project AND NOT done)
"""
_VERSION = " FROM versions v WHERE v.version_id=:version"
GUARD_COLUMNS = _GUARD_TEMPLATE.format(incoming=_STREAM_DEPENDENCY.format(scope=_DEPENDENCY_SCOPE))
_SINGLE_COLUMNS = _GUARD_TEMPLATE.format(
    incoming=_SINGLE_DEPENDENCY.format(scope=_DEPENDENCY_SCOPE)
)
_SINGLE = "SELECT " + _SINGLE_COLUMNS + _VERSION


GUARD_LABELS = (
    "removed",
    "reserved",
    "ambiguous",
    "not_owner",
    "transfer_pending",
    "keep",
    "use",
    "dependency",
    "incomplete",
    "disputed",
    "protected",
)


def guard_from_flags(version: str, revision: str, flags: tuple[object, ...]) -> Guard:
    """Interpret the shared SQL projection for a single version or a streamed query."""
    reasons = tuple(k for k, v in zip(GUARD_LABELS, flags, strict=True) if v)
    return Guard(
        version,
        revision,
        removal_blocked(
            protected=any(reason not in {"use", "dependency"} for reason in reasons),
            has_consumers=bool({"use", "dependency"}.intersection(reasons)),
        ),
        reasons,
    )


_DISPATCH: ContextVar[tuple[Connection, AccessContext, str] | None] = ContextVar(
    "dispatch", default=None
)


@contextmanager
def dispatch_version(db: Connection, context: AccessContext, version: str) -> Iterator[None]:
    """Scope the trusted journal's checked dispatch to one connection and version.

    The caller must have verified the owning attempt and target binding in this
    write transaction. Observation and other protections remain unchanged.
    """
    authorize(db, context, Right.REMOVE)
    allowed(
        condition=db.execute(
            "SELECT 1 FROM versions WHERE version_id=? AND reserved", (version,)
        ).fetchone()
        is not None
    )
    with _DISPATCH.set((db, context, version)):
        yield


def guard(
    db: Connection, context: AccessContext, version: str, path: Path, *, right: Right = Right.REMOVE
) -> Guard:
    """Revalidate a registered address and decisions within a caller-owned transaction.

    The executor must independently bind the live object and service exclusions to
    the effect before committing that transaction.
    """
    require(condition=right in (Right.OBSERVE, Right.REMOVE))
    session = Session(db, authorize(db, context, right))
    session.check(version)
    allowed(
        condition=db.execute(
            "SELECT 1 FROM claims WHERE project=? AND version_id=? AND path=?",
            (context.project, version, str(path)),
        ).fetchone()
        is not None
    )
    return session.inspect(
        version, dispatching=right == Right.REMOVE and _DISPATCH.get() == (db, context, version)
    )


def mark_removed(db: Connection, context: AccessContext, version: str, path: Path) -> None:
    """After a verified effect, prevent acquisition of that generation."""
    allowed(condition=not guard(db, context, version, path).blocked)
    db.execute("UPDATE versions SET removed=1 WHERE version_id=?", (version,))
    Session(db, authorize(db, context, Right.REMOVE)).record(
        version, {"kind": "deletion", "source": "executor", "path": str(path)}
    )


def reserve_version(db: Connection, version: str) -> None:
    """Persist the acquisition barrier with the journal's pre-dispatch record."""
    allowed(
        condition=db.execute(
            """UPDATE versions SET reserved=1 WHERE version_id=? AND NOT removed AND NOT reserved
        RETURNING version_id""",
            (version,),
        ).fetchone()
        is not None
    )


def settle_version(db: Connection, version: str, *, removed: bool) -> None:
    """Release a reservation only on a conclusive journal transition."""
    allowed(
        condition=db.execute(
            """UPDATE versions SET reserved=0,removed=?,
        revision=CASE WHEN ? THEN ? ELSE revision END
        WHERE version_id=? AND reserved AND (NOT removed OR ?) RETURNING version_id""",
            (removed, removed, uid(), version, removed),
        ).fetchone()
        is not None
    )

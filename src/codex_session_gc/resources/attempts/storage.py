# Copyright (c) 2026
"""Transactional storage of immutable review identity and version reservations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError
from codex_session_gc.resources.registry import guard, reserve_version, settle_version, visible

from .model import Intent, JournalError, Outcome, State

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.sqlite_engine import Connection

_SCHEMA = (
    "CREATE TABLE attempt_format(version INTEGER PRIMARY KEY) STRICT",
    "INSERT INTO attempt_format VALUES (1)",
    """CREATE TABLE attempt_operation(
        id TEXT PRIMARY KEY, project TEXT NOT NULL, actor TEXT NOT NULL,
        authority TEXT NOT NULL, executor TEXT NOT NULL, action TEXT NOT NULL,
        membership TEXT NOT NULL, revision TEXT NOT NULL, total INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE attempt_item(
        op TEXT NOT NULL REFERENCES attempt_operation(id), ordinal INTEGER NOT NULL,
        version TEXT NOT NULL, binding TEXT NOT NULL, revision TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'unattempted'
            CHECK(state IN ('unattempted','refused','confirmed','uncertain')),
        evidence TEXT, PRIMARY KEY(op, ordinal), UNIQUE(op, version),
        CHECK(state IN ('unattempted','uncertain') OR length(coalesce(evidence,'')) > 0)
    ) STRICT""",
    """CREATE UNIQUE INDEX attempt_reservation ON attempt_item(version)
        WHERE state IN ('uncertain','confirmed')""",
    """CREATE TABLE attempt_reconciliation(
        op TEXT NOT NULL, ordinal INTEGER NOT NULL, actor TEXT NOT NULL,
        authority TEXT NOT NULL, prior_evidence TEXT, state TEXT NOT NULL,
        evidence TEXT NOT NULL, PRIMARY KEY(op,ordinal),
        FOREIGN KEY(op,ordinal) REFERENCES attempt_item(op,ordinal)
    ) STRICT""",
)


def check_format(db: Connection, *, install: bool = False) -> None:
    """Install once inside the registry write transaction or require a known format."""
    if (
        db.execute("SELECT 1 FROM sqlite_schema WHERE name GLOB 'attempt_*' LIMIT 1").fetchone()
        is None
    ):
        if not install:
            raise AccessDeniedError
        for statement in _SCHEMA:
            db.execute(statement)
    if db.execute("SELECT version FROM attempt_format LIMIT 2").fetchall() != [(1,)]:
        raise JournalError


def require_visible(db: Connection, context: AccessContext, version: str) -> None:
    """Keep hidden targets out of summaries and item details."""
    if not visible(db, context, version):
        raise AccessDeniedError


def begin(db: Connection, context: AccessContext, intent: Intent) -> bool:
    """Persist the entire ordered intent or compare a previous submission exactly."""
    check_format(db, install=True)
    key = intent.operation_id
    metadata = (
        context.project,
        context.actor,
        context.revision,
        intent.executor,
        "unlink_one_name",
        intent.membership,
        intent.revision,
        len(intent.targets),
    )
    old = db.execute(
        """SELECT project,actor,authority,executor,action,membership,revision,total
        FROM attempt_operation WHERE id=?""",
        (key,),
    ).fetchone()
    if old is not None and old[0] != context.project:
        raise AccessDeniedError
    if old is not None and old != metadata:
        raise JournalError
    if old is None:
        db.execute("INSERT INTO attempt_operation VALUES(?,?,?,?,?,?,?,?,?)", (key, *metadata))
    for index, target in enumerate(intent.targets):
        if old is None:
            # Validate the address now. A hold may change before dispatch and
            # must affect only this item, never invalidate the whole selection.
            guard(db, context, target.version_id, target.path)
        else:
            require_visible(db, context, target.version_id)
        row = (key, index, target.version_id, target.binding(), target.revision)
        if old is None:
            db.execute(
                "INSERT INTO attempt_item(op,ordinal,version,binding,revision) VALUES(?,?,?,?,?)",
                row,
            )
        elif (
            db.execute(
                """SELECT op,ordinal,version,binding,revision FROM attempt_item
            WHERE op=? AND ordinal=?""",
                (key, index),
            ).fetchone()
            != row
        ):
            raise JournalError
    return old is None


def reserve(db: Connection, key: str, index: int, version: str) -> bool:
    """Order competing requests while holding the registry write lock."""
    busy = db.execute(
        """SELECT 1 FROM attempt_item WHERE version=?
        AND state IN ('uncertain','confirmed')""",
        (version,),
    ).fetchone()
    state, evidence = (State.REFUSED, "unavailable") if busy else (State.UNCERTAIN, None)
    if (
        db.execute(
            """UPDATE attempt_item SET state=?,evidence=? WHERE op=? AND ordinal=?
        AND version=? AND state='unattempted' RETURNING ordinal""",
            (state, evidence, key, index, version),
        ).fetchone()
        is None
    ):
        raise JournalError
    if busy is None:
        reserve_version(db, version)
    return busy is None


def finish(db: Connection, key: str, index: int, outcome: Outcome) -> None:
    """Resolve only an existing dispatch reservation."""
    row = db.execute(
        """UPDATE attempt_item SET state=?, evidence=?
        WHERE op=? AND ordinal=? AND state='uncertain' RETURNING version""",
        (outcome.state, outcome.evidence, key, index),
    ).fetchone()
    if row is None:
        raise JournalError
    if outcome.state is not State.UNCERTAIN:
        settle_version(db, row[0], removed=outcome.state is State.CONFIRMED)

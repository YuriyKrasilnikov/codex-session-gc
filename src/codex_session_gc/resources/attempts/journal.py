# Copyright (c) 2026
"""Commit uncertainty before calling a trusted single-file executor."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.registry import authorize, dispatch_version, guard

from .model import Intent, Item, JournalError, Outcome, Page, State, Target, validate
from .storage import begin, check_format, finish, require_visible, reserve

if TYPE_CHECKING:
    from collections.abc import Callable

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.sqlite_engine import Connection

_MAX_PAGE = 100


def _result(states: set[State]) -> str:
    if State.CONFIRMED in states and len(states) > 1:
        return "partial"
    if State.UNCERTAIN in states:
        return State.UNCERTAIN
    if State.REFUSED in states:
        return State.REFUSED
    return next(iter(states))


def _check(db: Connection, context: AccessContext, key: str) -> str:
    """Authorize the entire result before exposing counts, ordinals or outcomes."""
    authorize(db, context, Right.OBSERVE)
    validate(key)
    check_format(db)
    row = db.execute(
        "SELECT total FROM attempt_operation WHERE id=? AND project=?", (key, context.project)
    ).fetchone()
    if row is None:
        raise AccessDeniedError
    states = set()
    count = 0
    for ordinal, version, state in db.execute(
        "SELECT ordinal,version,state FROM attempt_item WHERE op=? ORDER BY ordinal", (key,)
    ):
        if ordinal != count:
            raise JournalError
        require_visible(db, context, version)
        states.add(State(state))
        count += 1
    if count != row[0] or not states:
        raise JournalError
    return _result(states)


def _authorize_dispatch(db: Connection, context: AccessContext, version: str) -> None:
    check_format(db)
    authorize(db, context, Right.OBSERVE)
    authorize(db, context, Right.REMOVE)
    require_visible(db, context, version)


class Journal:
    """Durable attempts in the same transaction domain as registry decisions."""

    def __init__(self, registry: Registry) -> None:
        """Share the operator-selected database with the execution gate."""
        self._registry = registry

    def submit(
        self,
        context: AccessContext,
        intent: Intent,
        worker: Callable[[Connection, Target], Outcome],
        *,
        precheck: Callable[[Target], None] | None = None,
    ) -> Page:
        """Dispatch only from the original submission of a confirmed exact intent.

        The optional read-only precheck runs outside registry transactions after
        committing intent. An exception leaves this and later items unattempted.
        The trusted worker must check the filesystem binding, record verified effects
        and leave transaction ownership to the journal. Exceptions propagate.
        """
        with self._registry.transaction() as db:
            authorize(db, context, Right.OBSERVE)
            authorize(db, context, Right.REMOVE)
            created = begin(db, context, intent)
        key = intent.operation_id
        if created:
            for index, target in enumerate(intent.targets):
                if precheck is not None:
                    with self._registry.read() as db:
                        _authorize_dispatch(db, context, target.version_id)
                    precheck(target)
                with self._registry.transaction() as db:
                    _authorize_dispatch(db, context, target.version_id)
                    reserved = reserve(db, key, index, target.version_id)
                if not reserved:
                    continue
                with self._registry.transaction() as db:
                    _authorize_dispatch(db, context, target.version_id)
                    if (
                        db.execute(
                            """SELECT 1 FROM attempt_item WHERE op=? AND ordinal=?
                        AND version=? AND binding=? AND revision=?
                        AND state='uncertain' AND evidence IS NULL""",
                            (key, index, target.version_id, target.binding(), target.revision),
                        ).fetchone()
                        is None
                    ):
                        break
                    with dispatch_version(db, context, target.version_id):
                        current = guard(db, context, target.version_id, target.path)
                        if current.blocked or current.revision != target.revision:
                            outcome = Outcome(State.REFUSED, "unavailable")
                        else:
                            outcome = worker(db, target)
                    finish(db, key, index, outcome)
                if outcome.state is State.UNCERTAIN:
                    break
        return self.status(context, key)

    def status(
        self, context: AccessContext, operation_id: str, *, offset: int = 0, limit: int = _MAX_PAGE
    ) -> Page:
        """Read one authorized page without opening any target path."""
        if (
            type(limit) is not int
            or type(offset) is not int
            or not 1 <= limit <= _MAX_PAGE
            or not 0 <= offset < 2**63
        ):
            raise JournalError
        with self._registry.read() as db:
            result = _check(db, context, operation_id)
            rows = db.execute(
                """SELECT ordinal,version,state,evidence FROM attempt_item
                WHERE op=? AND ordinal>=? ORDER BY ordinal LIMIT ?""",
                (operation_id, offset, limit + 1),
            ).fetchall()
            items = tuple(Item(i, v, State(s), e) for i, v, s, e in rows[:limit])
            return Page(operation_id, result, items, offset + limit if len(rows) > limit else None)

    def reconcile(
        self,
        context: AccessContext,
        operation_id: str,
        index: int,
        version_id: str,
        outcome: Outcome,
    ) -> Page:
        """Record independently verified evidence from a trusted administrator."""
        return self.reconcile_verified(
            context, operation_id, index, version_id, lambda _db: outcome
        )

    def reconcile_verified(
        self,
        context: AccessContext,
        operation_id: str,
        index: int,
        version_id: str,
        verify: Callable[[Connection], Outcome],
    ) -> Page:
        """Verify evidence and record the outcome in one authorized transaction.

        The trusted verifier may inspect existing receipts only. Do not accept
        a caller's assertion of success or perform any filesystem effect.
        """
        if type(index) is not int or not 0 <= index < 2**63:
            raise JournalError
        with self._registry.transaction() as db:
            authorize(db, context, Right.ADMINISTER)
            _check(db, context, operation_id)
            row = db.execute(
                """SELECT state,evidence FROM attempt_item
                WHERE op=? AND ordinal=? AND version=?""",
                (operation_id, index, version_id),
            ).fetchone()
            if row is None:
                raise AccessDeniedError
            outcome = verify(db)
            if outcome.state not in (State.REFUSED, State.CONFIRMED):
                raise JournalError
            if row[0] == State.UNCERTAIN:
                db.execute(
                    """INSERT INTO attempt_reconciliation VALUES(?,?,?,?,?,?,?)""",
                    (
                        operation_id,
                        index,
                        context.actor,
                        context.revision,
                        row[1],
                        outcome.state,
                        outcome.evidence,
                    ),
                )
                finish(db, operation_id, index, outcome)
            elif db.execute(
                """SELECT actor,authority,state,evidence FROM attempt_reconciliation
                WHERE op=? AND ordinal=?""",
                (operation_id, index),
            ).fetchone() != (context.actor, context.revision, outcome.state, outcome.evidence):
                raise JournalError
        return self.status(context, operation_id, offset=index)

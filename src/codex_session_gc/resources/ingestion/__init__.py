# Copyright (c) 2026
"""Explicit project history imports and body-free inspection of committed evidence."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.history import Coverage, Limits, Report
from codex_session_gc.resources.registry import authorize
from codex_session_gc.resources.registry._validation import fields, number, text, uid

from ._batch import Batch, selected
from ._storage import Checkpoint, Scope

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.registry import Registry


_MAX = 64 * 1024 * 1024


def _summary(point: Checkpoint) -> dict[str, object]:
    data = asdict(point)
    data["running"] = bool(data.pop("ticket"))
    data.pop("prefix")
    data["attribution"] = "unverified"
    if point.coverage == Coverage.REPLAY_LIMIT:
        data["recovery"] = "increase_budget_or_select_plain"
    if point.coverage == Coverage.RECORD_BUDGET:
        data["recovery"] = "increase_record_budget"
    if point.coverage == Coverage.VERIFYING:
        data["recovery"] = "continue_verification"
    return data


def _snapshot(registry: Registry, scope: Scope, data: dict[str, object]) -> dict[str, object]:
    fields(data, "session", "after", "limit", "ranges_after")
    after = number(data.get("after", 0), 2**63 - 1)
    limit = number(data.get("limit", 20), 100)
    if not limit:
        raise ValueError
    with registry.read() as db:
        scope.authorize(db, Right.OBSERVE)
        point = scope.read(db)
        result = _summary(point)
        result.update(events=[], after=None, session=scope.session)
        if not point.revision:
            return result
        result["prior_incomplete"] = (
            db.execute(
                """SELECT 1 FROM history_ranges
        WHERE scope=? AND revision<? AND (gaps>0 OR coverage IN
        ('changed','truncated','malformed','unavailable','unsupported')) LIMIT 1""",
                (scope.key, point.revision),
            ).fetchone()
            is not None
        )
        if "ranges_after" in data:
            names = [
                "revision",
                "path",
                "generation",
                "decoder",
                "boundary",
                "position",
                "coverage",
                "gaps",
            ]
            entries = db.execute(
                """SELECT revision,path,generation,decoder,boundary,position,coverage,gaps
            FROM history_ranges WHERE scope=? AND revision>? ORDER BY revision LIMIT ?""",
                (scope.key, number(data["ranges_after"], 2**63 - 1), limit + 1),
            ).fetchall()
            result["ranges"] = [dict(zip(names, row, strict=True)) for row in entries[:limit]]
            result["ranges_after"] = entries[limit - 1][0] if len(entries) > limit else None
        cursor = db.execute(
            """SELECT seq,event_id,path,renamed_to,operation,outcome,actor,turn,
            item,ordinal,recorded_thread,basis,boundary,ambiguous,revision FROM history_events
            WHERE scope=? AND seq>? ORDER BY seq LIMIT ?""",
            (scope.key, after, limit + 1),
        )
        names = [
            "seq",
            "event_id",
            "path",
            "renamed_to",
            "operation",
            "outcome",
            "actor",
            "turn",
            "item",
            "ordinal",
            "recorded_thread",
            "basis",
            "boundary",
            "ambiguous",
            "revision",
        ]
        rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        if any(
            not scope.visible(row["path"]) or not scope.visible(row["renamed_to"])
            for row in rows[:limit]
        ):
            raise AccessDeniedError
        result["events"] = rows[:limit]
        result["after"] = rows[limit - 1]["seq"] if len(rows) > limit else None
        return result


def _cancel(registry: Registry, scope: Scope) -> dict[str, object]:
    with registry.transaction() as db:
        scope.authorize(db, Right.REGISTER)
        point = scope.read(db)
        if point.ticket:
            point = replace(
                point, ticket="", coverage=Coverage.CANCELLED, revision=point.revision + 1
            )
            scope.save(db, point)
        return _summary(point)


def _ingest(registry: Registry, scope: Scope, data: dict[str, object]) -> dict[str, object]:
    fields(data, "session", "path", "physical", "decoded")
    limits = Limits(
        number(data.get("physical", _MAX), _MAX), number(data.get("decoded", _MAX), _MAX)
    )
    path = Path(text(data.get("path"), 4096))
    with registry.read() as db:
        scope.authorize(db, Right.REGISTER)
    try:
        source = selected(registry, scope, path)
    except OSError:
        source = None
    with _reservation(registry, scope) as (ticket, old):
        batch = None
        if source:
            batch = Batch(registry, scope, ticket, old, source)
            report = batch.run(limits)
        else:
            report = Report("", Coverage.UNAVAILABLE)
        with registry.transaction() as db:
            scope.authorize(db, Right.REGISTER)
            if scope.read(db).ticket != ticket:
                return {"coverage": Coverage.CANCELLED}
            point = (
                batch.commit(db, report)
                if batch
                else replace(old, coverage=report.coverage, revision=old.revision + 1)
            )
            if replace(point, revision=old.revision, ticket="") == replace(old, ticket=""):
                point = replace(old, ticket="")
            else:
                scope.save(db, point)
            result = _summary(point)
            result.update(
                physical=report.physical,
                decoded=report.decoded,
                failed_allowance=report.failed_allowance,
                parsed=batch.parsed if batch else 0,
                verified_position=batch.position
                if batch and report.coverage == Coverage.VERIFYING
                else None,
            )
            return result


@contextmanager
def _reservation(registry: Registry, scope: Scope) -> Iterator[tuple[str, Checkpoint]]:
    """A retry supersedes abandoned work. A failed batch cannot clear another writer's ticket."""
    ticket = uid()
    with registry.transaction() as db:
        scope.authorize(db, Right.REGISTER)
        old = scope.start(db, ticket)
    try:
        yield ticket, old
    finally:
        with registry.read() as db:
            scope.authorize(db, Right.REGISTER)
            ours = scope.read(db).ticket == ticket
        if ours:
            with registry.transaction() as db:
                scope.authorize(db, Right.REGISTER)
                db.execute(
                    "UPDATE history_sources SET ticket='' WHERE scope=? AND ticket=?",
                    (scope.key, ticket),
                )


def request(
    registry: Registry, context: AccessContext, action: str, data: dict[str, object]
) -> dict[str, object]:
    """Require both a selected session and separate history authority on every call."""
    with registry.read() as db:
        grant = authorize(db, context, Right.READ_HISTORY)
        scope = Scope(
            context,
            text(data.get("session")),
            tuple(sorted(map(str, grant.roots))),
            registry.service_roots,
        )
    if action == "history_snapshot":
        return _snapshot(registry, scope, data)
    if action == "history_cancel":
        fields(data, "session")
        return _cancel(registry, scope)
    if action == "history_import":
        return _ingest(registry, scope, data)
    raise AccessDeniedError

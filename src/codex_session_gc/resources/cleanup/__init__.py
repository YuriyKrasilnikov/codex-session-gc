# Copyright (c) 2026
"""Explicit group confirmation and recovery independent of client connections."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.attempts import Intent, Journal, JournalError, Outcome, State
from codex_session_gc.resources.registry import authorize

from .effect import Executor, Job
from .plan import DEFAULT_BUDGET, create, decode, load

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.attempts import Page
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.sqlite_engine import Connection

type Object = dict[str, object]

_EXECUTOR = "finished_outputs_v1"
_MAX_LIMIT = 100


def _key(value: object) -> str:
    if not isinstance(value, str) or not value or not value.isprintable():
        raise JournalError
    return value


def _offset(value: object) -> int:
    if type(value) is not int or not 0 <= value < 2**63:
        raise JournalError
    return value


def _limits(data: Object) -> tuple[int, int]:
    limit = _offset(data.pop("limit", _MAX_LIMIT))
    if not 1 <= limit <= _MAX_LIMIT:
        raise JournalError
    return _offset(data.pop("offset", 0)), limit


def _plan(registry: Registry, context: AccessContext, data: Object) -> Object:
    offset, limit = _limits(data)
    if "group_id" in data and data.keys() <= {"group_id", "read_budget_bytes"}:
        budget = _offset(data.get("read_budget_bytes", DEFAULT_BUDGET))
        plan = create(registry, context, _key(data["group_id"]), budget)
    elif data.keys() == {"plan_id"}:
        with registry.read() as db:
            plan = load(db, context, _key(data["plan_id"]))
    else:
        raise JournalError
    return plan.page(offset, limit)


def _confirm(registry: Registry, context: AccessContext, data: Object) -> Page:
    if (
        data.keys() != {"plan_id", "digest", "confirm", "operation_id"}
        or data["confirm"] is not True
    ):
        raise JournalError
    with registry.read() as db:
        authorize(db, context, Right.REMOVE)
        authorize(db, context, Right.FINISHED_OUTPUTS)
        plan = load(db, context, _key(data["plan_id"]))
    digest = plan.digest()
    if digest != data["digest"]:
        raise AccessDeniedError
    candidates = plan.candidates()
    intent = Intent(_key(data["operation_id"]), _EXECUTOR, digest, plan.key, tuple(candidates))
    executor = Executor(context, registry, candidates)
    return Journal(registry).submit(context, intent, executor, precheck=executor.prepare)


def _reconcile(registry: Registry, context: AccessContext, data: Object) -> Page:
    if data.keys() != {"operation_id", "index", "version_id"}:
        raise JournalError
    operation = _key(data["operation_id"])
    index = _offset(data["index"])
    version = _key(data["version_id"])

    def verify(db: Connection) -> Outcome:
        grant = authorize(db, context, Right.FINISHED_OUTPUTS)
        row = db.execute(
            """SELECT p.id,p.digest,p.payload,i.binding,i.revision
        FROM attempt_operation a JOIN cleanup_plan p
        ON p.id=a.revision AND p.digest=a.membership AND p.actor=a.actor
        AND p.authority=a.authority AND p.project=a.project AND p.format=1
        JOIN attempt_item i ON i.op=a.id
        WHERE a.id=? AND a.executor=? AND a.project=? AND i.ordinal=? AND i.version=?""",
            (operation, _EXECUTOR, context.project, index, version),
        ).fetchone()
        if not row:
            raise AccessDeniedError
        candidates = decode(row[0], row[1], row[2], context, db).candidates()
        if index >= len(candidates):
            raise JournalError
        target = tuple(candidates)[index]
        if (
            target.version_id != version
            or target.binding() != row[3]
            or target.revision != row[4]
            or not Job(context, grant, registry.service_roots).unchanged(
                target, candidates[target][0]
            )
        ):
            raise JournalError
        return Outcome(State.REFUSED, "reviewed file still present and unchanged")

    return Journal(registry).reconcile_verified(context, operation, index, version, verify)


def request(registry: Registry, context: AccessContext, action: str, data: Object) -> Object:
    """Reject extra selectors, caller-supplied outcomes and implicit confirmation."""
    if action == "plan":
        return _plan(registry, context, data.copy())
    if action == "confirm":
        page = _confirm(registry, context, data)
    elif action == "status" and data.keys() <= {"operation_id", "offset", "limit"}:
        offset, limit = _limits(data.copy())
        page = Journal(registry).status(
            context, _key(data.get("operation_id")), offset=offset, limit=limit
        )
    elif action == "reconcile":
        page = _reconcile(registry, context, data)
    else:
        raise JournalError
    return {
        "operation_id": page.operation_id,
        "result": page.result,
        "items": [asdict(item) for item in page.items],
        "next_offset": page.next_offset,
    }

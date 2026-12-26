# Copyright (c) 2026
"""Durable local resources independent of session storage."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.version import version_id

from ._access import (
    allowed,
    authorize,
    current,
    group_access,
    no_hidden_claims,
    visible,
    visible_versions,
)
from ._decide import KINDS, RIGHTS, SOURCES, decide
from ._manifest import complete, register
from ._model import (
    Guard,
    Session,
    dispatch_version,
    guard,
    mark_removed,
    reserve_version,
    settle_version,
)
from ._query import COLUMNS, group_items, page
from ._store import Store
from ._validation import MAX_REQUEST, RegistryError, digest, encode, fields, require, text

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext, Grant

    from ._validation import Object

__all__ = [
    "MAX_REQUEST",
    "Guard",
    "Registry",
    "RegistryError",
    "authorize",
    "dispatch_version",
    "group_items",
    "guard",
    "mark_removed",
    "no_hidden_claims",
    "reserve_version",
    "settle_version",
    "version_id",
    "visible",
    "visible_versions",
]

_READS = {"lookup", "due", "events"}


def _discovery(grant: Grant) -> Object:
    actions = ["discover"]
    if Right.OBSERVE in grant.rights:
        actions.extend(sorted(_READS))
    if Right.REGISTER in grant.rights:
        actions.extend(("register", "complete"))
    decisions = sorted(k for k, v in RIGHTS.items() if v in grant.rights)
    if decisions:
        actions.append("decide")
    return {
        "actions": actions,
        "decisions": decisions,
        "rights": sorted(grant.rights),
        "fields": [
            *COLUMNS,
            "tags",
            "keep",
            "candidate",
            "blocked",
            "reasons",
            "revision",
            "relationships",
            "cycle",
            "more",
        ],
        "source_quality": sorted(SOURCES | {"manifest", "decision", "executor"}),
        "fact_kinds": sorted(KINDS),
    }


def _replay(session: Session, data: Object, fingerprint: str) -> Object | None:
    row = session.db.execute(
        "SELECT fingerprint,result FROM replies WHERE project=? AND request_key=?",
        (session.project, text(data.get("request_key"))),
    ).fetchone()
    if not row:
        return None
    require(condition=row[0] == fingerprint)
    result: Object = json.loads(row[1])
    if "group_id" in result or "group_id" in data:
        group_access(session.db, session.grant, text(result.get("group_id", data.get("group_id"))))
    if "session" in data:
        allowed(condition=text(data["session"]) in session.grant.sessions)
    for key in ("version_id", "target"):
        if key in data:
            session.check(text(data[key]))
    return result


class Registry(Store):
    """Project registry for clients sharing an operator-selected SQLite database."""

    def request(
        self, context: AccessContext, action: str, data: dict[str, object]
    ) -> dict[str, object]:
        """Dispatch one bounded client request under a freshly checked launch grant."""
        fingerprint = digest([action, data])
        with self.transaction() as db:
            grant = current(db, context)
            if action == "discover":
                fields(data)
                return _discovery(grant)
            session = Session(db, grant)
            if action in _READS:
                authorize(db, context, Right.OBSERVE)
                return page(session, action, data)
            if action == "decide":
                allowed(condition=RIGHTS.get(text(data.get("decision"))) in grant.rights)
            elif action in {"register", "complete"}:
                authorize(db, context, Right.REGISTER)
            else:
                raise AccessDeniedError
            replay = _replay(session, data, fingerprint)
            if replay is not None:
                return replay
            if action == "register":
                result = register(session, data, self.service_roots)
            elif action == "complete":
                result = complete(session, data)
            else:
                result = decide(session, data)
            db.execute(
                "INSERT INTO replies VALUES(?,?,?,?)",
                (session.project, data["request_key"], fingerprint, encode(result)),
            )
            return result

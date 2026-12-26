# Copyright (c) 2026
"""Attributed project decisions with independently releasable obligations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right

from ._access import allowed, group_access
from ._manifest import links
from ._validation import encode, fields, instant, require, tags, text, uid

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ._model import Session
    from ._validation import Object

GROUP_DECISIONS = {"annotate", "review", "candidate", "withdraw", "keep", "unkeep"}
RELATIONS = {"depend", "unlink", "successor", "dispute"}
RIGHTS = {
    "annotate": Right.REGISTER,
    "fact": Right.REGISTER,
    "transfer": Right.ADMINISTER,
    "accept": Right.ADMINISTER,
    "unkeep": Right.ADMINISTER,
    **dict.fromkeys(
        ("review", "candidate", "withdraw", "use", "release", "keep", *RELATIONS), Right.PROTECT
    ),
}
KINDS = {
    "creation",
    "edit",
    "read",
    "execution",
    "move",
    "use",
    "release",
    "ownership",
    "deletion",
    "missing",
    "present",
}
SOURCES = {"intent", "tool_result", "claim", "observation"}


def _parameters(session: Session, decision: str, data: Object) -> Object:
    if decision == "annotate":
        return _annotation(data)
    if decision in {"review", "use", "release", "transfer"}:
        return _scalar(decision, data)
    if decision in RELATIONS:
        return _relation(session, decision, data)
    if decision == "fact":
        return _fact(session, data)
    return fields(data)


def _relation(session: Session, decision: str, data: Object) -> Object:
    target = text(data.get("target"))
    session.check(target)
    if decision == "successor":
        fields(data, "target", "reproduction")
        return {"target": target, "reproduction": text(data.get("reproduction"))}
    fields(data, "target")
    return {"target": target}


def _fact(session: Session, data: Object) -> Object:
    fields(data, "kind", "source", "occurred_at", "session", "participant", "call")
    require(condition=text(data.get("kind")) in KINDS and text(data.get("source")) in SOURCES)
    result = {**data, **links(session, data)}
    if "occurred_at" in data:
        result["occurred_at"] = instant(data["occurred_at"])
    return result


def _selection(session: Session, data: Object, decision: str) -> Iterator[str]:
    if "group_id" not in data:
        yield text(data.get("version_id"))
        return
    require(condition=decision in GROUP_DECISIONS and "version_id" not in data)
    group = text(data["group_id"])
    require(condition=group_access(session.db, session.grant, group))
    for row in session.db.execute(
        "SELECT DISTINCT version_id FROM claims WHERE group_id=?", (group,)
    ):
        yield row[0]


def _live(session: Session, version: str, *, acquiring: bool = False) -> None:
    session.check(version)
    allowed(
        condition=session.db.execute(
            "SELECT 1 FROM versions WHERE version_id=? AND NOT removed AND NOT (? AND reserved)",
            (version, acquiring),
        ).fetchone()
        is not None
    )


def _change(session: Session, version: str, decision: str, args: Object) -> None:
    db = session.db
    key = session.project, version
    if decision in {"keep", "unkeep"}:
        db.execute(
            "UPDATE decisions SET keep=? WHERE project=? AND version_id=?",
            (decision == "keep", *key),
        )
    elif decision in {"candidate", "withdraw"}:
        db.execute(
            "UPDATE decisions SET candidate=? WHERE project=? AND version_id=?",
            (decision == "candidate", *key),
        )
    elif decision in {"review", "annotate"}:
        db.execute(
            """UPDATE claims SET purpose=coalesce(?,purpose),tags=coalesce(?,tags),
            review_at=coalesce(?,review_at) WHERE project=? AND version_id=?
            AND (? IS NULL OR group_id=?)""",
            (
                args.get("purpose"),
                encode(args["tags"]) if "tags" in args else None,
                args.get("review_at"),
                *key,
                args.get("group_id"),
                args.get("group_id"),
            ),
        )
    elif decision == "use":
        db.execute("INSERT OR IGNORE INTO uses VALUES(?,?,?)", (*key, args["task"]))
    elif decision == "release":
        db.execute(
            "DELETE FROM uses WHERE project=? AND version_id=? AND task=?", (*key, args["task"])
        )
    elif decision in RELATIONS:
        _link(session, version, decision, args)
    elif decision in {"transfer", "accept"}:
        _transfer(session, version, args)


def _link(session: Session, version: str, decision: str, args: Object) -> None:
    target = text(args["target"])
    require(condition=target != version)
    db = session.db
    key = session.project, version, target
    if decision == "unlink":
        allowed(
            condition=db.execute(
                "DELETE FROM links WHERE project=? AND version_id=? AND target=? "
                "AND kind='depend' RETURNING target",
                key,
            ).fetchone()
            is not None
        )
    else:
        _live(session, target, acquiring=True)
        db.execute(
            "INSERT OR REPLACE INTO links VALUES(?,?,?,?,?)",
            (*key, decision, args.get("reproduction")),
        )
    db.execute("UPDATE versions SET revision=? WHERE version_id=?", (uid(), target))


def _transfer(session: Session, version: str, args: Object) -> None:
    db = session.db
    if "project" in args:
        recipient = text(args["project"])
        allowed(
            condition=recipient != session.project
            and db.execute(
                "SELECT 1 FROM versions WHERE version_id=? AND owner=? AND pending IS NULL",
                (version, session.project),
            ).fetchone()
            is not None
        )
        db.execute("UPDATE versions SET pending=? WHERE version_id=?", (recipient, version))
    else:
        allowed(
            condition=db.execute(
                "SELECT 1 FROM versions WHERE version_id=? AND pending=?",
                (version, session.project),
            ).fetchone()
            is not None
        )
        db.execute(
            "UPDATE versions SET owner=?,pending=NULL WHERE version_id=?",
            (session.project, version),
        )


def decide(session: Session, data: Object) -> Object:
    decision = text(data.get("decision"))
    if RIGHTS.get(decision) not in session.grant.rights:
        raise AccessDeniedError
    args = _parameters(
        session,
        decision,
        {
            k: v
            for k, v in data.items()
            if k not in {"version_id", "group_id", "request_key", "decision"}
        },
    )
    if "group_id" in data:
        args["group_id"] = data["group_id"]
    count = 0
    for version in _selection(session, data, decision):
        if decision == "unlink":
            session.check(version)
        else:
            _live(
                session,
                version,
                acquiring=decision
                in {"use", "depend", "accept", "transfer", "successor", "keep", "dispute"},
            )
        _change(session, version, decision, args)
        detail = {"recipient": args["project"]} if decision == "transfer" else args
        session.record(version, {"source": "decision", "kind": decision, **detail})
        count += 1
    return {"request_key": data["request_key"], "count": count}


def _annotation(data: Object) -> Object:
    fields(data, "purpose", "tags")
    require(condition=bool(data))
    result: Object = {}
    if "purpose" in data:
        result["purpose"] = text(data["purpose"])
    if "tags" in data:
        result["tags"] = tags(data["tags"])
    return result


def _scalar(decision: str, data: Object) -> Object:
    if decision == "review":
        fields(data, "review_at")
        return {"review_at": instant(data.get("review_at"))}
    key = "project" if decision == "transfer" else "task"
    fields(data, key)
    return {key: text(data.get(key))}

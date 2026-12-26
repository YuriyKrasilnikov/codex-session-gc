# Copyright (c) 2026
"""Exact lookups, bounded relationship summaries and revocable keyset cursors."""

from __future__ import annotations

import json
from itertools import islice
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right

from ._access import accessible, allowed, authorize, group_access, scope
from ._model import Session
from ._validation import digest, fields, instant, number, require, text, uid

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.sqlite_engine import Connection

    from ._validation import Object

PAGE_LIMIT = 100
SUMMARY_LIMIT = 16
COLUMNS = (
    "version_id",
    "resource_id",
    "group_id",
    "path",
    "task",
    "producer",
    "purpose",
    "review_at",
    "session",
    "participant",
    "call",
    "group",
)
SELECTORS = ("version_id", "group_id", "resource_id")


_SELECTIONS = {
    "version_id": """SELECT seq,version_id FROM claims WHERE project=?1 AND version_id=?2
                     AND seq>?3 ORDER BY seq""",
    "group_id": """SELECT seq,version_id FROM claims WHERE group_id=?2 AND project=?1
                   AND seq>?3 ORDER BY seq""",
    "resource_id": """SELECT seq,version_id FROM versions JOIN claims USING(version_id)
                      WHERE project=?1 AND resource_id=?2 AND seq>?3 ORDER BY seq""",
    "before": """SELECT seq,version_id FROM claims WHERE project=?1 AND review_at<=?2
                 AND seq>?3 ORDER BY seq""",
}


def _rows(session: Session, selector: str, value: str, after: int) -> Iterator[tuple[int, Object]]:
    # Group access is already checked for the entire selection before streaming.
    if selector == "version_id":
        session.check(value)
    rows = session.db.execute(_SELECTIONS[selector], (session.project, value, after))
    for seq, version in rows:
        if selector in {"resource_id", "before"} and not accessible(
            session.db, session.grant, version
        ):
            continue
        row = session.db.execute(
            """SELECT c.seq,c.version_id,v.resource_id,c.group_id,c.path,c.task,c.producer,
            c.purpose,c.review_at,c.session,c.participant,c.call,b.label,c.tags,d.keep,d.candidate
            FROM claims AS c JOIN versions AS v USING(version_id)
            JOIN batches AS b USING(group_id)
            JOIN decisions AS d ON d.version_id=c.version_id AND d.project=c.project
            WHERE c.seq=? AND c.project=?""",
            (seq, session.project),
        ).fetchone()
        if row is None:
            raise AccessDeniedError
        item: Object = dict(zip(COLUMNS, row[1:-3], strict=True))
        state = session.inspect(row[1])
        item.update(
            tags=json.loads(row[-3]),
            keep=bool(row[-2]),
            candidate=bool(row[-1]),
            revision=state.revision,
            blocked=state.blocked,
            reasons=list(state.reasons),
        )
        yield row[0], item


def group_items(db: Connection, context: AccessContext, group_id: str) -> Iterator[Object]:
    """Stream one completed manifest under caller-owned snapshot and access checks."""
    session = Session(db, authorize(db, context, Right.OBSERVE))
    allowed(condition=group_access(db, session.grant, group_id))
    for _, item in _rows(session, "group_id", group_id, 0):
        yield item


def _events(session: Session, version: str, after: int) -> Iterator[tuple[int, Object]]:
    session.check(version)
    rows = session.db.execute(
        """SELECT seq,event_key,actor,observed_at,detail FROM facts
           WHERE project=? AND version_id=? AND seq>? ORDER BY seq""",
        (session.project, version, after),
    )
    for seq, key, actor, observed, detail in rows:
        event = json.loads(detail)
        if "session" in event and event["session"] not in session.grant.sessions:
            continue
        if "target" in event and not accessible(session.db, session.grant, event["target"]):
            continue
        yield (
            seq,
            {
                "event_key": key,
                "actor": actor,
                "observed_at": observed,
                "project": session.project,
                "version_id": version,
                **event,
            },
        )


def _related(session: Session, version: str) -> Iterator[Object]:
    for (task,) in session.db.execute(
        "SELECT task FROM uses WHERE project=? AND version_id=? ORDER BY task",
        (session.project, version),
    ):
        yield {"kind": "use", "task": task}
    for source, target, kind, reference in session.db.execute(
        """SELECT version_id,target,kind,reproduction FROM links WHERE project=?1
           AND (version_id=?2 OR target=?2) ORDER BY version_id,target,kind""",
        (session.project, version),
    ):
        other = target if source == version else source
        if accessible(session.db, session.grant, other):
            yield {"kind": kind, "version_id": source, "target": target, "reproduction": reference}


def _graph(session: Session, roots: list[str]) -> dict[str, list[str]]:
    # Share one page of edge evidence across all roots. Omitted adjacency
    # lists remain unknown, including any list that would be cut in half.
    graph: dict[str, list[str]] = {}
    pending = dict.fromkeys(roots)
    remaining = PAGE_LIMIT
    while pending and remaining:
        node, _ = pending.popitem()
        targets = [
            row[0]
            for row in session.db.execute(
                """SELECT target FROM links AS l
            WHERE l.project=?1 AND l.version_id=?4 AND kind='depend'
            AND NOT EXISTS(SELECT 1 FROM claims AS x
              WHERE x.version_id=l.target AND x.project=?1 AND (
                NOT EXISTS(SELECT 1 FROM json_each(?2) AS root
                    WHERE instr(x.path,rtrim(root.value,'/') || '/')=1)
                OR (x.session IS NOT NULL AND x.session NOT IN (SELECT value FROM json_each(?3)))
              ))
            ORDER BY target LIMIT ?5""",
                (*scope(session.grant), node, remaining + 1),
            )
        ]
        if len(targets) > remaining:
            break
        graph[node] = targets
        remaining -= len(targets)
        pending.update(dict.fromkeys(t for t in targets if t not in graph))
    return graph


def _cycle(graph: dict[str, list[str]], version: str) -> bool | None:
    seen = set()
    pending = [version]
    incomplete = False
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if node not in graph:
            incomplete = True
            continue
        if version in graph[node]:
            return True
        pending.extend(graph[node])
    return None if incomplete else False


def _summaries(session: Session, items: list[Object]) -> Iterator[Object]:
    graph = _graph(session, [text(item["version_id"]) for item in items])
    for item in items:
        version = text(item["version_id"])
        related = list(islice(_related(session, version), SUMMARY_LIMIT + 1))
        yield {
            **item,
            "relationships": related[:SUMMARY_LIMIT],
            "more": len(related) > SUMMARY_LIMIT,
            "cycle": _cycle(graph, version),
        }


def _position(session: Session, query: str, data: Object) -> int:
    if "cursor" not in data:
        return 0
    row = session.db.execute(
        """SELECT position FROM registry_pages
        WHERE token=? AND project=? AND actor=? AND revision=? AND query=?""",
        (text(data["cursor"]), session.project, session.grant.actor, session.grant.revision, query),
    ).fetchone()
    if row is None:
        raise AccessDeniedError
    return int(row[0])


def _selector(action: str, data: Object) -> tuple[str, str]:
    if action == "due":
        fields(data, "before", "limit", "cursor")
        return "before", instant(data.get("before"))
    if action == "events":
        fields(data, "version_id", "limit", "cursor")
        return "version_id", text(data.get("version_id"))
    if "relationships" in data:
        fields(data, "version_id", "relationships", "limit", "cursor")
        require(condition=data["relationships"] is True)
        return "relationships", text(data.get("version_id"))
    fields(data, *SELECTORS, "limit", "cursor")
    names = [key for key in SELECTORS if key in data]
    require(condition=len(names) == 1)
    return names[0], text(data[names[0]])


def _records(
    session: Session, action: str, selector: str, value: str, after: int
) -> Iterator[tuple[int, Object]]:
    if selector == "relationships":
        session.check(value)
        return enumerate(islice(_related(session, value), after, None), start=after + 1)
    if action == "events":
        return _events(session, value, after)
    return _rows(session, selector, value, after)


def page(session: Session, action: str, data: Object) -> Object:
    selector, value = _selector(action, data)
    limit = number(data.get("limit", 25), PAGE_LIMIT)
    require(condition=limit > 0)
    query = digest([action, selector, value, limit])
    after = _position(session, query, data)
    result: Object = {"cursor": None}
    if selector == "group_id":
        result["complete"] = group_access(session.db, session.grant, value)
    rows = _records(session, action, selector, value, after)
    batch = list(islice(rows, limit + 1))
    if not batch and selector in {"version_id", "resource_id"} and action != "events":
        raise AccessDeniedError
    if len(batch) > limit:
        saved = session.db.execute(
            """INSERT INTO registry_pages VALUES(?,?,?,?,?,?)
            ON CONFLICT(project,actor,revision,query,position) DO UPDATE SET token=token
            RETURNING token""",
            (
                uid(),
                session.project,
                session.grant.actor,
                session.grant.revision,
                query,
                batch[limit - 1][0],
            ),
        ).fetchone()
        if saved is None:
            raise AccessDeniedError
        result["cursor"] = saved[0]
    items = [item for _, item in batch[:limit]]
    result["items"] = (
        items
        if action == "events" or selector == "relationships"
        else list(_summaries(session, items))
    )
    return result

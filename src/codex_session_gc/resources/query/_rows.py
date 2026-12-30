# Copyright (c) 2026
"""Project the authorized claims, facts and active consumers onto unique versions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from codex_session_gc.resources.registry._access import scope
from codex_session_gc.resources.registry._model import GUARD_COLUMNS, GUARD_LABELS, guard_from_flags
from codex_session_gc.resources.registry._query import COLUMNS

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.resources.registry._model import Session
    from codex_session_gc.resources.registry._validation import Object
    from codex_session_gc.sqlite_engine import Row


# A version's labels and reasons require every local claim to be in scope.
_VISIBLE = """
WITH visible AS MATERIALIZED (
 SELECT d.version_id, d.keep, d.candidate, v.removed, v.reserved, v.resource_id, v.revision,
        min(x.path)<>max(x.path) OR min(x.task)<>max(x.task) AS multiple
 FROM decisions d JOIN versions v USING(version_id)
 JOIN claims x ON x.version_id=d.version_id AND x.project=d.project
 WHERE d.project=:project
 GROUP BY d.version_id
 HAVING min(EXISTS(SELECT 1 FROM json_each(:roots) root
                   WHERE instr(x.path,rtrim(root.value,'/') || '/')=1)
            AND (x.session IS NULL OR x.session IN (SELECT value FROM json_each(:sessions))))
)
"""

# rtrim with all non-separator characters removes precisely the final component.
# Extract the extension from that component alone, preserving leading-dot names.
_ROWS = """
, events AS NOT MATERIALIZED (
 SELECT f.seq,f.version_id,f.observed_at, f.detail->>'kind' AS kind,
        f.detail->>'source' AS source, f.detail->>'participant' AS participant,
        f.detail->>'session' AS session, f.detail->>'occurred_at' AS occurred,
        f.detail->>'logical_bytes' AS logical, f.detail->>'allocated_bytes' AS allocated
 FROM {events_from}
 WHERE f.project=:project
 AND (f.detail->>'session' IS NULL OR
      f.detail->>'session' IN (SELECT value FROM json_each(:sessions)))
 AND (f.detail->>'target' IS NULL OR f.detail->>'target' IN (SELECT version_id FROM visible))
), scoped AS (
 SELECT *,
        (:operation IS NULL OR kind=:operation)
            AND (:confidence IS NULL OR source=:confidence)
            AND (:participant IS NULL OR participant=:participant)
            AND (:session IS NULL OR session=:session)
            AND (:after IS NULL OR observed_at>=:after)
            AND (:before IS NULL OR observed_at<=:before) AS matched
 FROM events
), evidence AS (
 SELECT version_id, min(observed_at) AS observed_from, max(observed_at) AS observed_at,
        json_group_array(DISTINCT source ORDER BY source) AS sources,
        max(logical) AS logical_bytes, max(allocated) AS allocated_bytes,
        max(occurred) FILTER (WHERE kind IN ('read','use','execution')
                              AND source IN ('observation','tool_result')) AS last_use,
        max(kind='creation' AND participant=:creator AND source<>'intent') AS created,
        min(seq) FILTER (WHERE matched) AS first_event
 FROM scoped GROUP BY version_id
), names AS (
 SELECT c.*, rtrim(path,replace(path,'/','')) AS prefix
 FROM {names_from} WHERE c.project=:project
), parts AS (
 SELECT *, substr(path,length(prefix)+1) AS filename,
        coalesce(nullif(rtrim(prefix,'/'),''),'/') AS directory FROM names
), suffixes AS (
 SELECT *, rtrim(filename,replace(filename,'.','')) AS stem FROM parts
), classified AS (
 SELECT *, CASE WHEN length(stem)>1 THEN substr(filename,length(stem)) ELSE '' END AS type
 FROM suffixes
), consumers AS (
 SELECT u.version_id,u.task FROM {consumers_from} WHERE u.project=:project
), selected AS (
 SELECT c.seq,c.project,c.version_id,c.path,c.task,c.group_id,c.purpose,c.directory,c.type,
        c.review_at,
        CASE WHEN v.removed THEN 'removed' WHEN v.keep THEN 'kept'
             WHEN v.candidate THEN 'candidate' ELSE 'registered' END AS state,
        v.multiple OR EXISTS(SELECT 1 FROM consumers u
                                  WHERE u.version_id=c.version_id) AS shared,
        e.observed_from,e.observed_at,e.sources,e.logical_bytes,e.allocated_bytes,e.last_use,
        e.first_event
 FROM classified c JOIN visible v USING(version_id) JOIN batches b USING(group_id)
 JOIN evidence e USING(version_id)
 WHERE (:group_id IS NULL OR c.group_id=:group_id) AND (:group IS NULL OR b.label=:group)
 AND (:version_id IS NULL OR c.version_id=:version_id)
 AND (:resource_id IS NULL OR v.resource_id=:resource_id)
 AND (:producer IS NULL OR c.producer=:producer)
 AND (:task IS NULL OR c.task=:task OR EXISTS(
     SELECT 1 FROM consumers u WHERE u.version_id=c.version_id AND u.task=:task))
 AND (:tag IS NULL OR :tag IN (SELECT value FROM json_each(c.tags)))
 AND (:purpose IS NULL OR c.purpose=:purpose)
 AND (:type IS NULL OR c.type=:type) AND (:path IS NULL OR c.path=:path)
 AND (:directory IS NULL OR c.directory=:directory)
 AND (:creator IS NULL OR e.created) AND e.first_event IS NOT NULL
 AND (:min_size IS NULL OR e.logical_bytes>=:min_size)
 AND (:max_size IS NULL OR e.logical_bytes<=:max_size)
 AND (:unknown_last_use IS NULL OR (e.last_use IS NULL)=:unknown_last_use)
 AND (:dependency IS NULL OR (:dependency IN (SELECT version_id FROM visible)
      AND EXISTS(SELECT 1 FROM links l WHERE l.project=:project AND l.kind='depend'
      AND ((l.version_id=c.version_id AND l.target=:dependency)
      OR (l.target=c.version_id AND l.version_id=:dependency)))))
)
"""
# The unrestricted variant keeps the original join order and query shape.
_ROW_SOURCES = {
    False: {
        "events_from": "visible JOIN facts f USING(version_id)",
        "names_from": "claims c",
        "consumers_from": "visible JOIN uses u USING(version_id)",
    },
    True: {
        "events_from": "chosen CROSS JOIN facts f ON f.version_id=chosen.version_id",
        "names_from": "chosen CROSS JOIN claims c ON c.version_id=chosen.version_id",
        "consumers_from": "chosen CROSS JOIN uses u ON u.version_id=chosen.version_id",
    },
}
_CHOSEN = ", chosen AS MATERIALIZED (SELECT * FROM visible WHERE version_id=:version_id)"

_GROUPED = """
, representatives AS (
 SELECT version_id,min(seq) AS first_claim FROM selected GROUP BY version_id
), keys AS (
 SELECT version_id,
 CASE :group_by WHEN 'project' THEN project WHEN 'group_id' THEN group_id
 WHEN 'task' THEN task WHEN 'directory' THEN directory
 WHEN 'type' THEN type WHEN 'purpose' THEN purpose END AS bucket FROM selected
 WHERE :group_by IS NOT NULL AND :group_by<>'participant'
 UNION SELECT version_id,task FROM consumers WHERE :group_by='task'
 UNION SELECT version_id,participant FROM scoped
 WHERE :group_by='participant' AND matched AND participant IS NOT NULL
 UNION SELECT version_id,NULL FROM scoped WHERE :group_by='participant' AND matched
 GROUP BY version_id HAVING count(participant)=0
), pairs AS (
 SELECT 0 AS grouped,NULL AS bucket,version_id,first_claim FROM representatives
 UNION ALL
 SELECT 1,bucket,k.version_id,first_claim FROM keys k JOIN representatives USING(version_id)
 WHERE (:task IS NULL OR :group_by<>'task' OR bucket=:task)
)
SELECT p.grouped,p.bucket,g.label,c.seq,
"""
# SQLite takes bare columns from the unique row with minimum claim sequence.
# Ungrouped requests can skip building all bucket pairs and joining them back.
_VERSIONS = """
SELECT 0 AS grouped,NULL AS bucket,NULL AS label,min(c.seq) AS seq,
"""
_COLUMNS = """
 c.version_id,c.first_event,c.path,c.review_at,
 c.shared,c.state,c.type,c.observed_from,c.observed_at,c.sources,c.logical_bytes,
 c.allocated_bytes,c.last_use,
"""
_END = """
FROM pairs p JOIN selected c ON c.seq=p.first_claim JOIN versions v ON v.version_id=p.version_id
LEFT JOIN batches g ON :group_by='group_id' AND g.project=:project AND p.bucket=g.group_id
ORDER BY p.grouped,p.bucket,p.version_id
"""
_BY_VERSION = """
FROM selected c JOIN versions v USING(version_id)
GROUP BY c.version_id ORDER BY c.version_id
"""
_DETAILS = """
SELECT c.seq,v.resource_id,c.group_id,c.task,c.producer,c.purpose,c.session,c.participant,
 c.call,b.label AS "group",c.project,c.tags,d.keep,d.candidate,
 json_object('event_key',f.event_key,'kind',f.detail->>'kind','source',f.detail->>'source',
             'observed_at',f.observed_at,'occurred_at',f.detail->>'occurred_at',
             'session',f.detail->>'session','participant',f.detail->>'participant') AS evidence
FROM json_each(:page) entry CROSS JOIN claims c ON c.seq=entry.value->>0
CROSS JOIN facts f ON f.seq=entry.value->>1 AND f.version_id=c.version_id AND f.project=c.project
CROSS JOIN versions v ON v.version_id=c.version_id CROSS JOIN batches b USING(group_id)
CROSS JOIN decisions d ON d.version_id=c.version_id AND d.project=c.project
WHERE c.project=:project
"""

EXTRA = (
    "project",
    "type",
    "state",
    "observed_from",
    "observed_at",
    "logical_bytes",
    "allocated_bytes",
    "last_use",
)
FIELDS = (
    *COLUMNS,
    *EXTRA,
    "tags",
    "keep",
    "candidate",
    "shared",
    "sources",
    "evidence",
    "revision",
    "blocked",
    "reasons",
)


def parameters(session: Session) -> Object:
    return dict(zip(("project", "roots", "sessions"), scope(session.grant), strict=True))


_REVISIONS = "SELECT version_id,revision,reserved FROM visible ORDER BY version_id"


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Authorized revision digest and optional exact-version visibility."""

    digest: str
    exact_visible: bool | None


def snapshot(session: Session, version_id: str | None) -> Snapshot:
    state = hashlib.sha256()
    exact_visible = None if version_id is None else False
    for version, revision, reserved in session.db.execute(
        _VISIBLE + _REVISIONS,
        parameters(session),
    ):
        state.update(version.encode("ascii"))
        state.update(revision.encode("ascii"))
        state.update(bytes([reserved]))
        if version_id is not None and version == version_id:
            exact_visible = True
    return Snapshot(state.hexdigest(), exact_visible)


def _item(row: Row, filters: Object) -> Object | None:
    guard = guard_from_flags(row["version_id"], row["revision"], tuple(row)[-len(GUARD_LABELS) :])
    if filters["reason"] is not None and filters["reason"] not in guard.reasons:
        return None
    if filters["protected"] is not None and filters["protected"] != guard.blocked:
        return None
    if filters["state"] is not None and filters["state"] != row["state"]:
        return None
    return {
        "version_id": guard.version_id,
        "seq": row["seq"],
        "first_event": row["first_event"],
        "bucket_label": row["label"],
        "sources": row["sources"],
        "shared": bool(row["shared"]),
        "revision": guard.revision,
        "blocked": guard.blocked,
        "reasons": list(guard.reasons),
        **{key: row[key] for key in ("path", "review_at", *EXTRA[1:])},
    }


def project(session: Session, items: list[Object], projection: tuple[str, ...]) -> list[Object]:
    """Fetch only the winning claims and events in the same authorized read."""
    if not items:
        return []
    # Numeric rankings and version-only overlap checks need no detail fetch.
    if "sources" not in projection and all(key in items[0] for key in projection):
        return [{key: item[key] for key in projection} for item in items]
    page = json.dumps([(item["seq"], item["first_event"]) for item in items])
    details = {
        r["seq"]: r
        for r in session.db.execute(_DETAILS, {"page": page, "project": session.project})
    }
    result = []
    for item in items:
        detail = details[item["seq"]]
        record: Object = {}
        for key in projection:
            value = item[key] if key in item else detail[key]
            if key in ("sources", "tags", "evidence"):
                value = json.loads(str(value))
            elif key in ("keep", "candidate"):
                value = bool(value)
            record[key] = value
        result.append(record)
    return result


def rows(
    session: Session, filters: Object, grouping: str | None
) -> Iterator[tuple[bool, str | None, Object]]:
    if filters["project"] not in (None, session.project):
        return
    params = {**filters, **parameters(session), "group_by": grouping, "dispatching": False}
    start, end = (_VERSIONS, _BY_VERSION) if grouping is None else (_GROUPED, _END)
    exact = filters["version_id"] is not None
    chosen = _CHOSEN if exact else ""
    sql = (
        _VISIBLE
        + chosen
        + _ROWS.format(**_ROW_SOURCES[exact])
        + start
        + _COLUMNS
        + GUARD_COLUMNS
        + end
    )
    for row in session.db.execute(sql, params):
        item = _item(row, filters)
        if item is not None:
            yield bool(row["grouped"]), row["bucket"], item

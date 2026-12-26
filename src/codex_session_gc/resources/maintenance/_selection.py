# Copyright (c) 2026
"""Select a single project version without copying hidden facts or opening a file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from codex_session_gc.resources.registry import MAX_REQUEST
from codex_session_gc.resources.registry._validation import digest, encode, require

if TYPE_CHECKING:
    from codex_session_gc.resources.registry._model import Session
    from codex_session_gc.resources.registry._validation import Object

_LIMIT = 256

# Logical text payloads and indexed text keys for schema 1. Exclude SQLite
# headers, integer row identifiers, padding, tree structure and free space.
_CLAIMS = """
SELECT seq,group_id,purpose,
 octet_length(project)+octet_length(version_id)+octet_length(path)+octet_length(group_id)
 +octet_length(task)+octet_length(producer)+octet_length(purpose)+octet_length(tags)
 +octet_length(ifnull(review_at,''))+octet_length(ifnull(session,''))
 +octet_length(ifnull(participant,''))+octet_length(ifnull(call,'')),
 octet_length(version_id)+3*octet_length(project)+octet_length(group_id)
 +octet_length(path)+octet_length(ifnull(review_at,''))
FROM claims WHERE project=? AND version_id=? ORDER BY seq LIMIT ?
"""

_FACTS = """
SELECT seq,event_key,detail,
 octet_length(event_key)+octet_length(project)+octet_length(actor)+octet_length(version_id)
 +octet_length(observed_at)+octet_length(detail),
 octet_length(event_key)+octet_length(project)+octet_length(version_id)
FROM facts WHERE project=? AND version_id=?
 AND json_extract(detail,'$.target') IS NULL
 AND (json_extract(detail,'$.session') IS NULL OR
      json_extract(detail,'$.session') IN (SELECT value FROM json_each(?)))
ORDER BY seq LIMIT ?
"""


@dataclass(slots=True)
class Selection:
    session: Session
    version: str
    claims: list[int] = field(default_factory=list)
    facts: list[tuple[str, int]] = field(default_factory=list)
    changes: list[Object] = field(default_factory=list)
    bindings: list[str] = field(default_factory=list)
    primary: int = 0
    indexes: int = 0
    disposable: int = 0
    records: int = 0
    stopped: str | None = None

    def scan(self) -> None:
        self.session.check(self.version)
        db = self.session.db
        key = self.session.project, self.version
        for seq, group, purpose, size, indexes in db.execute(_CLAIMS, (*key, _LIMIT + 1)):
            if not self._account(size, indexes):
                return
            if purpose:
                self.claims.append(seq)
                self.disposable += len(purpose.encode())
                self.bindings.append(digest(["claim", seq, purpose]))
                self.changes.append({"claim": self.records, "group_id": group})
        sessions = encode(sorted(self.session.grant.sessions))
        for seq, event, detail, size, indexes in db.execute(_FACTS, (*key, sessions, _LIMIT + 1)):
            if not self._account(size, indexes):
                return
            self._fact(seq, event, detail)

    def _account(self, size: int, indexes: int) -> bool:
        if self.records >= _LIMIT or self.primary + size > MAX_REQUEST:
            self.stopped = "selection_limit"
            return False
        self.records += 1
        self.primary += size
        self.indexes += indexes
        return True

    def _fact(self, seq: int, event: str, detail: str) -> None:
        data: Object = json.loads(detail)
        if "purpose" not in data:
            return
        require(
            condition=(data.get("source"), data.get("kind"))
            in (("manifest", "registration"), ("decision", "annotate"))
            and isinstance(data["purpose"], str)
        )
        del data["purpose"]
        replacement = encode(data)
        self.disposable += len(detail.encode()) - len(replacement)
        self.bindings.append(digest(["fact", event, detail]))
        self.facts.append((replacement, seq))
        self.changes.append({"event_key": event})

    def describe(self) -> Object:
        return {
            "version_id": self.version,
            "field": "purpose",
            "eligible": self.changes if not self.stopped else [],
            "primary_text_bytes": self.primary,
            "index_text_bytes": self.indexes,
            "disposable_text_bytes": self.disposable,
            "retained_text_bytes": self.primary - self.disposable,
            "retained": self.records,
            "retention_reasons": ["claim_identity", "provenance", "decisions", "replay"],
            "removed": 0,
            "anonymized": 0,
            "unknown": int(bool(self.stopped)),
            "complete": self.stopped is None,
        }

    def confirmation(self, budget: int) -> str:
        grant = self.session.grant
        state = self.session.db.execute(
            "SELECT revision,reserved,removed FROM versions WHERE version_id=?", (self.version,)
        ).fetchone()
        require(condition=state is not None)
        return digest(
            [
                "erase_purpose",
                grant.project,
                grant.actor,
                grant.revision,
                self.version,
                state,
                budget,
                self.bindings,
            ]
        )

    def erase(self, confirmation: str) -> None:
        db = self.session.db
        key = self.session.project, self.version
        db.executemany(
            "UPDATE claims SET purpose='' WHERE seq=? AND project=? AND version_id=?",
            ((seq, *key) for seq in self.claims),
        )
        db.executemany(
            "UPDATE facts SET detail=? WHERE seq=? AND project=? AND version_id=?",
            ((detail, seq, *key) for detail, seq in self.facts),
        )
        self.session.record(
            self.version,
            {
                "kind": "erase_purpose",
                "source": "decision",
                "confirmation": confirmation,
                "removed": len(self.changes),
            },
        )

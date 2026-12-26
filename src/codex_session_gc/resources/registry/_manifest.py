# Copyright (c) 2026
"""Bounded manifest registration from freshly observed local files."""

from __future__ import annotations

import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.version import version_id

from ._access import allowed, group_access
from ._validation import RegistryError, encode, fields, instant, number, require, tags, text, uid

if TYPE_CHECKING:
    import os

    from ._model import Session
    from ._validation import Object

MAX_ITEMS = 256
MAX_PATH = 4096
MAX_UNCHECKED = 2**31 - 1


def links(session: Session, item: Object) -> Object:
    result: dict[str, str] = {
        k: text(item[k]) for k in ("session", "participant", "call") if k in item
    }
    if "session" in result:
        allowed(condition=result["session"] in session.grant.sessions)
    return dict(result)


@dataclass(frozen=True, slots=True)
class Manifest:
    session: Session
    group: str
    metadata: Object
    exclusions: tuple[Path, ...]

    def observe(self, value: object) -> Object:
        item = fields(value, "path", "session", "participant", "call")
        path = Path(text(item.get("path"), MAX_PATH))
        require(condition=path.is_absolute() and ".." not in path.parts)
        require(condition=any(path.is_relative_to(root) for root in self.session.grant.roots))
        require(condition=not any(path.is_relative_to(root) for root in self.exclusions))
        require(condition=path.resolve(strict=True) == path)
        info = path.lstat()
        require(condition=stat.S_ISREG(info.st_mode))
        associations = links(self.session, item)
        version = version_id(info)
        resource = self._bind(info, version, str(path))
        self._claim(str(path), version, associations, info)
        self.session.check(version)
        return {"version_id": version, "resource_id": resource, "path": str(path)}

    def _bind(self, info: os.stat_result, version: str, path: str) -> str:
        db = self.session.db
        device, inode = str(info.st_dev), str(info.st_ino)
        # Reuse the project address lineage, or a known physical lineage for aliases.
        known = db.execute(
            """SELECT resource_id FROM versions WHERE version_id=?1
            UNION ALL SELECT resource_id FROM versions WHERE device=?2 AND inode=?3 AND NOT removed
            UNION ALL SELECT resource_id FROM versions WHERE version_id=(
                SELECT version_id FROM claims WHERE path=?4 AND project=?5 ORDER BY seq DESC LIMIT 1
            ) LIMIT 1""",
            (version, device, inode, path, self.session.project),
        ).fetchone()
        resource = str(known[0]) if known else uid()
        db.execute(
            """INSERT OR IGNORE INTO versions
            (version_id,resource_id,device,inode,owner,revision,ambiguous)
            VALUES(?,?,?,?,?,?,?)""",
            (version, resource, device, inode, self.session.project, uid(), info.st_nlink != 1),
        )
        # A metadata change can hide a surviving alias or an in-place edit. Never
        # infer that outstanding obligations have moved to a disposable generation.
        db.execute(
            """UPDATE versions SET ambiguous=1,revision=?
               WHERE device=? AND inode=? AND NOT removed AND NOT ambiguous
               AND EXISTS(SELECT 1 FROM versions AS v WHERE v.device=? AND v.inode=?
                          AND v.version_id<>? AND NOT removed)""",
            (uid(), device, inode, device, inode, version),
        )
        allowed(
            condition=db.execute(
                "SELECT 1 FROM versions WHERE version_id=? AND NOT removed AND NOT reserved",
                (version,),
            ).fetchone()
            is not None
        )
        return resource

    def _claim(self, path: str, version: str, associations: Object, info: os.stat_result) -> None:
        data = self.metadata
        self.session.db.execute(
            """INSERT INTO claims(project,version_id,path,group_id,task,producer,purpose,
            tags,review_at,session,participant,call) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                self.session.project,
                version,
                path,
                self.group,
                data["task"],
                data["producer"],
                data["purpose"],
                encode(data["tags"]),
                data.get("review_at"),
                associations.get("session"),
                associations.get("participant"),
                associations.get("call"),
            ),
        )
        self.session.db.execute(
            "INSERT OR IGNORE INTO decisions(project,version_id) VALUES(?,?)",
            (self.session.project, version),
        )
        self.session.record(
            version,
            {
                "kind": "registration",
                "source": "manifest",
                "path": path,
                "group_id": self.group,
                **data,
                **associations,
            },
        )
        blocks = getattr(info, "st_blocks", None)
        self.session.record(
            version,
            {
                "kind": "present",
                "source": "observation",
                "path": path,
                "logical_bytes": info.st_size,
                "allocated_bytes": blocks * 512 if blocks is not None else None,
            },
        )


def _batch(session: Session, data: Object, count: int, unchecked: int) -> tuple[str, bool]:
    chunked = data.get("chunked", False)
    require(condition=isinstance(chunked, bool))
    label = text(data.get("group"))
    done = not chunked and not unchecked
    if "group_id" in data:
        group = text(data["group_id"])
        require(condition=not group_access(session.db, session.grant, group))
        row = session.db.execute(
            "SELECT label,remaining FROM batches WHERE group_id=?", (group,)
        ).fetchone()
        require(
            condition=row is not None
            and row[0] == label
            and (not row[1] or row[1] == count + unchecked)
        )
        session.db.execute("UPDATE batches SET remaining=? WHERE group_id=?", (unchecked, group))
        return group, False
    group = uid()
    session.db.execute(
        "INSERT INTO batches VALUES(?,?,?,?,?)", (group, session.project, label, done, unchecked)
    )
    return group, done


def register(session: Session, data: Object, exclusions: tuple[Path, ...]) -> Object:
    fields(
        data,
        "request_key",
        "group",
        "task",
        "producer",
        "purpose",
        "tags",
        "review_at",
        "chunked",
        "unchecked",
        "group_id",
        "items",
    )
    items = data.get("items")
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        message = "Invalid manifest size"
        raise RegistryError(message)
    metadata: Object = {key: text(data.get(key)) for key in ("task", "producer", "purpose")}
    metadata["tags"] = tags(data.get("tags", []))
    if "review_at" in data:
        metadata["review_at"] = instant(data["review_at"])
    unchecked = number(data.get("unchecked", 0), MAX_UNCHECKED)
    group, done = _batch(session, data, len(items), unchecked)
    manifest = Manifest(session, group, metadata, exclusions)
    accepted = []
    rejected = []
    for index, item in enumerate(items):
        try:
            accepted.append({"index": index, **manifest.observe(item)})
        except OSError, RuntimeError, RegistryError:
            rejected.append({"index": index, "reason": "invalid_or_unavailable"})
    return {
        "request_key": data["request_key"],
        "group_id": group,
        "complete": done,
        "accepted": accepted,
        "rejected": rejected,
        "unchecked": unchecked,
    }


def complete(session: Session, data: Object) -> Object:
    fields(data, "group_id", "request_key")
    group = text(data.get("group_id"))
    require(condition=not group_access(session.db, session.grant, group))
    require(
        condition=session.db.execute(
            "SELECT 1 FROM batches WHERE group_id=? AND remaining=0", (group,)
        ).fetchone()
        is not None
    )
    session.db.execute("UPDATE batches SET done=1 WHERE group_id=?", (group,))
    session.db.execute(
        """UPDATE versions SET revision=? WHERE version_id IN
        (SELECT version_id FROM claims WHERE group_id=?)""",
        (uid(), group),
    )
    return {**data, "complete": True}

# Copyright (c) 2026
"""Durable checkpoints and immutable event coordinates in the project registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.registry import authorize
from codex_session_gc.resources.registry._validation import digest

if TYPE_CHECKING:
    from codex_session_gc.resources.access import AccessContext, Grant
    from codex_session_gc.sqlite_engine import Connection

DECODER = 1

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS history_verification(
    scope TEXT PRIMARY KEY,path TEXT,generation TEXT,target TEXT,decoder INTEGER,
    position INTEGER,boundary INTEGER,prefix TEXT)""",
    """CREATE TABLE IF NOT EXISTS history_sources(
 scope TEXT PRIMARY KEY,project TEXT,session TEXT,path TEXT,generation TEXT,
 decoder INTEGER,boundary INTEGER,position INTEGER,prefix TEXT,coverage TEXT,
 ticket TEXT,gaps INTEGER,revision INTEGER)""",
    """CREATE TABLE IF NOT EXISTS history_events(
 seq INTEGER,scope TEXT,event_id TEXT,path TEXT,renamed_to TEXT,
 operation TEXT,outcome TEXT,actor TEXT,turn TEXT,item TEXT,ordinal INTEGER,
 recorded_thread TEXT,basis TEXT,boundary INTEGER,ambiguous INTEGER,revision INTEGER,
 UNIQUE(scope,event_id))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS history_page ON history_events(scope,seq)""",
    """CREATE TABLE IF NOT EXISTS history_ranges(
 scope TEXT,revision INTEGER,path TEXT,generation TEXT,decoder INTEGER,
 boundary INTEGER,position INTEGER,prefix TEXT,coverage TEXT,gaps INTEGER,
 PRIMARY KEY(scope,revision))""",
    """CREATE INDEX IF NOT EXISTS history_gaps ON history_ranges(scope,revision)
    WHERE gaps>0 OR coverage IN ('changed','truncated','malformed','unavailable','unsupported')""",
)


@dataclass(frozen=True, slots=True)
class Checkpoint:
    path: str = ""
    generation: str = ""
    decoder: int = DECODER
    boundary: int = 0
    position: int = 0
    prefix: str = ""
    coverage: str = "unread"
    ticket: str = ""
    gaps: int = 0
    revision: int = 0


@dataclass(frozen=True, slots=True)
class Scope:
    context: AccessContext
    session: str
    roots: tuple[str, ...]
    excluded: tuple[Path, ...]

    def visible(self, name: str | None) -> bool:
        if name is None:
            return True
        path = Path(name)
        if ".." in path.parts:
            return False
        if not path.is_absolute():
            return True
        if not any(path.is_relative_to(root) for root in self.roots) or any(
            path.is_relative_to(root) for root in self.excluded
        ):
            return False
        return self._canonical(path)

    @staticmethod
    def _canonical(path: Path) -> bool:
        try:
            if path.resolve(strict=False) != path:
                return False
            return path.lstat().st_nlink == 1
        except FileNotFoundError:
            return True
        except OSError, RuntimeError:
            return False

    def authorize(self, db: Connection, right: Right) -> Grant:
        grant = authorize(db, self.context, Right.READ_HISTORY)
        authorize(db, self.context, right)
        if self.session not in grant.sessions:
            raise AccessDeniedError
        return grant

    @property
    def key(self) -> str:
        return digest([self.context.project, self.session, self.roots])

    def read(self, db: Connection) -> Checkpoint:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='history_sources'").fetchone():
            return Checkpoint()
        row = db.execute(
            """SELECT path,generation,decoder,boundary,position,prefix,coverage,
        ticket,gaps,revision FROM history_sources WHERE scope=?""",
            (self.key,),
        ).fetchone()
        return Checkpoint(*row) if row else Checkpoint()

    def start(self, db: Connection, ticket: str) -> Checkpoint:
        for sql in _SCHEMA:
            db.execute(sql)
        point = self.read(db)
        db.execute(
            """INSERT INTO history_sources VALUES(?,?,?,'','',?,0,0,'','unread',?,0,0)
        ON CONFLICT(scope) DO UPDATE SET ticket=excluded.ticket""",
            (self.key, self.context.project, self.session, DECODER, ticket),
        )
        return point

    def save(self, db: Connection, point: Checkpoint) -> None:
        values = (
            point.path,
            point.generation,
            point.decoder,
            point.boundary,
            point.position,
            point.prefix,
            point.coverage,
        )
        db.execute(
            """UPDATE history_sources SET path=?,generation=?,decoder=?,boundary=?,
        position=?,prefix=?,coverage=?,ticket='',gaps=?,revision=? WHERE scope=?""",
            (*values, point.gaps, point.revision, self.key),
        )
        db.execute(
            "INSERT INTO history_ranges VALUES(?,?,?,?,?,?,?,?,?,?)",
            (self.key, point.revision, *values, point.gaps),
        )

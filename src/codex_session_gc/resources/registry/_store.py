# Copyright (c) 2026
"""Local SQLite transactions for registry clients and participating executors."""

from __future__ import annotations

import json
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Self

from codex_session_gc.resources.access import AccessContext, AccessDeniedError
from codex_session_gc.sqlite_engine import connect

from ._access import Source
from ._schema import SCHEMA, SCHEMA_VERSION
from ._validation import encode, require, text, uid

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

    from codex_session_gc.resources.access import Grant
    from codex_session_gc.sqlite_engine import Connection


def _configuration(db: Connection) -> tuple[Path, ...]:
    row = db.execute(
        "SELECT schema_version,service_roots FROM registry_config WHERE singleton=1"
    ).fetchone()
    if row is None:
        message = "Missing registry configuration"
        raise ValueError(message)
    require(condition=row[0] == SCHEMA_VERSION)
    return tuple(map(Path, json.loads(row[1])))


def _root(path: Path, *, strict: bool) -> str:
    require(condition=path.is_absolute() and ".." not in path.parts)
    resolved = path.resolve(strict=strict)
    require(condition=not strict or resolved.is_dir())
    return str(resolved)


def _identity(path: Path) -> tuple[int, int]:
    require(condition=path.is_absolute() and path.is_file() and path.resolve(strict=True) == path)
    info = path.stat()
    return info.st_dev, info.st_ino


class Store:
    """Maintain only a database location between requests."""

    def __init__(self, path: Path) -> None:
        """Open an existing operator-selected registry without silently creating one."""
        self.path = path
        self._identity = _identity(path)
        with closing(connect(path.as_uri() + "?mode=rw", uri=True)) as db:
            self.service_roots = _configuration(db)
        require(condition=path.parent in self.service_roots and self._identity == _identity(path))

    @classmethod
    def create(cls, path: Path, service_roots: tuple[Path, ...]) -> Self:
        """Initialize a fresh file in a dedicated service directory."""
        require(condition=path.is_absolute() and path.resolve() == path)
        roots = sorted({str(path.parent), *(_root(p, strict=False) for p in service_roots)})
        path.touch(mode=0o600, exist_ok=False)
        with closing(connect(path)) as db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO registry_config VALUES(1,?,?)", (SCHEMA_VERSION, encode(roots)))
            db.commit()
        return cls(path)

    def _begin(self, db: Connection, *, write: bool) -> None:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        require(condition=self._identity == _identity(self.path))
        require(condition=_configuration(db) == self.service_roots)

    @contextmanager
    def _open(self, *, write: bool) -> Iterator[Connection]:
        mode = "rw" if write else "ro"
        with closing(connect(self.path.as_uri() + "?mode=" + mode, uri=True)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            self._begin(db, write=write)
            yield db
            db.commit()

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """Serialize authority, decisions, journal writes and single-file effects."""
        with self._open(write=True) as db:
            yield db

    @contextmanager
    def read(self) -> Iterator[Connection]:
        """Pin an existing snapshot for one read-only request."""
        with self._open(write=False) as db:
            yield db

    @contextmanager
    def read_pair(self) -> Iterator[Iterator[Connection]]:
        """Expose two validated read snapshots on one read-only connection."""
        with self.read() as db:

            def snapshots() -> Generator[Connection]:
                yield db
                db.row_factory = None
                db.commit()
                self._begin(db, write=False)
                yield db

            pair = snapshots()
            try:
                yield pair
            finally:
                pair.close()

    def provision(self, grant: Grant) -> AccessContext:
        """Replace the operator grant and invalidate every prior launch for this actor."""
        revision = uid()
        roots = [_root(p, strict=True) for p in grant.roots]
        require(condition=bool(roots) and grant.current_actor in (None, grant.actor))
        require(condition=grant.current_session is None or grant.current_session in grant.sessions)
        with self.transaction() as db:
            db.execute("DELETE FROM registry_pages WHERE actor=?", (grant.actor,))
            db.execute(
                "INSERT OR REPLACE INTO grants VALUES(?,?,?,?,?,?,?,?)",
                (
                    text(grant.actor),
                    text(grant.project),
                    revision,
                    encode(sorted(grant.rights)),
                    encode(roots),
                    encode(sorted(text(s) for s in grant.sessions)),
                    grant.current_session,
                    grant.current_actor,
                ),
            )
        return AccessContext(grant.actor, grant.project, revision)

    def revoke(self, actor: str) -> None:
        """Revoke an actor and invalidate its existing contexts."""
        with self.transaction() as db:
            db.execute("DELETE FROM registry_pages WHERE actor=?", (actor,))
            db.execute("DELETE FROM grants WHERE actor=?", (actor,))

    def current(self, actor: str) -> Grant | None:
        """Read a fresh grant outside an existing transaction."""
        with self.read() as db:
            return Source(db).current(actor)

    def launch(self, actor: str) -> AccessContext:
        """Bind to an existing grant at trusted process launch."""
        grant = self.current(actor)
        if grant is None:
            raise AccessDeniedError
        return AccessContext.from_grant(grant)

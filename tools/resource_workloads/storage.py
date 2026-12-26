# Copyright (c) 2026

"""Measure logical SQLite and WAL growth across a bounded failure and retry."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def _insert(connection: sqlite3.Connection) -> None:
    with connection:
        connection.execute("INSERT INTO sample VALUES (zeroblob(65536))")


def storage_probe(root: Path) -> dict[str, int]:
    """Constrain one disposable database to its current page count, then resume."""
    with TemporaryDirectory(dir=root) as directory:
        db = Path(directory) / "sample.db"
        wal = db.with_suffix(".db-wal")
        with closing(sqlite3.connect(db)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA wal_autocheckpoint=0")
            connection.execute("CREATE TABLE sample (payload BLOB)")
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            initial = db.stat().st_size
            pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
            connection.execute(f"PRAGMA max_page_count={pages:d}")
            try:
                _insert(connection)
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode != sqlite3.SQLITE_FULL:
                    raise
            else:
                msg = "page ceiling failed to trigger SQLITE_FULL"
                raise RuntimeError(msg)
            rows = int(connection.execute("SELECT count(*) FROM sample").fetchone()[0])
            if rows:
                msg = "partial transaction survived exhaustion"
                raise RuntimeError(msg)
        with closing(sqlite3.connect(db)) as connection:
            connection.execute("PRAGMA wal_autocheckpoint=0")
            _insert(connection)
            journal = wal.stat().st_size
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return {
                "initial_bytes": initial,
                "database_growth_bytes": db.stat().st_size - initial,
                "wal_bytes_before_checkpoint": journal,
                "wal_bytes_after_checkpoint": wal.stat().st_size,
                "rows_after_full": rows,
                "rows_after_resume": int(
                    connection.execute("SELECT count(*) FROM sample").fetchone()[0]
                ),
            }

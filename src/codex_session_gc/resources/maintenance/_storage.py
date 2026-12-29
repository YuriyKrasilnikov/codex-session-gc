# Copyright (c) 2026
"""Report file extents separately from logical payloads and bound the next transaction."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from shutil import disk_usage
from typing import TYPE_CHECKING

from codex_session_gc.resources.registry import RegistryError
from codex_session_gc.resources.registry._validation import digest, require
from codex_session_gc.sqlite_engine import DatabaseError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from codex_session_gc.resources.registry._validation import Object
    from codex_session_gc.sqlite_engine import Connection

MAX_BUDGET = 256 << 20
_MAX_JOURNAL = 64 << 20
_GROWTH = 1 << 20
_HEADER_ALLOWANCE = 128 << 10


@contextmanager
def bounded_work(db: Connection) -> Iterator[None]:
    """Bound hidden-row checks and trigger work as well as returned records."""
    remaining = 2000

    def progress() -> int:
        nonlocal remaining
        remaining -= 1
        return int(remaining <= 0)

    db.set_progress_handler(progress, 1000)
    try:
        yield
    except DatabaseError:
        if remaining > 0:
            raise
        message = "Maintenance SQL work limit reached"
        raise RegistryError(message) from None
    finally:
        db.set_progress_handler(None, 0)


def _size(path: Path, suffix: str) -> int:
    try:
        return path.with_name(path.name + suffix).lstat().st_size
    except FileNotFoundError:
        return 0


def sidecars(path: Path) -> dict[str, int]:
    return {
        "journal_bytes": _size(path, "-journal"),
        "wal_bytes": _size(path, "-wal"),
        "shm_bytes": _size(path, "-shm"),
    }


@dataclass(frozen=True, slots=True)
class Storage:
    mode: str
    pages: int
    page_size: int
    free_pages: int
    dbstat_available: bool | None = None

    @classmethod
    def measure(cls, db: Connection) -> Storage:
        return cls(
            db.execute("PRAGMA journal_mode").fetchall()[0][0],
            db.execute("PRAGMA page_count").fetchall()[0][0],
            db.execute("PRAGMA page_size").fetchall()[0][0],
            db.execute("PRAGMA freelist_count").fetchall()[0][0],
            any(name == "dbstat" for (name,) in db.execute("PRAGMA module_list")),
        )

    @property
    def ceiling(self) -> int:
        return self.pages + _GROWTH // self.page_size

    @property
    def journal_reserve(self) -> int:
        # Disable spill before changes. Allow for every page plus frame headers,
        # sector padding and WAL shared memory, even for a small erasure.
        return self.ceiling * (self.page_size + 64) + _HEADER_ALLOWANCE

    @property
    def temporary_reserve(self) -> int:
        # An automatic WAL checkpoint may also extend the main file.
        return self.journal_reserve + self.ceiling * self.page_size

    def stop(self, path: Path, budget: int) -> str | None:
        if self.mode not in {"delete", "truncate", "persist", "wal"}:
            return "unsupported_journal"
        if self.journal_reserve > _MAX_JOURNAL:
            return "journal_limit"
        if self.temporary_reserve > budget:
            return "temporary_limit"
        if self.temporary_reserve > disk_usage(path.parent).free:
            return "disk_space"
        return None

    def constrain(self, db: Connection) -> None:
        db.execute("PRAGMA cache_spill=OFF")
        db.execute("PRAGMA secure_delete=ON")
        bound = db.execute(f"PRAGMA max_page_count={self.ceiling}").fetchall()[0][0]
        require(condition=bound <= self.ceiling)

    def report(self, path: Path) -> Object:
        return {
            "storage_scope": "registry",
            "page_size": self.page_size,
            "page_count": self.pages,
            "journal_page_limit": (
                (_MAX_JOURNAL - _HEADER_ALLOWANCE) // (self.page_size + 64)
                - _GROWTH // self.page_size
            ),
            # The replay table has no root/session provenance. Neither current
            # claim visibility nor project membership establishes receipt access.
            "exclusion_keys": None,
            "exclusion_key_bytes": None,
            "exclusions_complete": False,
            "exclusion_reason": "unscoped_receipts",
            "fingerprint_bytes_per_receipt": len(digest([])),
            "database_bytes": path.stat().st_size,
            "page_bytes": self.pages * self.page_size,
            "free_page_bytes": self.free_pages * self.page_size,
            # Snapshot pages outside the freelist include schema, internal pages and slack.
            # WAL frames can make this differ from the current length of the main file.
            "in_use_page_bytes": (self.pages - self.free_pages) * self.page_size,
            "physical_breakdown_reason": (
                "dbstat_unavailable" if self.dbstat_available is False else "not_measured"
            ),
            "journal_mode": self.mode,
            **sidecars(path),
            "journal_reserve_bytes": self.journal_reserve,
            "journal_reserve_limit_bytes": _MAX_JOURNAL,
            "journal_reserve_excess_bytes": max(0, self.journal_reserve - _MAX_JOURNAL),
            "temporary_reserve_bytes": self.temporary_reserve,
            "temporary_peak_bytes": None,
            "physical_index_bytes": None,
            "physical_primary_bytes": None,
        }

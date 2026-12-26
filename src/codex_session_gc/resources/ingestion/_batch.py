# Copyright (c) 2026
"""A bounded read outside the registry writer transaction."""

from __future__ import annotations

import hashlib
import stat
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from codex_session_gc.domain import InvalidRecordError, PhysicalRepresentation
from codex_session_gc.domain.physical import ownership_from_path
from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.history import Coverage, Report, Selection, decode
from codex_session_gc.resources.history.reader import read_records
from codex_session_gc.resources.registry._validation import digest

from ._storage import DECODER, Checkpoint, Scope

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.history import Edit, Limits
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.sqlite_engine import Connection


def _persist(db: Connection, scope: str, event_id: str, edit: Edit, revision: int) -> None:
    coord = edit.source
    db.execute(
        """INSERT INTO history_events(seq,scope,event_id,path,renamed_to,operation,
    outcome,actor,turn,item,ordinal,recorded_thread,basis,boundary,ambiguous,revision)
    VALUES((SELECT COALESCE(MAX(seq),0)+1 FROM history_events WHERE scope=?),
    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(scope,event_id) DO NOTHING""",
        (
            scope,
            scope,
            event_id,
            edit.path,
            edit.renamed_to,
            edit.operation,
            edit.outcome,
            coord.actor,
            coord.turn,
            coord.item,
            str(coord.ordinal) if coord.ordinal is not None else None,
            coord.recorded_thread,
            coord.basis,
            coord.boundary,
            not (edit.absolute_endpoints and edit.join_candidate),
            revision,
        ),
    )


@dataclass(slots=True)
class Batch:
    registry: Registry
    scope: Scope
    ticket: str
    old: Checkpoint
    source: Selection
    prefix: str = ""
    position: int = 0
    checks: int = 0
    diverged: bool = False
    parsed: int = 0
    start_position: int = 0
    identities: dict[int, str] = field(default_factory=dict)

    def cancelled(self) -> bool:
        self.checks += 1
        if self.checks % 128 == 1:
            with self.registry.read() as db:
                self.scope.authorize(db, Right.REGISTER)
                return self.scope.read(db).ticket != self.ticket
        return False

    def consume(self, raw: bytes, report: Report) -> None:
        if not report.boundary and decode.session_id(raw) != self.scope.session:
            raise AccessDeniedError
        fingerprint = hashlib.sha256(bytes.fromhex(self.prefix) + raw).hexdigest()
        if report.boundary < self.old.boundary:
            report.boundary += 1
            if report.boundary == self.old.boundary and fingerprint != self.old.prefix:
                self.diverged = True
                raise ValueError
        else:
            size = len(report.edits)
            decode.line(raw, report, self.source.providers)
            self.parsed += 1
            if len(report.edits) > size:
                self.identities[report.boundary] = fingerprint
        self.position += len(raw)
        self.prefix = fingerprint

    def run(self, limits: Limits) -> Report:
        if self.old.decoder != DECODER:
            self.old = Checkpoint(revision=self.old.revision)
        same = self.old.generation == self.source.generation and self.old.path == str(
            self.source.path
        )
        if same and self.old.coverage == Coverage.COMPLETE:
            self.position = self.old.position
            self.prefix = self.old.prefix
            return Report(self.source.generation, boundary=self.old.boundary)
        offset, boundary = self._resume(same=same)
        self.start_position = offset
        self.position = offset
        report = read_records(
            self.source,
            limits,
            self.cancelled,
            consume=self.consume,
            resume=(offset, boundary),
        )
        if report.coverage in (Coverage.PHYSICAL_LIMIT, Coverage.DECODED_LIMIT):
            self._budget(report)
        return report

    def _resume(self, *, same: bool) -> tuple[int, int]:
        if self.source.path.suffix != ".jsonl":
            return 0, 0
        if same:
            self.prefix = self.old.prefix
            return self.old.position, self.old.boundary
        with self.registry.read() as db:
            self.scope.authorize(db, Right.REGISTER)
            row = db.execute(
                """SELECT position,boundary,prefix FROM history_verification
                WHERE scope=? AND path=? AND generation=? AND target=? AND decoder=?""",
                (
                    self.scope.key,
                    str(self.source.path),
                    self.source.generation,
                    self.old.prefix,
                    DECODER,
                ),
            ).fetchone()
        if not row:
            return 0, 0
        self.prefix = row[2]
        return row[0], row[1]

    def _budget(self, report: Report) -> None:
        if self.source.path.suffix == ".zst":
            if report.boundary <= self.old.boundary:
                report.coverage = Coverage.REPLAY_LIMIT
        elif self.start_position == self.position:
            report.coverage = Coverage.RECORD_BUDGET
        elif report.boundary < self.old.boundary:
            report.coverage = Coverage.VERIFYING

    def _save_verification(self, db: Connection, report: Report) -> None:
        if report.coverage == Coverage.VERIFYING:
            db.execute(
                """INSERT OR REPLACE INTO history_verification
                VALUES(?,?,?,?,?,?,?,?)""",
                (
                    self.scope.key,
                    str(self.source.path),
                    self.source.generation,
                    self.old.prefix,
                    DECODER,
                    self.position,
                    report.boundary,
                    self.prefix,
                ),
            )
        elif report.coverage != Coverage.RECORD_BUDGET:
            db.execute("DELETE FROM history_verification WHERE scope=?", (self.scope.key,))

    def commit(self, db: Connection, report: Report) -> Checkpoint:
        old = self.old
        self._save_verification(db, report)
        if report.coverage in (
            Coverage.CHANGED,
            Coverage.CANCELLED,
            Coverage.UNAVAILABLE,
            Coverage.RECORD_BUDGET,
            Coverage.REPLAY_LIMIT,
        ):
            return replace(old, coverage=report.coverage, revision=old.revision + 1)
        if self.diverged or report.boundary < old.boundary:
            if self.diverged or report.coverage in (
                Coverage.COMPLETE,
                Coverage.TRUNCATED,
                Coverage.MALFORMED,
            ):
                return Checkpoint(
                    path=str(self.source.path),
                    generation=self.source.generation,
                    coverage=Coverage.CHANGED,
                    revision=old.revision + 1,
                )
            return replace(old, coverage=report.coverage, revision=old.revision + 1)
        for edit in report.edits:
            if not (self.scope.visible(edit.path) and self.scope.visible(edit.renamed_to)):
                continue
            identity = digest([self.identities[edit.source.boundary], edit.path])
            _persist(db, self.scope.key, identity, edit, old.revision + 1)
        gaps = len(report.interrupted_turns) + len(report.incomplete_patches)
        return Checkpoint(
            str(self.source.path),
            self.source.generation,
            DECODER,
            report.boundary,
            self.position,
            self.prefix,
            report.coverage,
            "",
            old.gaps + gaps,
            old.revision + 1,
        )


def _protected_history(root: Path, path: Path, session: str) -> bool:
    """Recognize only canonical live and archived rollout files below the service root."""
    encoding = (
        PhysicalRepresentation.ZSTD if path.suffix == ".zst" else PhysicalRepresentation.PLAIN
    )
    try:
        owner = ownership_from_path(path, encoding)
    except InvalidRecordError:
        return False
    if str(owner.thread_id.value) != session:
        return False
    relative = path.relative_to(root).parts
    if root.name in {"sessions", "archived_sessions"}:
        relative = (root.name, *relative)
    date = path.name.removeprefix("rollout-").partition("T")[0]
    return relative in (("sessions", *date.split("-"), path.name), ("archived_sessions", path.name))


def selected(registry: Registry, scope: Scope, path: Path) -> Selection:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or not any(path.is_relative_to(root) for root in scope.roots)
    ):
        raise AccessDeniedError
    if path.is_relative_to(registry.path.parent) or any(
        path.is_relative_to(root) and not _protected_history(root, path, scope.session)
        for root in registry.service_roots
    ):
        raise AccessDeniedError
    if (
        path.resolve(strict=True) != path
        or path.lstat().st_nlink != 1
        or not stat.S_ISREG(path.lstat().st_mode)
    ):
        raise AccessDeniedError
    return Selection.observe(path, {})

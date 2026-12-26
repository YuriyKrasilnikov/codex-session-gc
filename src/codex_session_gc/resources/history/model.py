# Copyright (c) 2026
"""Minimal observations of file activity with independent source coverage."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum, auto
from pathlib import PurePosixPath


class Coverage(StrEnum):
    """Why a read stopped, independently of reported patch outcome."""

    COMPLETE = auto()
    DENIED = auto()
    UNAVAILABLE = auto()
    CHANGED = auto()
    UNSUPPORTED = auto()
    MALFORMED = auto()
    TRUNCATED = auto()
    PHYSICAL_LIMIT = auto()
    DECODED_LIMIT = auto()
    RECORD_LIMIT = auto()
    PAGE_LIMIT = auto()
    REPLAY_LIMIT = auto()
    RECORD_BUDGET = auto()
    VERIFYING = auto()
    REPEATED_CURSOR = auto()
    CANCELLED = auto()


class Basis(StrEnum):
    """Producer and representation of the report."""

    LEGACY = auto()
    PAGINATED = auto()
    METADATA = auto()


class Outcome(StrEnum):
    """Outcome of the whole patch, never confirmation of a path effect."""

    COMPLETED = auto()
    FAILED = auto()
    DECLINED = auto()
    UNKNOWN = auto()


class Operation(StrEnum):
    """Planned path operation, if recorded."""

    ADD = auto()
    DELETE = auto()
    UPDATE = auto()


@dataclass(frozen=True, slots=True)
class Limits:
    """Bounds for one invocation, including unrelated records and empty pages."""

    physical: int
    decoded: int
    record: int = 1024 * 1024
    pages: int = 128

    def __post_init__(self) -> None:
        """Reject empty budgets before opening any input."""
        if min(self.physical, self.decoded, self.record, self.pages) < 1:
            raise ValueError


@dataclass(frozen=True, slots=True)
class Coordinate:
    """Position in the selected source and optional original producer identifiers."""

    basis: Basis
    boundary: int
    actor: str | None
    turn: str | None
    item: str | None
    ordinal: int | None
    recorded_thread: str | None


@dataclass(frozen=True, slots=True)
class Edit:
    """One report, including uncertain attempts. Never a present file identity."""

    source: Coordinate
    path: str
    renamed_to: str | None
    operation: Operation | None
    outcome: Outcome
    net: tuple[int, int] | None = None
    preceding_cwd: str | None = None

    @property
    def absolute_endpoints(self) -> bool:
        """Whether both spellings are absolute on POSIX, without resolving them."""
        return all(
            PurePosixPath(path).is_absolute() for path in (self.path, self.renamed_to) if path
        )

    @property
    def join_candidate(self) -> tuple[str, str, str, int, str, str | None] | None:
        """Candidate within verified provider revision. Duplicates still require review."""
        coord = self.source
        if not (coord.actor and coord.turn and coord.item and coord.ordinal is not None):
            return None
        return coord.actor, coord.turn, coord.item, coord.ordinal, self.path, self.renamed_to


@dataclass(slots=True)
class Report:
    """A prefix of one generation. Failed reads charge an upper bound separately."""

    generation: str
    coverage: Coverage = Coverage.COMPLETE
    boundary: int = 0
    physical: int = 0
    failed_allowance: int = 0
    decoded: int = 0
    edits: list[Edit] = field(default_factory=list)
    unavailable_turns: list[str] = field(default_factory=list)
    interrupted_turns: list[str | None] = field(default_factory=list)
    incomplete_patches: list[int] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class AttemptComparison:
    """Preserve competing observations for the same operation and endpoint."""

    compatible: tuple[Edit, ...] = ()
    conflicts: tuple[Edit, ...] = ()


@dataclass(frozen=True, slots=True)
class PathChange:
    """Independent observation during one isolated operation on a known provider.

    The caller supplies the operation established by before and after file states.
    Present identity and the contents of either state are outside this record.
    """

    generation: str
    actor: str
    turn: str
    item: str
    path: str
    operation: Operation

    def matching_attempts(self, report: Report) -> tuple[Edit, ...]:
        """Withhold conflicting groups. Only a unique match can corroborate an attempt."""
        result = self.compare(report)
        return () if result.conflicts else result.compatible

    def _compatible(self, edit: Edit) -> bool:
        if edit.renamed_to is None:
            return self.operation is edit.operation
        if self.path == edit.path:
            return self.operation is Operation.DELETE
        return self.operation in (Operation.ADD, Operation.UPDATE)

    def compare(self, report: Report) -> AttemptComparison:
        """Compare an isolated path effect with attempts sharing its exact coordinates."""
        if (
            not self.generation
            or self.generation != report.generation
            or report.coverage is not Coverage.COMPLETE
        ):
            return AttemptComparison()
        if not (self.actor and self.turn and self.item and PurePosixPath(self.path).is_absolute()):
            return AttemptComparison()
        candidates = tuple(
            edit
            for edit in report.edits
            if edit.source.actor == self.actor
            and edit.source.turn == self.turn
            and edit.source.item == self.item
            and self.path in (edit.path, edit.renamed_to)
            and edit.source.basis is not Basis.METADATA
            and edit.absolute_endpoints
            and edit.path != edit.renamed_to
        )
        return AttemptComparison(
            tuple(edit for edit in candidates if self._compatible(edit)),
            tuple(edit for edit in candidates if not self._compatible(edit)),
        )

# Copyright (c) 2026

"""Independent file observations and unique measurement totals."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

type Identity = tuple[int, int]
type Parents = tuple[Identity, ...]


class Status(StrEnum):
    """Strength of a path association or reason for a coverage gap."""

    PRESENT = "present"
    ABSENT = "absent"
    UNOBSERVED = "unobserved"
    RESTRICTED = "restricted"
    CHANGED = "changed"
    DISPUTED = "disputed"


@dataclass(frozen=True, slots=True)
class Binding:
    """Match an exact observed version and every directory from the anchor."""

    path: Path
    version_id: str
    parents: Parents


@dataclass(frozen=True, slots=True)
class Observation:
    """A visible name with available evidence about its current contents."""

    path: Path
    status: Status
    binding: Binding | None = None
    logical_bytes: int | None = None
    allocated_bytes: int | None = None
    links: int | None = None
    identity: Identity | None = None
    mtime_ns: int | None = None
    ctime_ns: int | None = None

    @property
    def allocated_blocks(self) -> int | None:
        """Expose the filesystem count of 512-byte blocks, where available."""
        return None if self.allocated_bytes is None else self.allocated_bytes // 512


@dataclass(frozen=True, slots=True)
class Totals:
    """Known sums over unique versions, with gaps counted independently.

    Shared extents and open descriptors prevent a recovery estimate.
    """

    versions: int
    logical_bytes: int
    allocated_bytes: int
    unknown_logical: int
    unknown_allocation: int
    recoverable_bytes: None = None


@dataclass(frozen=True, slots=True)
class Report:
    """One observation batch, excluding restricted names and their counts."""

    items: tuple[Observation, ...]
    gaps: frozenset[Status]
    observed_ns: int

    @property
    def totals(self) -> Totals:
        """Count the same observed version exactly once across all names."""
        versions = {
            item.binding.version_id: item for item in self.items if item.binding is not None
        }
        unknown = sum(item.binding is None and item.status != Status.ABSENT for item in self.items)
        return Totals(
            len(versions),
            sum(item.logical_bytes or 0 for item in versions.values()),
            sum(item.allocated_bytes or 0 for item in versions.values()),
            unknown + sum(item.logical_bytes is None for item in versions.values()),
            unknown + sum(item.allocated_bytes is None for item in versions.values()),
        )

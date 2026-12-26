# Copyright (c) 2026
"""Immutable cleanup bindings and executor evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


class JournalError(ValueError):
    """Invalid binding, unsupported journal or inconsistent evidence."""


class State(StrEnum):
    """Persisted progress of one exact candidate."""

    UNATTEMPTED = "unattempted"
    UNCERTAIN = "uncertain"
    CONFIRMED = "confirmed"
    REFUSED = "refused"


def validate(value: str) -> None:
    """Bound identifiers and evidence references returned to readers."""
    maximum = 256
    if (
        not isinstance(value, str)
        or not value
        or not value.isprintable()
        or len(value.encode()) > maximum
    ):
        raise JournalError


@dataclass(frozen=True, slots=True)
class Target:
    """One authorized name and the exact identities reviewed for it."""

    path: Path
    version_id: str
    parents: tuple[tuple[int, int], ...]
    revision: str

    def binding(self) -> str:
        """Commit the exact name and parent chain without retaining private paths."""
        validate(self.version_id)
        validate(self.revision)
        if (
            not self.path.is_absolute()
            or ".." in self.path.parts
            or not self.parents
            or not isinstance(self.parents, tuple)
            or any(not isinstance(pair, tuple) for pair in self.parents)
        ):
            raise JournalError
        data = json.dumps([str(self.path), self.parents], separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Intent:
    """A confirmed subset of a frozen review, independent of transport."""

    operation_id: str
    executor: str
    membership: str
    revision: str
    targets: tuple[Target, ...]

    def __post_init__(self) -> None:
        """Reject empty or ambiguous selections."""
        for value in (self.operation_id, self.executor, self.membership, self.revision):
            validate(value)
        if (
            not isinstance(self.targets, tuple)
            or not self.targets
            or len({item.version_id for item in self.targets}) != len(self.targets)
        ):
            raise JournalError


@dataclass(frozen=True, slots=True)
class Outcome:
    """A trusted executor result or an attributable reconciliation receipt."""

    state: State
    evidence: str

    def __post_init__(self) -> None:
        """Require explicit evidence even for refusal or uncertainty."""
        if not isinstance(self.state, State) or self.state is State.UNATTEMPTED:
            raise JournalError
        validate(self.evidence)


@dataclass(frozen=True, slots=True)
class Item:
    """Status at the original review ordinal."""

    index: int
    version_id: str
    state: State
    evidence: str | None


@dataclass(frozen=True, slots=True)
class Page:
    """Bounded view of an attempt with an overall result."""

    operation_id: str
    result: str
    items: tuple[Item, ...]
    next_offset: int | None

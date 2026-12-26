# Copyright (c) 2026

"""Bounded observations of known paths beyond database schema checks."""

from __future__ import annotations

import stat
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


class Presence(StrEnum):
    """Outcome of the path metadata observation."""

    PRESENT = "present"
    ABSENT_AT_PATH = "absent_at_path"
    UNKNOWN = "unknown"


class ProfileRelation(StrEnum):
    """Relation to the loaded database contract."""

    DECLARED_IN_PROFILE = "declared_in_profile"
    OUTSIDE_PROFILE = "outside_profile"
    UNKNOWN = "unknown"


class ProducerRootObservation(StrEnum):
    """Whether the producer root was independently observed."""

    NOT_OBSERVED = "not_observed"


@dataclass(frozen=True)
class PathObservation:
    """One bounded observation of a known path."""

    component: str
    path: str
    presence: Presence
    profile_relation: ProfileRelation
    observed_at: str
    detail: str
    next_action: str


@dataclass(frozen=True)
class Coverage:
    """Path observations and their limits."""

    inspected_root: str
    producer_root_observation: ProducerRootObservation
    observations: tuple[PathObservation, ...]
    boundary: str = (
        "Only the named path was checked; this is not a complete inventory, global snapshot, "
        "proof of store use, or permission to delete."
    )


_PATHS = (
    ("guardian_v3_board", "message_board_guardian_1.sqlite"),
    ("turn_metadata_cache", "turn_metadata_1.sqlite"),
    ("rollout_images", "rollout-images/images_1.sqlite"),
)


def observe_coverage(home: Path, declared_names: set[str] | None, deadline: float) -> Coverage:
    """Inspect named final path components without following or opening them."""
    observations = tuple(_observe_path(home, declared_names, deadline, *item) for item in _PATHS)
    return Coverage(str(home), ProducerRootObservation.NOT_OBSERVED, observations)


def _path_mode(home: Path, path: Path) -> int | None:
    try:
        if path.parent != home and not stat.S_ISDIR(path.parent.lstat().st_mode):
            message = "Expected a directory inside the inspected root, without symlinks"
            raise OSError(message)
        return path.lstat().st_mode
    except FileNotFoundError:
        return None


def _observe_path(
    home: Path, declared_names: set[str] | None, deadline: float, component: str, filename: str
) -> PathObservation:
    path = home / filename
    relation = (
        ProfileRelation.UNKNOWN
        if declared_names is None
        else ProfileRelation.DECLARED_IN_PROFILE
        if filename in declared_names
        else ProfileRelation.OUTSIDE_PROFILE
    )
    try:
        if time.monotonic() >= deadline:
            message = "Observation exceeded --timeout-seconds"
            raise TimeoutError(message)
        mode = _path_mode(home, path)
        if time.monotonic() >= deadline:
            message = "Observation exceeded --timeout-seconds"
            raise TimeoutError(message)
        if mode is None:
            presence = Presence.ABSENT_AT_PATH
            detail = "No file was found at this path; other roots were not checked."
            action = "Check the effective producer root if this component is expected."
        elif not stat.S_ISREG(mode):
            presence = Presence.UNKNOWN
            detail = "The final path component is not a regular file (a symlink is not followed)."
            action = "Check the path and effective producer root."
        else:
            presence = Presence.PRESENT
            detail = "A regular file was observed by name; its schema and use were not checked."
            if relation is ProfileRelation.OUTSIDE_PROFILE:
                detail += " This store is outside the cleanup profile."
                if component == "turn_metadata_cache":
                    detail += " Cached steering text, image paths and search metadata may remain."
            action = "Establish its use and support before working with it."
            if component == "rollout_images":
                detail += " Image ownership was not checked."
                action = (
                    "Check CODEX_HOME even if SQLite uses another root. Cleanup requires "
                    "verified absence of affected image owners."
                )
    except OSError as error:
        presence = Presence.UNKNOWN
        detail = f"Path observation unavailable: {error}"
        action = "Check the path, access and effective producer root, then retry."
    return PathObservation(
        component=component,
        path=str(path),
        presence=presence,
        profile_relation=relation,
        observed_at=datetime.now(UTC).isoformat(),
        detail=detail,
        next_action=action,
    )

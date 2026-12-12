# Copyright (c) 2026

"""Bound exact files transferred within one publisher workflow run."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES

if TYPE_CHECKING:
    from pathlib import Path

_NAMES = (
    "catalog.json",
    "badge.json",
    "index.html",
    "home.html",
    "guides.json",
    "observations.json",
)


class StageError(ValueError):
    """The bounded same-run stage does not match its expected identity."""


@dataclass(frozen=True, slots=True)
class StageFiles:
    """Exact stage members without an interpretation of their contents."""

    catalog: bytes
    badge: bytes
    index: bytes
    home: bytes
    guides: bytes
    observations: bytes


def _fail(message: str) -> NoReturn:
    raise StageError(message)


def _members(stage: StageFiles) -> tuple[bytes, ...]:
    if not isinstance(stage, StageFiles):
        _fail("A typed stage is required.")
    values = (stage.catalog, stage.badge, stage.index, stage.home, stage.guides, stage.observations)
    if any(type(item) is not bytes or not 0 < len(item) <= MANIFEST_MAX_BYTES for item in values):
        _fail("A stage member exceeds its byte bound or is not immutable bytes.")
    return values


def _digest(values: tuple[bytes, ...]) -> str:
    entries = {
        name: {"sha256": hashlib.sha256(value).hexdigest(), "size": len(value)}
        for name, value in zip(_NAMES, values, strict=True)
    }
    raw = (json.dumps(entries, sort_keys=True, separators=(",", ":")) + "\n").encode()
    return hashlib.sha256(raw).hexdigest()


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_uid


def _owned_directory(path: Path) -> int:
    if not path.is_absolute():
        _fail("The stage path must be absolute.")
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(descriptor)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        os.close(descriptor)
        _fail("The stage must be an owned directory.")
    return descriptor


def _read_member(directory: int, name: str) -> tuple[bytes, tuple[int, int, int, int, int, int]]:
    descriptor = os.open(
        name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory
    )
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or not 0 < before.st_size <= MANIFEST_MAX_BYTES
        ):
            _fail("A stage member is not an owned, bounded regular file.")
        raw = stream.read(MANIFEST_MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
        named = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if _identity(before) != _identity(after) or _identity(before) != _identity(named):
            _fail("A stage member changed during observation.")
        if len(raw) != before.st_size:
            _fail("A stage member changed length during observation.")
        return raw, _identity(before)


def write_stage(path: Path, stage: StageFiles) -> str:
    """Create an absent stage with the exact members and return its digest."""
    values = _members(stage)
    if not path.is_absolute() or path.name in ("", ".", ".."):
        _fail("The stage path must name an absolute task directory.")
    try:
        path.mkdir(mode=0o700)
        directory = _owned_directory(path)
        try:
            created: list[str] = []
            original = os.fstat(directory)
            try:
                _write_members(directory, values, created)
            except OSError:
                _discard_created(path, directory, original, created)
                raise
        finally:
            os.close(directory)
    except OSError as error:
        message = "The publication stage could not be created."
        raise StageError(message) from error
    return _digest(values)


def _write_members(directory: int, values: tuple[bytes, ...], created: list[str]) -> None:
    for name, value in zip(_NAMES, values, strict=True):
        descriptor = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=directory,
        )
        created.append(name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)


def _discard_created(
    path: Path, directory: int, original: os.stat_result, names: list[str]
) -> None:
    """Remove only files from this failed creation while the directory is unchanged."""
    with suppress(OSError):
        current = path.stat(follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (original.st_dev, original.st_ino):
            return
        for name in names:
            os.unlink(name, dir_fd=directory)
        path.rmdir()


def read_stage(path: Path, expected_sha256: str) -> StageFiles:
    """Read an owned fixed-name stage only if all bytes match its expected digest."""
    if (
        not isinstance(expected_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
    ):
        _fail("The stage digest is invalid.")
    try:
        directory = _owned_directory(path)
        try:
            before = os.fstat(directory)
            with os.scandir(directory) as entries:
                if {entry.name for entry in entries} != set(_NAMES):
                    _fail("The publication stage file set differs.")
            captured = tuple(_read_member(directory, name) for name in _NAMES)
            values = tuple(raw for raw, _ in captured)
            for name, (_, identity) in zip(_NAMES, captured, strict=True):
                if _identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) != identity:
                    _fail("A stage member changed during observation.")
            after = os.fstat(directory)
            named = path.stat(follow_symlinks=False)
            if _identity(before) != _identity(after) or _identity(before) != _identity(named):
                _fail("The publication stage changed during observation.")
        finally:
            os.close(directory)
    except OSError as error:
        message = "The publication stage could not be read."
        raise StageError(message) from error
    if _digest(values) != expected_sha256:
        _fail("The publication stage digest differs.")
    return StageFiles(*values)

# Copyright (c) 2026

"""Read and cross-check canonical catalog inputs before publication."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from codex_session_gc.compatibility.catalog import (
    parse_catalog,
    validate_assessment,
    validate_publication_transition,
    validate_record,
)

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.compatibility.catalog import Catalog


class PublicationInputError(ValueError):
    """Canonical publication inputs are missing, unsafe or inconsistent."""


def _directory(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        msg = "Publication input directory is absent or is a symlink."
        raise PublicationInputError(msg)


def _identity(info: os.stat_result) -> tuple[int, ...]:
    """Retain identity and change indicators without treating reads as writes."""
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_uid,
        info.st_gid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _read(path: Path, maximum: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        msg = "Publication input is absent or is not a regular file."
        raise PublicationInputError(msg)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            msg = "Publication input size is outside its bound."
            raise PublicationInputError(msg)
        raw = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    if _identity(info) != _identity(after) or len(raw) != info.st_size:
        msg = "Publication input changed during observation."
        raise PublicationInputError(msg)
    return raw


def load_candidate(root: Path, previous: Catalog | None) -> tuple[Catalog, dict[str, bytes]]:
    """Parse all exact inputs and compare to a caller-authenticated prior snapshot.

    This function does not authenticate previous, qualify any consumer, or
    authorize a publication. The caller supplies prior evidence or a verified
    initial-publication decision separately.
    """
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        msg = "Source root must be an absolute regular directory."
        raise PublicationInputError(msg)
    compatibility = root / "compatibility"
    record_root = compatibility / "records"
    _directory(compatibility)
    _directory(record_root)
    catalog = parse_catalog(_read(compatibility / "catalog.json", MANIFEST_MAX_BYTES))
    validate_publication_transition(previous, catalog)
    records = {
        record.sha256: _read(record_root / f"{record.sha256}.json", record.size)
        for record in catalog.records
    }
    for record in catalog.records:
        validate_record(catalog, record.sha256, records[record.sha256])
    for consumer in catalog.consumers:
        for decision in consumer.decisions:
            validate_assessment(
                catalog, consumer.manifest_sha256, decision, records[decision.record_sha256]
            )
    return catalog, records

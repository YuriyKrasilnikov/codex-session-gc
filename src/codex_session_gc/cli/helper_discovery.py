# Copyright (c) 2026

"""Resolve the helper for the running release without executing candidates."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.execution.closed_work_request import QualifiedHelperContract

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES, parse_manifest
from codex_session_gc.execution.closed_work_profile import WIRE_VERSION, load_closed_work_contract
from codex_session_gc.execution.resource_policy import TIMEOUT_SECONDS
from codex_session_gc.installation.helper_observation import observe_helper
from codex_session_gc.installation.read_budget import ReadBudget

HELPER_MAX_BYTES = 512 * 1024**2


@dataclass(frozen=True, slots=True)
class HelperDiscovery:
    """A qualified path or an actionable explanation of its absence."""

    path: Path | None
    reason: str | None


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _manifest(path: Path, budget: ReadBudget) -> Iterator[bytes]:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MANIFEST_MAX_BYTES:
            message = "Manifest is not bounded regular data."
            raise ValueError(message)
        budget.check(before.st_size)
        data = os.pread(fd, before.st_size + 1, 0)
        budget.check()
        if (
            len(data) != before.st_size
            or _identity(before) != _identity(os.fstat(fd))
            or _identity(before) != _identity(path.stat(follow_symlinks=False))
        ):
            message = "Manifest changed during observation."
            raise ValueError(message)
        yield data
        budget.check()
        if _identity(before) != _identity(os.fstat(fd)) or _identity(before) != _identity(
            path.stat(follow_symlinks=False)
        ):
            message = "Manifest changed during observation."
            raise ValueError(message)
    finally:
        os.close(fd)


def _marker_exists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _managed_helper(root: Path, contract: QualifiedHelperContract, budget: ReadBudget) -> Path:
    with _manifest(root / "manifest.json", budget) as raw:
        manifest = parse_manifest(raw)
        item = manifest.files["codex-session-gc-native"]
        if (
            manifest.version != root.name
            or manifest.version != version("codex-session-gc")
            or manifest.raw["wire_version"] != WIRE_VERSION
            or manifest.raw["native_source_identity"] != contract.source_identity
            or manifest.raw["wheel_contract_sha256"]
            != hashlib.sha256(contract.evidence.data).hexdigest()
            or item.sha256 != contract.binary_sha256.hex()
        ):
            message = "Manifest does not match the running release contract."
            raise ValueError(message)
        candidate = root / "codex-session-gc-native"
        with observe_helper(candidate, budget) as observed:
            if not os.access(candidate, os.X_OK, effective_ids=True):
                message = "Helper is not executable by the current user."
                raise ValueError(message)
            if observed.identity[2] != item.size or observed.digest != contract.binary_sha256:
                message = "Helper does not match the running release contract."
                raise ValueError(message)
            observed.validate(budget)
    return candidate


def _source_helper(expected: bytes, budget: ReadBudget) -> Path | None:
    repository = Path(__file__).resolve().parents[3]
    candidates = []
    distribution = repository / "dist"
    if distribution.is_dir():
        candidates.extend(sorted(distribution.glob("*/codex-session-gc-native")))
    candidates.append(repository / "native/build/debug/codex-session-gc-native")
    for name in ("codex-session-gc-native", "gc-native"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        try:
            if not os.access(candidate, os.X_OK):
                continue
            with observe_helper(candidate, budget) as observed:
                if observed.digest == expected:
                    return candidate.absolute()
        except OSError, ValueError:
            continue
    return None


def discover_helper() -> HelperDiscovery:
    """Observe one managed helper, or the existing checkout/PATH candidates."""
    prefix = Path(sys.prefix).absolute()
    root = prefix.parent
    managed = (
        prefix.name == "venv"
        and root.parent.name == "releases"
        and (
            _marker_exists(root / "manifest.json")
            or _marker_exists(root.parent.parent / "installations")
        )
    )
    try:
        contract = load_closed_work_contract()
        budget = ReadBudget(HELPER_MAX_BYTES, time.monotonic() + TIMEOUT_SECONDS)
        if managed:
            return HelperDiscovery(_managed_helper(root, contract, budget), None)
        path = _source_helper(contract.binary_sha256, budget)
        if path is not None:
            return HelperDiscovery(path, None)
    except (OSError, ValueError, KeyError, PackageNotFoundError, RecursionError) as error:
        if managed:
            return HelperDiscovery(
                None,
                f"Installed release helper unavailable: {error} "
                "Restore or reinstall the matching release.",
            )
        return HelperDiscovery(
            None,
            f"Helper discovery unavailable: {error} "
            "Supply --helper with the matching release executable.",
        )
    return HelperDiscovery(
        None,
        "No qualified helper found in this unrecognized or checkout context. "
        "Supply --helper with the matching release executable.",
    )

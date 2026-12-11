# Copyright (c) 2026
"""Read bounded resources from one verified completed installation."""

from __future__ import annotations

import hashlib
import os
import stat
import zipfile
from dataclasses import dataclass
from typing import TYPE_CHECKING

from codex_session_gc.artifacts.bundle import WHEEL_CONTRACT_MAX_BYTES, parse_manifest
from codex_session_gc.compatibility.record import MAX_RECORD_BYTES
from codex_session_gc.installation.activation import (
    SupportContext,
    _digest,
    _fingerprint,
    _read_manifest,
    completed_installation,
)
from codex_session_gc.installation.payload import _check_zip_directory

if TYPE_CHECKING:
    from codex_session_gc.installation.read_budget import ReadBudget


@dataclass(frozen=True, slots=True)
class InstalledSupportResources:
    """Exact resources and helper identity from the selected verified wheel."""

    record_raw: bytes | None
    profile: bytes
    helper_sha256: str


def read_installed_support_resources(
    context: SupportContext, budget: ReadBudget
) -> InstalledSupportResources:
    """Observe installation resources without importing or executing its code."""
    with completed_installation(
        context.layout, context.installation_id, budget=budget
    ) as installed:
        if installed.binding != context.binding or installed.release != context.release:
            msg = "Installation changed during bundled support observation."
            raise ValueError(msg)
        manifest_raw = _read_manifest(installed.release / "manifest.json", budget)
        if hashlib.sha256(manifest_raw).hexdigest() != context.binding.manifest_sha256:
            msg = "Installed manifest changed during observation."
            raise ValueError(msg)
        manifest = parse_manifest(manifest_raw)
        wheel_name = f"codex_session_gc-{context.consumer_version}-py3-none-any.whl"
        wheel_path = installed.release / wheel_name
        _check_zip_directory(wheel_path, budget)
        descriptor = os.open(wheel_path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as wheel:
            before = os.fstat(wheel.fileno())
            if (
                not stat.S_ISREG(before.st_mode)
                or _digest(wheel.fileno(), budget) != manifest.files[wheel_name].sha256
            ):
                msg = "Installed wheel differs from its verified manifest."
                raise ValueError(msg)
            with zipfile.ZipFile(wheel) as archive:
                names = archive.namelist()

                def read(name: str, limit: int, *, required: bool) -> bytes | None:
                    count = names.count(name)
                    if count == 0 and not required:
                        return None
                    if count != 1:
                        msg = "Installed wheel resource is missing or duplicated."
                        raise ValueError(msg)
                    info = archive.getinfo(name)
                    budget.check(info.file_size)
                    if info.file_size > limit:
                        msg = "Installed wheel resource exceeds its bound."
                        raise ValueError(msg)
                    raw = archive.read(info)
                    budget.check()
                    return raw

                profile = read(
                    "codex_session_gc/execution/closed_work_contract.json",
                    WHEEL_CONTRACT_MAX_BYTES,
                    required=True,
                )
                record = read(
                    "codex_session_gc/compatibility/support.json", MAX_RECORD_BYTES, required=False
                )
            if _fingerprint(before) != _fingerprint(os.fstat(wheel.fileno())) or _fingerprint(
                before
            ) != _fingerprint(wheel_path.stat(follow_symlinks=False)):
                msg = "Installed wheel changed during observation."
                raise ValueError(msg)
        if profile is None:
            msg = "Installed profile is unavailable."
            raise ValueError(msg)
        budget.check()
        return InstalledSupportResources(
            record, profile, manifest.files["codex-session-gc-native"].sha256
        )

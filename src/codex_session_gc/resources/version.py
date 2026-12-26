# Copyright (c) 2026
"""Common observation identity across discovery, registration and cleanup."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import os


def version_id(info: os.stat_result) -> str:
    """Identify one observed file generation, independent of its names.

    Matching metadata is necessary but does not guarantee stable access.
    """
    identity = f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"
    return hashlib.sha256(identity.encode("ascii")).hexdigest()

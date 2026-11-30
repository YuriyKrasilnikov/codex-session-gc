# Copyright (c) 2026

"""Read-only validation of cleanup receipt placement."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def resolve_receipt_location(home: Path, receipts: Path) -> tuple[Path, Path]:
    """Resolve both paths and reject receipt storage within the selected home."""
    resolved_home = home.expanduser().resolve()
    resolved_receipts = receipts.expanduser().resolve()
    if resolved_receipts == resolved_home or resolved_home in resolved_receipts.parents:
        message = "Receipt directory must be outside the selected home."
        raise ValueError(message)
    for component in reversed((resolved_receipts, *resolved_receipts.parents)):
        try:
            mode = component.stat().st_mode
        except FileNotFoundError:
            break
        if not stat.S_ISDIR(mode):
            message = f"Receipt directory component is not a directory: {component}"
            raise ValueError(message)
    return resolved_home, resolved_receipts

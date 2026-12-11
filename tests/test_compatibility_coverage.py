# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from codex_session_gc.compatibility.coverage import Presence, ProfileRelation, observe_coverage

if TYPE_CHECKING:
    from pathlib import Path


def test_turn_metadata_cache_is_observed_outside_profile(tmp_path: Path) -> None:
    (tmp_path / "turn_metadata_1.sqlite").write_bytes(b"cached data")
    coverage = observe_coverage(tmp_path, {"state_5.sqlite"}, time.monotonic() + 1)
    cache = next(item for item in coverage.observations if item.component == "turn_metadata_cache")
    assert cache.presence is Presence.PRESENT
    assert cache.profile_relation is ProfileRelation.OUTSIDE_PROFILE
    assert "steering text" in cache.detail
    assert (tmp_path / "turn_metadata_1.sqlite").read_bytes() == b"cached data"

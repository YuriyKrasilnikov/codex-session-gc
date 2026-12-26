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


def test_rollout_image_observation_is_metadata_only(tmp_path: Path) -> None:
    directory = tmp_path / "rollout-images"
    database = directory / "images_1.sqlite"
    before = observe_coverage(tmp_path, set(), time.monotonic() + 1)
    missing = next(item for item in before.observations if item.component == "rollout_images")
    assert missing.presence is Presence.ABSENT_AT_PATH
    assert not directory.exists()
    directory.mkdir()
    database.write_bytes(b"not a database")
    after = observe_coverage(tmp_path, set(), time.monotonic() + 1)
    image = next(item for item in after.observations if item.component == "rollout_images")
    assert image.path == str(database)
    assert image.profile_relation is ProfileRelation.OUTSIDE_PROFILE
    assert image.presence is Presence.PRESENT
    assert "ownership was not checked" in image.detail
    assert "CODEX_HOME" in image.next_action
    assert list(directory.iterdir()) == [database]
    assert database.read_bytes() == b"not a database"


def test_rollout_image_observation_declines_directory_alias(tmp_path: Path) -> None:
    outside = tmp_path / "other"
    outside.mkdir()
    (outside / "images_1.sqlite").touch()
    (tmp_path / "rollout-images").symlink_to(outside)
    coverage = observe_coverage(tmp_path, None, time.monotonic() + 1)
    image = next(item for item in coverage.observations if item.component == "rollout_images")
    assert image.presence is Presence.UNKNOWN

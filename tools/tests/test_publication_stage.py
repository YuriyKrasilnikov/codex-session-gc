# Copyright (c) 2026

"""Same-run stage binds exactly the bounded file set and content."""

from __future__ import annotations

from pathlib import Path

import pytest

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from tools.compatibility.publication_stage import StageError, StageFiles, read_stage, write_stage


def _require(condition: object, message: str) -> None:
    if not condition:
        pytest.fail(message)


def _stage() -> StageFiles:
    return StageFiles(b"catalog", b"badge", b"index", b"home", b"guides", b"observations")


def test_roundtrip_has_deterministic_identity_and_exact_files(tmp_path: Path) -> None:
    """Identical stage bytes produce an identical portable identity."""
    first, second = tmp_path / "first", tmp_path / "second"
    digest = write_stage(first, _stage())
    _require(read_stage(first, digest) == _stage(), "Stage did not round-trip")
    _require(write_stage(second, _stage()) == digest, "Stage digest changed with its path")
    _require(
        {path.name for path in first.iterdir()}
        == {
            "catalog.json",
            "badge.json",
            "index.html",
            "home.html",
            "guides.json",
            "observations.json",
        },
        "Stage contains an unexpected file",
    )
    with pytest.raises(StageError):
        write_stage(first, _stage())


@pytest.mark.parametrize(
    "name",
    ["catalog.json", "badge.json", "index.html", "home.html", "guides.json", "observations.json"],
)
def test_changed_member_never_matches(name: str, tmp_path: Path) -> None:
    """Changing any bound member invalidates the stage."""
    path = tmp_path / "stage"
    digest = write_stage(path, _stage())
    (path / name).write_bytes(b"changed")
    with pytest.raises(StageError):
        read_stage(path, digest)


@pytest.mark.parametrize("kind", ["extra", "missing", "symlink", "oversized"])
def test_refuse_changed_file_set_and_unsafe_members(kind: str, tmp_path: Path) -> None:
    """Extra, absent, linked and oversized members are refused."""
    path = tmp_path / "stage"
    digest = write_stage(path, _stage())
    member = path / "badge.json"
    if kind == "extra":
        (path / "extra").write_bytes(b"extra")
    elif kind == "missing":
        member.unlink()
    elif kind == "symlink":
        member.unlink()
        member.symlink_to(path / "catalog.json")
    else:
        with member.open("wb") as stream:
            stream.truncate(MANIFEST_MAX_BYTES + 1)
    with pytest.raises(StageError):
        read_stage(path, digest)


def test_refuse_invalid_digest_path_and_stage_bytes(tmp_path: Path) -> None:
    """Malformed bounds and identities do not authorize a stage read or write."""
    path = tmp_path / "stage"
    digest = write_stage(path, _stage())
    with pytest.raises(StageError):
        read_stage(path, "A" * 64)
    with pytest.raises(StageError):
        read_stage(path, "0" * 64)
    with pytest.raises(StageError):
        read_stage(Path("relative"), digest)
    with pytest.raises(StageError):
        write_stage(tmp_path / "empty", StageFiles(b"", b"b", b"c", b"d", b"e", b"f"))
    _require(not (tmp_path / "empty").exists(), "Invalid input created a stage")


def test_refuse_symlinked_stage_directory(tmp_path: Path) -> None:
    """A stage directory cannot be redirected through a symbolic link."""
    path = tmp_path / "stage"
    digest = write_stage(path, _stage())
    link = tmp_path / "link"
    link.symlink_to(path, target_is_directory=True)
    with pytest.raises(StageError):
        read_stage(link, digest)

# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import copy
import hashlib
import json
import os
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

from codex_session_gc.compatibility.catalog import CatalogError
from tests.test_compatibility_catalog import _fixture
from tools.compatibility.publication_candidate import PublicationInputError, load_candidate


def _write(root: Path, document: dict[str, Any], raw: bytes) -> None:
    directory = root / "compatibility"
    records = directory / "records"
    records.mkdir(parents=True, exist_ok=True)
    (directory / "catalog.json").write_text(json.dumps(document), encoding="utf-8")
    (records / f"{hashlib.sha256(raw).hexdigest()}.json").write_bytes(raw)


def test_exact_canonical_records_and_previous_transition(tmp_path: Path) -> None:
    document, raw = _fixture()
    _write(tmp_path, document, raw)
    first, records = load_candidate(tmp_path, None)
    assert list(records.values()) == [raw]
    revised = copy.deepcopy(document)
    revised["revision"] = 2
    revised["consumers"][0]["decisions"][0].update(state="withdrawn", reason="Withdrawn.")
    _write(tmp_path, revised, raw)
    second, _ = load_candidate(tmp_path, first)
    assert second.revision == revised["revision"]
    with pytest.raises(CatalogError):
        load_candidate(
            tmp_path,
            second.__class__(second.raw, second.sha256, 3, second.records, second.consumers),
        )


def test_refuses_changed_or_symlinked_record(tmp_path: Path) -> None:
    document, raw = _fixture()
    _write(tmp_path, document, raw)
    record = tmp_path / "compatibility" / "records" / f"{hashlib.sha256(raw).hexdigest()}.json"
    record.write_bytes(raw + b" ")
    with pytest.raises(PublicationInputError):
        load_candidate(tmp_path, None)
    record.unlink()
    other = tmp_path / "record"
    other.write_bytes(raw)
    record.symlink_to(other)
    with pytest.raises(PublicationInputError):
        load_candidate(tmp_path, None)


@pytest.mark.parametrize("changed", ["st_atime_ns", "st_mtime_ns", "st_ctime_ns"])
def test_read_distinguishes_access_time_from_content_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    """An access-time-only observation succeeds; modification indicators refuse."""
    document, raw = _fixture()
    _write(tmp_path, document, raw)
    real_fstat = os.fstat
    calls = 0
    second_observation = 2

    def observed_fstat(fd: int) -> os.stat_result:
        nonlocal calls
        actual = real_fstat(fd)
        calls += 1
        fields = {
            name: getattr(actual, name)
            for name in (
                "st_dev",
                "st_ino",
                "st_mode",
                "st_nlink",
                "st_uid",
                "st_gid",
                "st_size",
                "st_mtime_ns",
                "st_ctime_ns",
                "st_atime_ns",
            )
        }
        if calls == second_observation:
            fields[changed] += 1
        return cast("os.stat_result", SimpleNamespace(**fields))

    monkeypatch.setattr(os, "fstat", observed_fstat)
    if changed == "st_atime_ns":
        catalog, records = load_candidate(tmp_path, None)
        assert catalog.records[0].sha256 == hashlib.sha256(raw).hexdigest()
        assert list(records.values()) == [raw]
        assert calls > second_observation
    else:
        with pytest.raises(PublicationInputError, match="changed during observation"):
            load_candidate(tmp_path, None)
        assert calls == second_observation


def test_catalog_read_with_stale_access_time(tmp_path: Path) -> None:
    """A normal read may update access time on a stable catalog."""
    document, raw = _fixture()
    _write(tmp_path, document, raw)
    catalog_path = tmp_path / "compatibility" / "catalog.json"
    info = catalog_path.stat()
    os.utime(catalog_path, ns=(1_000_000_000, info.st_mtime_ns))
    catalog, records = load_candidate(tmp_path, None)
    assert catalog.records[0].sha256 == hashlib.sha256(raw).hexdigest()
    assert list(records.values()) == [raw]

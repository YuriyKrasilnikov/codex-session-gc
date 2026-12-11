# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import copy
import hashlib
import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from codex_session_gc.compatibility.catalog import CatalogError
from tests.test_compatibility_catalog import _fixture
from tools.compatibility.publication_candidate import PublicationInputError, load_candidate


def _write(root: Path, document: dict, raw: bytes) -> None:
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

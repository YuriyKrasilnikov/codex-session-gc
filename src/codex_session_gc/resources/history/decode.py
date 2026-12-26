# Copyright (c) 2026
"""Validate producer envelopes and project only the fields used by history review."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

from .model import Basis, Coordinate, Edit, Operation, Outcome

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .model import Report


type Object = dict[str, object]


def _unique(pairs: list[tuple[str, object]]) -> Object:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def _invalid(_text: str) -> None:
    raise ValueError


def _object(value: object) -> Object:
    if not isinstance(value, dict):
        raise TypeError
    return cast("Object", value)


def _array(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError
    return value


def _load(data: bytes) -> Object:
    return _object(json.loads(data.decode(), object_pairs_hook=_unique, parse_constant=_invalid))


def _text(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError
    value.encode()
    return value


def _optional(value: object) -> str | None:
    return None if value is None else _text(value)


def _number(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError
    return value


def _patch(source: Coordinate, item: Object) -> list[Edit]:
    status = item.get("status")
    outcome = Outcome(_text(status)) if status is not None else Outcome.UNKNOWN
    if source.basis is Basis.LEGACY and item.get("success") is not (outcome is Outcome.COMPLETED):
        outcome = Outcome.UNKNOWN
    edits = []
    for path, raw in _object(item.get("changes", {})).items():
        change = _object(raw)
        operation = Operation(_text(change.get("type")))
        target = _optional(change.get("move_path"))
        if target is not None and operation is not Operation.UPDATE:
            raise ValueError
        edits.append(Edit(source, _text(path), target, operation, outcome))
    return edits


def _completion(
    event: Object, ordinal: object, boundary: int, providers: Mapping[str, str]
) -> list[Edit]:
    turn = _optional(event.get("turn_id") or None)
    if event["type"] == "patch_apply_end":
        item = event
        key = "call_id"
        basis = Basis.LEGACY
    else:
        item = _object(event.get("item"))
        if _text(item.get("type")) != "FileChange":
            return []
        key = "id"
        basis = Basis.PAGINATED
    source = Coordinate(
        basis,
        boundary,
        providers.get(turn) if turn else None,
        turn,
        _optional(item.get(key)),
        None if ordinal is None else _number(ordinal),
        _optional(event.get("thread_id")),
    )
    return _patch(source, item)


def line(data: bytes, report: Report, providers: Mapping[str, str]) -> None:
    """Commit the whole JSONL record or leave the previous boundary untouched."""
    row = _load(data)
    boundary = report.boundary + 1
    if _text(row.get("type")) == "event_msg":
        event = _object(row.get("payload"))
        kind = _text(event.get("type"))
        if kind == "turn_aborted":
            report.interrupted_turns.append(_optional(event.get("turn_id")))
        if kind in {"patch_apply_end", "item_completed"}:
            edits = _completion(event, row.get("ordinal"), boundary, providers)
            if (not edits or edits[0].outcome is Outcome.UNKNOWN) and (
                kind == "patch_apply_end" or _object(event["item"])["type"] == "FileChange"
            ):
                report.incomplete_patches.append(boundary)
            report.edits.extend(edits)
    report.boundary = boundary


def _file(source: Coordinate, raw: object, cwd: str | None) -> Edit:
    file = _object(raw)
    added = file.get("added")
    removed = file.get("removed")
    net = None if added is None and removed is None else (_number(added), _number(removed))
    return Edit(
        source,
        _text(file.get("path")),
        _optional(file.get("renamedTo")),
        None,
        Outcome.UNKNOWN,
        net,
        cwd,
    )


def page(data: bytes, report: Report, providers: Mapping[str, str]) -> str | None:
    """Project one complete metadata result, returning only its continuation."""
    row = _load(data)
    boundary = report.boundary + 1
    cursor = _optional(row["nextCursor"])
    gaps = [_text(turn) for turn in _array(row["unavailableTurnIds"])]
    edits: list[Edit] = []
    for raw in _array(row["data"]):
        entry = _object(raw)
        record = _object(entry.get("record"))
        if _text(record.get("type")) == "fileEdits":
            turn = _text(entry["turnId"])
            coord = Coordinate(
                Basis.METADATA,
                boundary,
                providers.get(turn),
                turn,
                _text(entry["sourceItemId"]),
                _number(entry["firstSeenOrdinal"]),
                None,
            )
            cwd = _optional(record.get("cwd"))
            files = _array(record["files"])
            if not files:
                raise ValueError
            edits.extend(_file(coord, file, cwd) for file in files)
    report.edits.extend(edits)
    report.unavailable_turns.extend(gaps)
    report.boundary = boundary
    return cursor


def session_id(data: bytes) -> str:
    """Validate the identity of a selected rollout's first record."""
    row = _load(data)
    if row.get("type") != "session_meta":
        raise ValueError
    return _text(_object(row["payload"])["id"])

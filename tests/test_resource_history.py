# Copyright (c) 2026
"""History observations against disposable independent file states and producer shapes."""

from __future__ import annotations

import json
import os
from compression import zstd
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pytest

from codex_session_gc.resources.history import (
    Basis,
    Coverage,
    Limits,
    Metadata,
    Operation,
    Outcome,
    PathChange,
    Selection,
    read_metadata,
    read_rollout,
)

_BUDGET = Limits(2_000_000, 2_000_000)
_PRIVATE = "DISTINCT_PRIVATE_BODY"


def _check(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, got {actual!r}")


def _active() -> bool:
    return False


def _event(**payload: object) -> bytes:
    return json.dumps({"ordinal": 16, "type": "event_msg", "payload": payload}).encode() + b"\n"


def _item(status: str | None = "completed") -> bytes:
    return _event(
        type="item_completed",
        thread_id="provider",
        turn_id="turn",
        item={
            "type": "FileChange",
            "id": "rename",
            "status": status,
            "stdout": _PRIVATE,
            "changes": {
                "/work/a": {"type": "update", "move_path": "/work/b", "unified_diff": _PRIVATE}
            },
        },
    )


def _legacy(status: str, *, success: bool = False) -> bytes:
    return _event(
        type="patch_apply_end",
        turn_id="turn",
        call_id="partial",
        status=status,
        success=success,
        changes={name: {"type": "add", "content": _PRIVATE} for name in ("first", "blocked/next")},
    )


def _result(cursor: str | None, *counts: int | None) -> bytes:
    return json.dumps(
        {
            "nextCursor": cursor,
            "unavailableTurnIds": [] if counts else ["missing"],
            "data": [
                {
                    "turnId": "turn",
                    "sourceItemId": "rename",
                    "firstSeenOrdinal": 16,
                    "record": {
                        "type": "fileEdits",
                        "cwd": None,
                        "files": [
                            {
                                "path": "/work/a",
                                "renamedTo": "/work/b",
                                "added": count,
                                "removed": count,
                            }
                        ],
                    },
                }
                for count in counts
            ],
        }
    ).encode()


class HistoryTest(TestCase):
    """Bounded reads, ordered provenance, gaps and independent effects."""

    def setUp(self) -> None:
        """Use only private test storage."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "archived.jsonl"

    def select(self, data: bytes) -> Selection:
        """Select an explicit input without inferring legacy actors from its location."""
        self.path.write_bytes(data)
        return Selection.observe(self.path, {})

    def test_producer(self) -> None:
        """Ignore argument-free calls, responses, commands and unrelated messages."""
        generic = _event(
            type="item_completed",
            item={"type": "CommandExecution", "status": "failed", "command": _PRIVATE},
        )
        ignored = _event(type="tool_call", name="apply_patch") + _event(
            type="user_message", message=_PRIVATE
        )
        data = (
            generic
            + ignored
            + _item()
            + _item("declined")
            + _item(None)
            + _event(type="turn_aborted", turn_id="other")
        )
        report = read_rollout(self.select(data), _BUDGET, _active)
        _check(report.coverage, Coverage.COMPLETE)
        _check(report.interrupted_turns, ["other"])
        _check(report.incomplete_patches, [6])
        _check(_PRIVATE in repr(report), expected=False)
        first, declined, unknown = report.edits
        _check(first.join_candidate, None)
        _check(first.source.recorded_thread, "provider")
        _check(first.operation, Operation.UPDATE)
        _check(first.absolute_endpoints, expected=True)
        _check(declined.outcome, Outcome.DECLINED)
        _check(unknown.outcome, Outcome.UNKNOWN)

    def test_partial(self) -> None:
        """An independently witnessed partial operation survives an overall failure."""
        first = self.root / "first"
        blocked = self.root / "blocked"
        blocked.touch()
        _check(first.exists(), expected=False)
        first.write_text("result")
        with pytest.raises(NotADirectoryError):
            (blocked / "next").touch()
        _check(first.read_text(), "result")
        source = self.select(_legacy("failed") + _legacy("completed"))
        _check(read_rollout(source, _BUDGET, _active).edits[0].source.actor, None)
        inherited = Selection.observe(self.path, {"turn": "original"})
        report = read_rollout(inherited, _BUDGET, _active)
        _check(report.edits[0].source.actor, "original")
        _check(report.edits[0].source.basis, Basis.LEGACY)
        _check(report.edits[0].absolute_endpoints, expected=False)
        _check([e.outcome for e in report.edits], [Outcome.FAILED] * 2 + [Outcome.UNKNOWN] * 2)
        _check(_PRIVATE in repr(report), expected=False)

    def test_declined_with_effect(self) -> None:
        """A declined patch can leave its first file behind in both history modes."""
        first = self.root / "partial.txt"
        blocked = self.root / "renamed.txt"
        blocked.touch()
        _check(first.exists(), expected=False)
        first.write_text("first")
        with pytest.raises(NotADirectoryError):
            (blocked / "blocked.txt").touch()
        _check(first.read_text(), "first")
        changes = {
            str(p): {"type": "add", "content": _PRIVATE} for p in [first, blocked / "blocked.txt"]
        }
        legacy = _event(
            type="patch_apply_end",
            turn_id="turn",
            call_id="partial",
            status="declined",
            success=False,
            changes=changes,
        )
        paginated = _event(
            type="item_completed",
            thread_id="provider",
            turn_id="turn",
            item={"type": "FileChange", "id": "partial", "changes": changes, "status": "declined"},
        )
        for event in (legacy, paginated):
            self.path.write_bytes(event)
            source = Selection.observe(self.path, {"turn": "provider"})
            witness = PathChange(
                source.generation, "provider", "turn", "partial", str(first), Operation.ADD
            )
            report = read_rollout(source, _BUDGET, _active)
            _check([e.outcome for e in report.edits], [Outcome.DECLINED] * 2)
            _check(witness.matching_attempts(report), (report.edits[0],))
            opposite = replace(witness, operation=Operation.DELETE)
            _check(opposite.matching_attempts(report), ())
            _check(opposite.compare(report).conflicts, (report.edits[0],))
            report.edits.append(replace(report.edits[0], operation=Operation.DELETE))
            _check(witness.matching_attempts(report), ())
            _check(witness.compare(report).compatible, (report.edits[0],))
            _check(witness.matching_attempts(read_rollout(None, _BUDGET, _active)), ())

    def test_metadata(self) -> None:
        """Follow an empty continuation and retain duplicates and nullable counts."""
        pages = {None: _result("more"), "more": _result("last", None, 0), "last": _result(None, 1)}
        metadata = Metadata(
            "revision", {"turn": "provider"}, lambda cursor, _limit: ("revision", pages[cursor])
        )
        report = read_metadata(metadata, _BUDGET, _active)
        _check(report.boundary, len(pages))
        _check(report.physical, sum(map(len, pages.values())))
        _check(report.unavailable_turns, ["missing"])
        _check([e.net for e in report.edits], [None, (0, 0), (1, 1)])
        self.path.write_bytes(_item())
        source = Selection.observe(self.path, {"turn": "provider"})
        completion = read_rollout(source, _BUDGET, _active).edits[0]
        _check(completion.join_candidate, ("provider", "turn", "rename", 16, "/work/a", "/work/b"))
        _check({e.join_candidate for e in report.edits}, {completion.join_candidate})
        _check(report.edits[0].preceding_cwd, None)

    def test_page_stops(self) -> None:
        """Bound iteration even if the producer does not terminate."""
        repeat = Metadata("r", {}, lambda *_: ("r", _result("next")))
        changed = Metadata("r", {}, lambda *_: ("s", _result(None, 0)))
        broken = Metadata("r", {}, lambda *_: ("r", b'{"data":[]}'))
        _check(read_metadata(repeat, _BUDGET, _active).coverage, Coverage.REPEATED_CURSOR)
        _check(
            read_metadata(repeat, Limits(500, 500, pages=1), _active).coverage, Coverage.PAGE_LIMIT
        )
        _check(read_metadata(changed, _BUDGET, _active).coverage, Coverage.CHANGED)
        _check(read_metadata(broken, _BUDGET, _active).coverage, Coverage.MALFORMED)
        _check(read_metadata(None, _BUDGET, _active).coverage, Coverage.DENIED)

    def test_storage(self) -> None:
        """Separate encoded and decoded costs across concatenated frames."""
        self.path = self.path.with_suffix(".jsonl.zst")
        raw = _item() * 400
        data = zstd.compress(raw) + zstd.compress(_item())
        source = self.select(data)
        size = len(raw) + len(_item())
        report = read_rollout(source, Limits(len(data), size), _active)
        _check(report.coverage, Coverage.COMPLETE)
        _check((report.physical, report.decoded), (len(data), size))
        _check(len(report.edits), 401)
        short = read_rollout(source, Limits(len(data), len(_item())), _active)
        _check(short.coverage, Coverage.DECODED_LIMIT)
        _check(short.boundary, 1)
        _check(short.decoded, len(_item()))
        _check(read_rollout(self.select(data[:-1]), _BUDGET, _active).coverage, Coverage.TRUNCATED)

    def test_stops(self) -> None:
        """Expose exact prefix on malformed, truncated, denied and changed inputs."""
        for data, expected in [
            (b"{", Coverage.TRUNCATED),
            (b'{"type":"x","type":"y"}\n', Coverage.MALFORMED),
            (b"[]\n", Coverage.MALFORMED),
        ]:
            report = read_rollout(self.select(_item() + data), _BUDGET, _active)
            _check(report.boundary, 1)
            _check(report.coverage, expected)
        source = self.select(_item())
        _check(read_rollout(None, _BUDGET, _active).coverage, Coverage.DENIED)
        _check(read_rollout(source, Limits(1, 500), _active).coverage, Coverage.PHYSICAL_LIMIT)
        _check(read_rollout(source, Limits(500, 500, 1), _active).coverage, Coverage.RECORD_LIMIT)
        self.path.write_bytes(b"")
        _check(read_rollout(source, _BUDGET, _active).coverage, Coverage.CHANGED)
        self.path.unlink()
        _check(read_rollout(source, _BUDGET, _active).coverage, Coverage.UNAVAILABLE)
        self.path = self.path.with_suffix(".zip")
        _check(read_rollout(self.select(b""), _BUDGET, _active).coverage, Coverage.UNSUPPORTED)

    def test_cancellation(self) -> None:
        """Cancellation between records closes the descriptor despite read-ahead."""
        source = self.select(_item() * 2)
        checks = iter([False, False, False, True])
        with patch("os.close", wraps=os.close) as close:
            report = read_rollout(source, _BUDGET, checks.__next__)
            close.assert_called_once()
        _check(report.coverage, Coverage.CANCELLED)
        _check(report.boundary, 1)
        _check(report.physical, self.path.stat().st_size)

    def test_failed_read(self) -> None:
        """Keep bytes at risk on failed input calls and discard exception details."""
        source = self.select(_item() * 2)
        with patch("os.read", side_effect=[_item(), OSError(_PRIVATE)]):
            report = read_rollout(source, _BUDGET, _active)
        _check(report.physical, len(_item()))
        _check(report.failed_allowance, len(_item()))
        _check(report.boundary, 1)
        _check(report.coverage, Coverage.UNAVAILABLE)
        _check(_PRIVATE in repr(report), expected=False)

    def test_page_cancellation_and_failure(self) -> None:
        """Retain only prior pages when transport fails or cancellation arrives."""
        page = _result("next", None)

        def fetch(cursor: str | None, _limit: int) -> tuple[str, bytes]:
            if cursor:
                raise OSError(_PRIVATE)
            return "r", page

        source = Metadata("r", {"turn": "provider"}, fetch)
        report = read_metadata(source, _BUDGET, _active)
        _check(report.coverage, Coverage.UNAVAILABLE)
        _check(report.boundary, 1)
        _check(report.physical, len(page))
        _check(report.failed_allowance, _BUDGET.record)
        _check(_PRIVATE in repr(report), expected=False)
        checks = iter([False, False, True])
        cancelled = read_metadata(source, _BUDGET, checks.__next__)
        _check(cancelled.coverage, Coverage.CANCELLED)
        _check(cancelled.boundary, 1)

    def test_migrated_copy(self) -> None:
        """Migration rewrites recorded IDs to the destination even on copied items."""
        source = self.select(_item().replace(b"provider", b"child"))
        copied = read_rollout(source, _BUDGET, _active).edits[0]
        _check(copied.source.recorded_thread, "child")
        _check(copied.source.actor, None)
        _check(copied.join_candidate, None)
        verified = replace(source, providers={"turn": "parent"})
        original = read_rollout(verified, _BUDGET, _active).edits[0]
        _check(original.source.actor, "parent")
        _check(original.source.recorded_thread, "child")
        metadata = Metadata("revision", {}, lambda *_: ("revision", _result(None, 0)))
        unattributed = read_metadata(metadata, _BUDGET, _active).edits[0]
        _check(unattributed.join_candidate, None)
        known = replace(metadata, providers={"turn": "parent"})
        _check(
            read_metadata(known, _BUDGET, _active).edits[0].join_candidate, original.join_candidate
        )

    def test_rename_endpoint_effects(self) -> None:
        """A move writes or overwrites the target and removes the old file separately."""
        source = replace(self.select(_item()), providers={"turn": "owner"})
        report = read_rollout(source, _BUDGET, _active)
        old = PathChange(report.generation, "owner", "turn", "rename", "/work/a", Operation.DELETE)
        new = replace(old, path="/work/b", operation=Operation.ADD)
        for effect in (old, new, replace(new, operation=Operation.UPDATE)):
            _check(effect.matching_attempts(report), tuple(report.edits))
        for conflict in (
            replace(old, operation=Operation.ADD),
            replace(new, operation=Operation.DELETE),
        ):
            _check(conflict.matching_attempts(report), ())
            _check(conflict.compare(report).conflicts, tuple(report.edits))
        _check(replace(old, actor="provider").matching_attempts(report), ())

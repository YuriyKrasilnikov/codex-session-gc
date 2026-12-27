# Copyright (c) 2026
"""Import and restart selected histories against a disposable physical registry."""

from __future__ import annotations

import json
from compression import zstd
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from unittest import TestCase
from unittest.mock import patch

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.history import Coverage
from codex_session_gc.resources.ingestion import request
from codex_session_gc.resources.inventory.interface import request as scan
from codex_session_gc.resources.query import request as query
from codex_session_gc.resources.registry import Registry, version_id
from codex_session_gc.sqlite_engine import DatabaseError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.sqlite_engine import Connection

_HEADER = b'{"type":"session_meta","payload":{"id":"selected"}}\n'
_PRIVATE = "never retain this description"


def _item(call: str) -> bytes:
    item = {
        "type": "FileChange",
        "id": call,
        "status": "completed",
        "changes": {"output": {"type": "add", "content": _PRIVATE}},
    }
    return (
        json.dumps(
            {
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "thread_id": "copied",
                    "turn_id": "turn",
                    "item": item,
                },
            }
        ).encode()
        + b"\n"
    )


def _check(value: object, expected: object) -> None:
    if value != expected:
        pytest.fail(f"Expected {expected!r}, got {value!r}")


class ImportTest(TestCase):
    """Separate history authorization, ingestion progress and retained provenance."""

    def setUp(self) -> None:
        """Create an isolated registry and distinct authorized source root."""
        root = Path(self.enterContext(TemporaryDirectory()))
        work = root / "work"
        work.mkdir()
        service = root / "service"
        service.mkdir()
        self.registry = Registry.create(service / "registry", ())
        self.path = work / "rollout.jsonl"
        self.grant = Grant(
            "user", "project", "", frozenset(Right), (work,), frozenset({"selected"})
        )
        self.actor = self.registry.provision(self.grant)
        self.path.write_bytes(_HEADER + _item("first"))

    def ingest(self, **params: object) -> dict[str, object]:
        """Use the public dispatcher after opening a fresh registry connection."""
        return request(
            Registry(self.registry.path),
            self.actor,
            "history_import",
            {"session": "selected", "path": str(self.path), **params},
        )

    def snapshot(self, **params: object) -> dict[str, object]:
        """Read committed observations using a separate client."""
        return request(
            Registry(self.registry.path),
            self.actor,
            "history_snapshot",
            {"session": "selected", **params},
        )

    def test_restart(self) -> None:
        """Commit only whole records and distinguish the same call in a later event."""
        first = self.path.read_bytes()
        self.path.write_bytes(first + _item("first")[:-2])
        partial = self.ingest()
        _check(partial["position"], len(first))
        _check(partial["coverage"], Coverage.TRUNCATED)
        self.path.write_bytes(first + _item("first"))
        resumed = self.ingest()
        _check(resumed["parsed"], 1)
        _check(resumed["boundary"], 3)
        _check(self.ingest()["physical"], 0)
        self.path.unlink()
        _check(self.ingest()["coverage"], Coverage.UNAVAILABLE)
        snapshot = self.snapshot(limit=1)
        _check(snapshot["after"], 1)
        _check(self.snapshot(after=1)["after"], None)
        _check(_PRIVATE in repr(snapshot), expected=False)
        _check(_PRIVATE.encode() in self.registry.path.read_bytes(), expected=False)
        with patch("os.read", side_effect=AssertionError):
            _check(self.snapshot()["boundary"], 3)

    def test_reused_path_does_not_transfer_creator(self) -> None:
        """Separate historical mentions, registration and current replacement."""
        output = self.path.parent / "output"
        output.write_text("old")
        old = version_id(output.stat())
        declaration = {
            "group": "build",
            "task": "job",
            "producer": "tool",
            "purpose": "result",
            "items": [{"path": str(output)}],
        }
        self.registry.request(self.actor, "register", {"request_key": "old", **declaration})
        self.registry.request(
            self.actor,
            "decide",
            {
                "request_key": "author",
                "decision": "fact",
                "version_id": old,
                "kind": "creation",
                "source": "claim",
                "participant": "writer",
            },
        )
        item = _item("first").replace(b'"output"', json.dumps(str(output)).encode())
        self.path.write_bytes(_HEADER + item + b'{"type":')
        _check(self.ingest()["coverage"], Coverage.TRUNCATED)
        history = self.snapshot()
        events = history["events"]
        if not isinstance(events, list) or len(events) != 1:
            raise AssertionError(history)
        event = events[0]
        _check(event["path"], str(output))
        _check(event["actor"], None)
        _check(event["ambiguous"], 1)
        _check("version_id" in event, expected=False)
        _check(history["attribution"], "unverified")
        _check(history["coverage"], Coverage.TRUNCATED)
        replacement = output.with_name("replacement")
        replacement.write_text("new")
        replacement.replace(output)
        new = version_id(output.stat())
        if old == new:
            raise AssertionError
        current = scan(self.registry, self.actor, "scan", {"paths": [str(output)]})
        current_items = current["items"]
        if not isinstance(current_items, list):
            raise TypeError(current)
        _check(current_items[0]["version_id"], new)
        self.registry.request(self.actor, "register", {"request_key": "new", **declaration})
        authors = query(self.registry, self.actor, "query", {"filters": {"creator": "writer"}})
        rows = authors["items"]
        if not isinstance(rows, list):
            raise TypeError(authors)
        _check([row["version_id"] for row in rows], [old])
        all_versions = query(self.registry, self.actor, "query", {"filters": {"path": str(output)}})
        rows = all_versions["items"]
        if not isinstance(rows, list):
            raise TypeError(all_versions)
        _check({row["version_id"] for row in rows}, {old, new})

    def test_limits(self) -> None:
        """Bound physical and decompressed data independently."""
        original = self.path.read_bytes()
        _check(self.ingest(physical=len(_HEADER))["coverage"], Coverage.PHYSICAL_LIMIT)
        _check(self.ingest()["physical"], len(original) - len(_HEADER))
        self.path = self.path.with_suffix(".jsonl.zst")
        self.path.write_bytes(zstd.compress(original + _item("later")))
        _check(self.ingest(decoded=len(original))["coverage"], Coverage.REPLAY_LIMIT)
        _check(self.ingest()["parsed"], 1)
        _check(self.ingest()["decoded"], 0)
        _check(self.snapshot(limit=2)["after"], None)

    def test_archive(self) -> None:
        """Prove byte-identical overlap across representations before skipping events."""
        self.ingest()
        self.path = self.path.rename(self.path.with_name("archived.jsonl"))
        _check(self.ingest()["parsed"], 0)
        raw = self.path.read_bytes()
        self.path = self.path.with_suffix(".jsonl.zst")
        self.path.write_bytes(zstd.compress(raw))
        _check(self.ingest()["parsed"], 0)
        _check(self.snapshot(limit=1)["after"], None)
        _check(self.snapshot(ranges_after=0, limit=2)["ranges_after"], 2)
        self.path.write_bytes(zstd.compress(_HEADER))
        _check(self.ingest()["coverage"], Coverage.CHANGED)
        _check(self.ingest()["boundary"], 1)
        self.path.write_bytes(zstd.compress(_HEADER + _item("new")))
        _check(self.ingest()["parsed"], 1)
        _check(self.snapshot(limit=1)["after"], 1)

    def test_replacement(self) -> None:
        """Equal lengths do not establish continuity after a replacement."""
        self.ingest()
        alternate = self.path.with_name("replacement")
        alternate.write_bytes(_HEADER + _item("other"))
        alternate.replace(self.path)
        _check(self.ingest()["coverage"], Coverage.CHANGED)
        _check(self.ingest()["parsed"], 2)
        _check(self.snapshot(limit=1)["after"], 1)
        self.path = self.path.rename(self.path.with_suffix(".zip"))
        _check(self.ingest()["coverage"], Coverage.UNSUPPORTED)

    def test_access(self) -> None:
        """Use separate grants and reject a mismatched first record."""
        self.path.write_bytes(_HEADER.replace(b"selected", b"other") + _item("first"))
        with pytest.raises(AccessDeniedError):
            self.ingest()
        _check(self.snapshot()["events"], [])
        with pytest.raises(AccessDeniedError):
            self.ingest(path=str(self.registry.path))
        self.actor = self.registry.provision(replace(self.grant, rights=frozenset({Right.OBSERVE})))
        with pytest.raises(AccessDeniedError):
            self.snapshot()

    def test_atomic_restart(self) -> None:
        """An aborted checkpoint cannot commit its corresponding observations."""
        self.ingest()
        self.path.write_bytes(self.path.read_bytes() + _item("later"))
        with self.registry.transaction() as db:
            db.execute("""CREATE TRIGGER abort_range BEFORE INSERT ON history_ranges
            BEGIN SELECT RAISE(ABORT,'storage unavailable'); END""")
        with pytest.raises(DatabaseError):
            self.ingest()
        _check(self.snapshot()["boundary"], 2)
        _check(self.snapshot()["running"], expected=False)
        _check(self.snapshot(limit=1)["after"], None)
        with self.registry.transaction() as db:
            db.execute("DROP TRIGGER abort_range")
        _check(self.ingest()["boundary"], 3)
        _check(self.snapshot(limit=1)["after"], 1)

    def test_cancel(self) -> None:
        """Other clients can read the prior snapshot and cancel an active batch."""
        self.ingest()
        self.path.write_bytes(self.path.read_bytes() + _item("later"))

        def stop() -> bool:
            _check(self.snapshot()["running"], expected=True)
            request(self.registry, self.actor, "history_cancel", {"session": "selected"})
            return True

        with patch("codex_session_gc.resources.ingestion._batch.Batch.cancelled", side_effect=stop):
            _check(self.ingest()["coverage"], Coverage.CANCELLED)
        _check(self.snapshot()["boundary"], 2)
        _check(self.ingest()["boundary"], 3)

    def test_storage_capacity(self) -> None:
        """SQLite page exhaustion rolls back events before publication of their range."""
        self.ingest()
        self.path.write_bytes(self.path.read_bytes() + _item("large" * 2000))
        original = self.registry.transaction

        @contextmanager
        def limited() -> Iterator[Connection]:
            with original() as db:
                db.execute("PRAGMA max_page_count=1")
                yield db

        with (
            patch.object(self.registry, "transaction", limited),
            pytest.raises(DatabaseError, match="full"),
        ):
            request(
                self.registry,
                self.actor,
                "history_import",
                {"session": "selected", "path": str(self.path)},
            )
        _check(self.snapshot()["boundary"], 2)
        _check(self.snapshot()["running"], expected=False)
        _check(self.snapshot(limit=1)["after"], None)
        _check(self.ingest()["boundary"], 3)

    def test_bounded_append(self) -> None:
        """A changed plain generation can recheck a prefix larger than one call."""
        record = _item("first")
        self.path.write_bytes(_HEADER + record * 4)
        self.ingest()
        self.path.write_bytes(_HEADER + record * 5)
        size = len(record) + len(_HEADER)
        positions = []
        for _ in range(3):
            step = self.ingest(physical=size, decoded=size)
            _check(step["coverage"], Coverage.VERIFYING)
            _check(step["boundary"], 5)
            _check(step["parsed"], 0)
            positions.append(step["verified_position"])
        _check(positions, [len(_HEADER) + len(record) * i for i in range(1, 4)])
        _check(self.ingest(physical=size, decoded=size)["boundary"], 5)
        final = self.ingest(physical=size, decoded=size)
        _check(final["coverage"], Coverage.COMPLETE)
        _check(final["parsed"], 1)
        _check(final["boundary"], 6)

    def test_replay_limit(self) -> None:
        """An insufficient Zstd budget gives actionable coverage without losing progress."""
        raw = self.path.read_bytes()
        self.path = self.path.with_suffix(".jsonl.zst")
        self.path.write_bytes(zstd.compress(raw + _item("later")))
        _check(self.ingest(decoded=len(raw))["boundary"], 2)
        for _ in range(2):
            step = self.ingest(decoded=len(raw))
            _check(step["coverage"], Coverage.REPLAY_LIMIT)
            _check(step["boundary"], 2)
            _check(step["recovery"], "increase_budget_or_select_plain")
        _check(self.ingest()["boundary"], 3)

    def test_record_budget(self) -> None:
        """A batch that cannot consume a single new line must say so."""
        _check(self.ingest(physical=1)["coverage"], Coverage.RECORD_BUDGET)
        _check(self.ingest()["boundary"], 2)

    def test_protected(self) -> None:
        """A selected service rollout grants no access to arbitrary sibling files."""
        home = self.path.parent
        registry = Registry.create(self.registry.path.with_name("second"), (home,))
        session = "019abcde-1234-7412-8012-123456789abc"
        actor = registry.provision(replace(self.grant, sessions=frozenset({session})))
        path = (
            home
            / "sessions"
            / "2026"
            / "12"
            / "14"
            / f"rollout-2026-12-14T06-30-00-{session}.jsonl"
        )
        path.parent.mkdir(parents=True)
        raw = _HEADER.replace(b"selected", session.encode()) + _item("first")
        path.write_bytes(raw)

        def ingest(target: Path) -> object:
            return request(
                registry, actor, "history_import", {"session": session, "path": str(target)}
            )["coverage"]

        _check(ingest(path), Coverage.COMPLETE)
        manifest: dict[str, object] = {
            "request_key": "protected",
            "group": "test",
            "task": "test",
            "purpose": "test",
            "producer": "test",
            "items": [{"path": str(path)}],
        }
        _check(registry.request(actor, "register", manifest)["accepted"], [])
        for other in (
            home / path.name,
            path.parent / "sibling.jsonl",
            home / "logs.jsonl",
            home / "state.sqlite",
        ):
            other.write_bytes(raw)
            with pytest.raises(AccessDeniedError):
                ingest(other)
        archived = home / "archived_sessions" / (path.name + ".zst")
        archived.parent.mkdir()
        archived.write_bytes(zstd.compress(raw))
        _check(ingest(archived), Coverage.COMPLETE)
        archived.write_bytes(zstd.compress(_HEADER))
        with pytest.raises(AccessDeniedError):
            ingest(archived)

    def test_retained_gap(self) -> None:
        """A complete replacement cannot erase the first generation's interrupted turn."""
        self.path.write_bytes(
            self.path.read_bytes()
            + b'{"type":"event_msg","payload":{"type":"turn_aborted","turn_id":"cancel"}}\n'
        )
        initial = self.ingest()
        _check(initial["gaps"], 1)
        _check(self.ingest()["revision"], initial["revision"])
        self.path.write_bytes(_HEADER + _item("second"))
        _check(self.ingest()["coverage"], Coverage.CHANGED)
        _check(self.ingest()["coverage"], Coverage.COMPLETE)
        snapshot = self.snapshot(ranges_after=0)
        _check(snapshot["prior_incomplete"], expected=True)
        _check(snapshot["attribution"], "unverified")
        ranges = snapshot["ranges"]
        if not isinstance(ranges, list):
            pytest.fail("Missing range records")
        _check([row["gaps"] for row in ranges], [1, 0, 0])
        _check(ranges[0]["generation"], initial["generation"])

    def test_endpoint_visibility(self) -> None:
        """Exclude foreign paths, crossing renames, service targets and aliases."""
        work = self.path.parent
        outside = work.parent / "hidden-marker"
        outside.touch()
        alias = work / "aliased-marker"
        alias.symlink_to(outside)
        link = work / "hardlink-marker"
        link.hardlink_to(outside)
        authorized = work / "visible"
        data = json.loads(_item("edit"))
        data["payload"]["item"]["changes"] = {
            str(authorized): {"type": "add"},
            str(outside): {"type": "add"},
            str(alias): {"type": "add"},
            str(link): {"type": "add"},
            str(work / "crossing-marker"): {"type": "update", "move_path": str(outside)},
        }
        self.path.write_bytes(_HEADER + json.dumps(data).encode() + b"\n")
        self.ingest()
        snapshot = self.snapshot()
        _check("marker" in repr(snapshot), expected=False)
        _check(b"marker" in self.registry.path.read_bytes(), expected=False)
        _check(str(authorized) in repr(snapshot), expected=True)
        authorized.symlink_to(outside)
        with pytest.raises(AccessDeniedError):
            self.snapshot()

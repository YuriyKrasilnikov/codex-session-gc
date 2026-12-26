# Copyright (c) 2026
"""Independent output and history evidence for a disposable native cleanup."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.resources.access import Grant, Right
from codex_session_gc.resources.registry import Registry
from tests.mcp_native_fixture import CHILD, STAMP

if TYPE_CHECKING:
    from pathlib import Path

_MARKERS = ("private-prompt-729", "private-patch-483", "private-response-371")
_ACTOR = "reviewer"


def check_private(value: object) -> None:
    """Only projected coordinates and public declarations may leave this fixture."""
    if any(marker in repr(value) for marker in _MARKERS):
        pytest.fail("A private history body crossed the review boundary")


def _history(home: Path, original: Path, output: Path) -> Path:
    directory = home / "sessions" / "2026" / "06" / "01"
    directory.mkdir(parents=True)
    path = original.rename(directory / original.name)
    with closing(sqlite3.connect(home / "state_5.sqlite")) as db:
        db.execute("UPDATE threads SET rollout_path=? WHERE id=?", (str(path), CHILD))
        db.commit()
    body = path.read_text().replace("synthetic history", _MARKERS[0])
    patch = {
        "type": "patch_apply_end",
        "turn_id": "isolated",
        "call_id": "made",
        "changes": {str(output): {"type": "add", "content": _MARKERS[1]}},
        "stdout": _MARKERS[2],
        "stderr": "",
        "success": True,
        "status": "completed",
    }
    interrupted = {"type": "turn_aborted", "turn_id": "unresolved", "reason": "interrupted"}
    for i, event in enumerate((patch, interrupted), start=2):
        body += (
            json.dumps({"timestamp": STAMP, "ordinal": i, "type": "event_msg", "payload": event})
            + "\n"
        )
    path.write_text(body)
    return path


def _single(rows: object) -> dict[str, object]:
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        pytest.fail("Expected one visible record")
    return dict(rows[0])


@dataclass(frozen=True)
class Evidence:
    """Observations made independently before removal and checked again afterwards."""

    registry: Path
    history: Path
    output: Path
    version: str
    identity: tuple[int, int, int, int]
    snapshot: dict[str, object]

    def verify(self) -> None:
        """Reopen durable state without reconstructing anything from the selected body."""
        registry = Registry(self.registry)
        client = ResourceClient(registry, registry.launch(_ACTOR))
        snapshot = client.request("history_snapshot", {"session": CHILD})
        item = client.request("lookup", {"version_id": self.version})
        check_private((snapshot, item))
        if snapshot != self.snapshot or snapshot["gaps"] != 1:
            pytest.fail("History links or incomplete coverage changed")
        edit = _single(snapshot["events"])
        if (edit["path"], edit["item"], edit["turn"], edit["actor"]) != (
            str(self.output),
            "made",
            "isolated",
            None,
        ):
            pytest.fail("Reported change missing or reattributed")
        claim = _single(item["items"])
        if (claim["session"], claim["call"], claim["participant"]) != (CHILD, "made", "builder"):
            pytest.fail("Missing manifest association")
        if (
            self.output.read_bytes() != b"disposable output"
            or _identity(self.output) != self.identity
        ):
            pytest.fail("The independently registered output changed")
        for path in self.registry.parent.iterdir():
            if path.is_file():
                check_private(path.read_bytes())


def _identity(path: Path) -> tuple[int, int, int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def stage(home: Path, original: Path) -> Evidence:
    """Register an observed file and import the selected child before a failed read."""
    work = home.parent / "work"
    work.mkdir()
    output = work / "output"
    output.write_bytes(b"disposable output")
    identity = _identity(output)
    history = _history(home, original, output)
    storage = home.parent / "registry"
    storage.mkdir()
    registry = Registry.create(storage / "index", (home,))
    grant = Grant(
        _ACTOR,
        "review",
        "",
        frozenset({Right.OBSERVE, Right.REGISTER, Right.READ_HISTORY}),
        (work, home),
        frozenset({CHILD}),
    )
    client = ResourceClient(registry, registry.provision(grant))
    receipt = client.request(
        "register",
        {
            "request_key": "declare",
            "group": "build",
            "producer": "builder",
            "task": "assemble",
            "purpose": "fixture output",
            "items": [
                {"path": str(output), "session": CHILD, "call": "made", "participant": "builder"}
            ],
        },
    )
    version = str(_single(receipt["accepted"])["version_id"])
    imported = client.request("history_import", {"session": CHILD, "path": str(history)})
    if imported["coverage"] != "complete":
        pytest.fail("The authorized child history was not read")
    missing = client.request(
        "history_import", {"session": CHILD, "path": str(work / "missing.jsonl")}
    )
    check_private((receipt, imported, missing))
    if missing["coverage"] != "unavailable":
        pytest.fail("A missing source did not report incomplete coverage")
    snapshot = client.request("history_snapshot", {"session": CHILD})
    evidence = Evidence(registry.path, history, output, version, identity, snapshot)
    evidence.verify()
    return evidence

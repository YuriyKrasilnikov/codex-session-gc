# Copyright (c) 2026
"""Concurrent import and purpose erasure against one on-disk registry."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.resources.access import Grant, Right
from codex_session_gc.resources.ingestion import request as history
from codex_session_gc.resources.ingestion._batch import Batch
from codex_session_gc.resources.maintenance import request
from codex_session_gc.resources.registry import Registry, version_id

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.history import Limits, Report

_HEADER = b'{"type":"session_meta","payload":{"id":"selected"}}\n'
_CHANGE = (
    b'{"type":"event_msg","payload":{"type":"item_completed","thread_id":"selected",'
    b'"turn_id":"turn","item":{"type":"FileChange","id":"first","status":"completed",'
    b'"changes":{"output":{"type":"add","content":"temporary-purpose-marker"}}}}}\n'
)


def _check(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, got {actual!r}")


def test_erase_during_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A committed import ticket, replay and later event survive a concurrent decision."""
    work = tmp_path / "work"
    work.mkdir()
    service = tmp_path / "service"
    service.mkdir()
    output = work / "output"
    output.touch()
    source = work / "selected.jsonl"
    source.write_bytes(_HEADER + _CHANGE)
    registry = Registry.create(service / "registry", ())
    context = registry.provision(
        Grant("user", "project", "", frozenset(Right), (work,), frozenset({"selected"}))
    )
    manifest: dict[str, object] = {
        "request_key": "initial",
        "group": "files",
        "producer": "tool",
        "task": "job",
        "purpose": "temporary-purpose-marker",
        "items": [{"path": str(output), "session": "selected"}],
    }
    receipt = registry.request(context, "register", manifest)
    scope: dict[str, object] = {"version_id": version_id(output.stat())}
    preview = request(registry, context, "maintenance_preview", scope)
    started = Event()
    resume = Event()
    run = Batch.run

    def paused(batch: Batch, limits: Limits) -> Report:
        started.set()
        if not resume.wait(timeout=10):
            pytest.fail("Import was never resumed")
        return run(batch, limits)

    def ingest() -> dict[str, object]:
        return history(
            Registry(registry.path),
            context,
            "history_import",
            {"session": "selected", "path": str(source)},
        )

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
        patch.setattr(Batch, "run", paused)
        future = pool.submit(ingest)
        try:
            _check(started.wait(timeout=10), expected=True)
            result = request(
                registry,
                context,
                "maintenance_apply",
                {**scope, "confirmation": preview["confirmation"], "decision": "erase_purpose"},
            )
            _check(result["removed"], 2)
        finally:
            resume.set()
        _check(future.result()["boundary"], 2)
    _check(source.read_bytes(), _HEADER + _CHANGE)
    _check(ingest()["parsed"], 0)
    _check(Registry(registry.path).request(context, "register", manifest), receipt)
    source.write_bytes(_HEADER + _CHANGE + _CHANGE)
    _check(ingest()["boundary"], 3)
    with registry.read() as db:
        _check(db.execute("SELECT count(DISTINCT event_id) FROM history_events").fetchall(), [(2,)])
    _check(request(registry, context, "maintenance_preview", scope)["stopped"], "nothing_eligible")
    for path in service.iterdir():
        if b"temporary-purpose-marker" in path.read_bytes():
            pytest.fail("Marker survived in the registry service directory")

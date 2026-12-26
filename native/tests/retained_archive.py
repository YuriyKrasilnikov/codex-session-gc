#!/usr/bin/env python3
# Copyright (c) 2026

"""Retained current publication under the native cleanup writer locks."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import time
from compression import zstd
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NotRequired, TypedDict

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "closed_work_batch", ROOT / "native/helper/tests/closed_work_batch.py"
)
if spec is None or spec.loader is None:
    message = "Missing closed-work dispatch harness"
    raise ImportError(message)
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)
semantic = batch.s


class _Scope(TypedDict):
    root_thread_id: str
    thread_ids: list[str]


class _Request(TypedDict):
    ownership_scope: _Scope
    deletion_scope: list[str]
    guard_paths: list[str]
    fixture_control: NotRequired[dict[str, str]]


type _Arguments = tuple[_Request, object, object, object]


def _require(condition: object, detail: object) -> None:
    if not condition:
        raise AssertionError(detail)


def _change(home: Path, query: str, *args: str) -> None:
    with semantic.sqlite_context(home / "state_5.sqlite") as database:
        database.execute(query, args)


def _replace_root(home: Path, request: _Request, child: str) -> tuple[str, Path]:
    """Use a native paginated revert with a distinct historical source segment."""
    created = batch.native("create-reverted", home)
    _require(created.returncode == 0, created.stderr)
    source = json.loads(created.stdout)
    root = source["id"]
    _require(root != source["rollout_id"], source)
    _change(
        home,
        "UPDATE thread_spawn_edges SET parent_thread_id=? WHERE child_thread_id=?",
        root,
        child,
    )
    members = sorted([root, child])
    request["ownership_scope"] = {"root_thread_id": root, "thread_ids": members}
    request["guard_paths"] = sorted(
        [
            str(home / ".tmp/rollout-maintenance.lock"),
            str(home / "thread-writer-locks/.coordination.lock"),
            *(str(home / "thread-writer-locks" / f"{key}.lock") for key in members),
        ]
    )
    return root, Path(source["path"])


def _move(path: Path, home: Path) -> Path:
    return path.rename(home / "archived_sessions" / path.name)


def _arrange(
    case: str, home: Path, path: Path, unrelated: dict[str, str], request: _Request
) -> None:
    root = request["ownership_scope"]["root_thread_id"]
    if case == "moved":
        _move(path, home)
    elif case == "archived":
        archived = _move(path, home)
        _change(
            home, "UPDATE threads SET rollout_path=?, archived=1 WHERE id=?", str(archived), root
        )
    elif case == "flag":
        _change(home, "UPDATE threads SET archived=1 WHERE id=?", root)
    elif case == "absent":
        path.unlink()
    elif case == "compressed":
        Path(str(path) + ".zst").write_bytes(zstd.compress(path.read_bytes()))
        path.unlink()
    elif case == "unrelated":
        _move(Path(unrelated["path"]), home)
    elif case in {"sibling", "absent-sibling"}:
        sibling = unrelated["id"]
        _change(home, "INSERT INTO thread_spawn_edges VALUES(?,?,'open')", root, sibling)
        members = request["ownership_scope"]["thread_ids"]
        members.append(sibling)
        members.sort()
        request["guard_paths"].append(str(home / "thread-writer-locks" / f"{sibling}.lock"))
        request["guard_paths"].sort()
        if case == "sibling":
            _move(Path(unrelated["path"]), home)
        else:
            _change(home, "DELETE FROM threads WHERE id=?", sibling)


def _during_dispatch(
    directory: Path, home: Path, path: Path, case: str, arguments: _Arguments
) -> tuple[dict[str, object], dict[str, object]]:
    request = arguments[0]
    point = "after_history_walk" if case == "after-walk" else "before_effects"
    request["fixture_control"] = {"point": point, "directory": str(directory), "action": "wait"}
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(
            semantic.dispatch, request, arguments[1], arguments[2], arguments[3]
        )
        try:
            deadline = time.monotonic() + 20
            while not (directory / "ready").exists():
                if pending.done():
                    raise AssertionError(pending.result())
                _require(time.monotonic() < deadline, point)
                time.sleep(0.01)
            if case == "competing":
                Path(str(path) + ".zst").write_bytes(zstd.compress(path.read_bytes()))
            elif case == "replaced":
                replacement = directory / "replacement"
                replacement.write_bytes(path.read_bytes())
                replacement.replace(path)
            else:
                _move(path, home)
            expected = semantic.history_snapshot(home)
        finally:
            (directory / "continue").touch()
        return pending.result(timeout=30), expected


def _run(case: str, *, reverted: bool, checkpoint: bool) -> None:
    with tempfile.TemporaryDirectory(prefix="retained-archive-") as temporary:
        directory = Path(temporary)
        manifest, unrelated, request, aid, uid, payload = batch.prepare(
            directory, history_version=11
        )
        home = directory / "home"
        child = manifest["target"]
        request["deletion_scope"] = [child]
        root, path = manifest["main"], Path(manifest["main_path"])
        if reverted:
            root, path = _replace_root(home, request, child)
        _arrange(case, home, path, unrelated, request)
        batch.refresh(request)
        before = semantic.sql_snapshot(request)
        expected = semantic.history_snapshot(home)
        arguments = request, aid, uid, payload
        if checkpoint:
            outcome, expected = _during_dispatch(directory, home, path, case, arguments)
        else:
            outcome = semantic.dispatch(*arguments)
        if case in {"published", "archived", "compressed", "unrelated", "absent-sibling"}:
            _require(outcome["status"] == "confirmed", (case, outcome))
            expected.pop(manifest["target_path"])
            with semantic.connection(home / "state_5.sqlite") as db:
                _require(
                    db.execute("SELECT id FROM threads WHERE id IN (?,?)", (root, child)).fetchall()
                    == [(root,)],
                    case,
                )
        else:
            _require(outcome["status"] == "refused", (case, outcome))
            _require(
                not outcome["removed_rollouts"] and not outcome["committed_databases"], outcome
            )
            _require(semantic.sql_snapshot(request) == before, case)
        _require(semantic.history_snapshot(home) == expected, case)
        result = {
            "case": case,
            "reverted": reverted,
            "status": outcome["status"],
            "detail": outcome["detail"],
        }
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    mode = os.environ.get("GC_NATIVE_ARCHIVE_MODE", "production")
    _require(mode in {"production", "fault-test"}, mode)
    for reverted in (False, True):
        cases = (
            ("after-walk", "before-effects", "competing", "replaced")
            if mode == "fault-test"
            else (
                "published",
                "archived",
                "compressed",
                "unrelated",
                "absent-sibling",
                "moved",
                "absent",
                "flag",
                "sibling",
            )
        )
        for case in cases:
            _run(case, reverted=reverted, checkpoint=mode == "fault-test")

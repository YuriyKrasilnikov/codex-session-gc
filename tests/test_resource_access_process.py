# Copyright (c) 2026

"""Cross-process access contract using disposable projects and grant state."""

from __future__ import annotations

import contextlib
import json
import multiprocessing
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.resources.access import (
    AccessContext,
    AccessDeniedError,
    AccessPolicy,
    Grant,
    Query,
    ReferenceKind,
    Right,
)

if TYPE_CHECKING:
    from multiprocessing.connection import Connection
    from multiprocessing.process import BaseProcess


class FileSource:
    """Simulate trusted shared state by rereading the operator's grant file."""

    def __init__(self, state: Path, root: Path) -> None:
        """Bind the disposable shared state and permitted root."""
        self.state = state
        self.root = root

    def current(self, actor: str) -> Grant | None:
        """Read the latest revision; a missing revision is a revocation."""
        revisions: dict[str, str] = json.loads(self.state.read_text())
        revision = revisions.get(actor)
        if revision is None:
            return None
        rights = frozenset(Right) if actor == "atlas" else frozenset({Right.OBSERVE})
        return Grant(actor, actor, revision, rights, (self.root,))


def send_path_decision(
    connection: Connection, policy: AccessPolicy, context: AccessContext, token: str | None
) -> None:
    """Send one observation decision without disclosing unrelated paths."""
    allowed = token is not None and policy.permits_path(context, Right.OBSERVE, Path(token))
    connection.send("allowed" if allowed else "denied")


def respond(
    connection: Connection,
    request: tuple[str, str | None],
    state: tuple[AccessPolicy, AccessContext, list[tuple[str, str]], Query[tuple[str, str]]],
) -> None:
    """Return an intentionally uniform decision for a client request."""
    action, token = request
    policy, context, records, query = state
    try:
        if action == "cursor":
            policy.page(context, records, query, cursor=token)
        elif action == "operation":
            policy.resolve_reference(
                context, ReferenceKind.OPERATION, token or "", lambda _g, _v: True
            )
        elif action == "snapshot":
            policy.resolve_reference(
                context, ReferenceKind.SNAPSHOT, token or "", lambda _g, _v: True
            )
        elif action == "remove":
            policy.authorize(context, Right.REMOVE)
        else:
            raise ValueError(action)
    except AccessDeniedError:
        connection.send("denied")
    else:
        connection.send("allowed")


def worker(connection: Connection, state: Path, root: Path, actor: str) -> None:
    """Run one independent client with its own policy and cursor store."""
    source = FileSource(state, root)
    grant = source.current(actor)
    if grant is None:
        raise RuntimeError
    context = AccessContext.from_grant(grant)
    policy = AccessPolicy(source, ())
    query: Query[tuple[str, str]] = Query("all", lambda g, r: r[0] == g.project, lambda r: r[1], 1)
    records = [("atlas", "a"), ("atlas", "b"), ("birch", "private")]
    page, total, cursor = policy.page(context, records, query)
    operation = policy.issue_reference(context, ReferenceKind.OPERATION, Right.OBSERVE, "result")
    snapshot = policy.issue_reference(context, ReferenceKind.SNAPSHOT, Right.OBSERVE, "selection")
    connection.send((page, total, cursor, operation, snapshot))
    while True:
        request: tuple[str, str | None] = connection.recv()
        action, token = request
        if action == "stop":
            break
        if action == "path":
            allowed = token is not None and policy.permits_path(context, Right.OBSERVE, Path(token))
            connection.send("allowed" if allowed else "denied")
            continue
        respond(connection, request, (policy, context, records, query))
    connection.close()


def create_worktree(tmp_path: Path) -> Path:
    """Create a separate worktree in a disposable repository."""
    clone = tmp_path / "clone"
    worktree = tmp_path / "new-worktree"
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is needed to create a disposable worktree")
    commands = (
        [git, "init", "--quiet", str(clone)],
        [
            git,
            "-C",
            str(clone),
            "worktree",
            "add",
            "--quiet",
            "--orphan",
            "-b",
            "fixture",
            str(worktree),
        ],
    )
    for command in commands:
        child = os.posix_spawn(git, command, os.environ)
        _, status = os.waitpid(child, 0)
        if os.waitstatus_to_exitcode(status) != 0:
            raise RuntimeError
    return worktree


def receive[T](connection: Connection, expected: type[T]) -> T:
    """Bound the wait and validate the shape of a child response."""
    if not connection.poll(15):
        raise TimeoutError
    value: object = connection.recv()
    if not isinstance(value, expected):
        raise TypeError
    return value


def check_paths(connection: Connection, inside: Path, outside: Path) -> None:
    """Exercise both sides of a grant from one independent process."""
    for path, expected in ((inside, "allowed"), (outside, "denied")):
        connection.send(("path", str(path)))
        if receive(connection, str) != expected:
            raise AssertionError


def stop_worker(process: BaseProcess, connection: Connection) -> None:
    """Close the parent endpoint and bound process shutdown."""
    if process.is_alive():
        with contextlib.suppress(BrokenPipeError, EOFError, OSError):
            connection.send(("stop", None))
    connection.close()
    process.join(timeout=10)
    if process.is_alive():
        process.terminate()
        process.join(timeout=10)


def test_independent_clients_revoke_in_new_worktree(tmp_path: Path) -> None:
    """Two processes see only their grant and deny stale and foreign handles."""
    worktree = create_worktree(tmp_path)
    inside = worktree / "disposable-output"
    inside.touch()
    outside = tmp_path / "outside"
    outside.touch()
    state = tmp_path / "grants.json"
    state.write_text(json.dumps({"atlas": "1", "birch": "1"}))
    process = multiprocessing.get_context("spawn")
    atlas_parent, atlas_child = process.Pipe()
    birch_parent, birch_child = process.Pipe()
    atlas = process.Process(target=worker, args=(atlas_child, state, worktree, "atlas"))
    birch = process.Process(target=worker, args=(birch_child, state, worktree, "birch"))
    atlas.start()
    birch.start()
    atlas_child.close()
    birch_child.close()
    try:
        atlas_page, atlas_total, cursor, operation, snapshot = receive(atlas_parent, tuple)
        birch_page, birch_total, _, _, _ = receive(birch_parent, tuple)
        if (atlas_page, atlas_total, birch_page, birch_total) != (
            [("atlas", "a")],
            2,
            [("birch", "private")],
            1,
        ):
            raise AssertionError
        check_paths(atlas_parent, inside, outside)
        check_paths(birch_parent, inside, outside)
        for action, token in (("cursor", cursor), ("operation", operation), ("snapshot", snapshot)):
            birch_parent.send((action, token))
            if receive(birch_parent, str) != "denied":
                raise AssertionError
        birch_parent.send(("remove", None))
        if receive(birch_parent, str) != "denied":
            raise AssertionError
        state.write_text(json.dumps({"birch": "1"}))
        for action, token in (("cursor", cursor), ("operation", operation), ("snapshot", snapshot)):
            atlas_parent.send((action, token))
            if receive(atlas_parent, str) != "denied":
                raise AssertionError
    finally:
        stop_worker(atlas, atlas_parent)
        stop_worker(birch, birch_parent)
    if atlas.exitcode != 0 or birch.exitcode != 0:
        pytest.fail("A client process failed")


def close_worker(connection: Connection) -> None:
    """Simulate a worker that exits before replying."""
    connection.close()


def test_worker_failure_unblocks_reader() -> None:
    """A dead worker cannot leave its parent waiting on an inherited endpoint."""
    process = multiprocessing.get_context("spawn")
    parent, child = process.Pipe()
    worker_process = process.Process(target=close_worker, args=(child,))
    worker_process.start()
    child.close()
    try:
        with pytest.raises(EOFError):
            receive(parent, str)
    finally:
        stop_worker(worker_process, parent)

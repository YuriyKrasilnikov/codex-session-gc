# Copyright (c) 2026 Yuriy Krasilnikov
# SPDX-License-Identifier: Apache-2.0
"""Schedule independent changes and cooperating requests around a disposable unlink."""

import os
import sys
from contextlib import ExitStack, suppress
from multiprocessing import Pipe
from typing import TYPE_CHECKING

import pytest

from tests.test_finished_outputs_boundary import (
    Review,
    attempt_locked,
    build,
    exclusive,
    observe,
    running,
)

if TYPE_CHECKING:
    from multiprocessing.connection import Connection
    from pathlib import Path
    from typing import TextIO

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux filesystem trial")


def _change(action: str, target: Path) -> None:
    parent = target.parent
    root = parent.parent
    if action == "replace":
        replacement = root / "replacement"
        replacement.write_text("new")
        replacement.replace(target)
    elif action == "edit":
        target.write_text("changed")
    elif action == "parent":
        parent.rename(root / "old")
        parent.mkdir()
        target.write_text("replacement")
    elif action == "alias":
        with suppress(FileNotFoundError):
            (root / "alias").hardlink_to(target)
    elif action == "entry":
        (parent / "new").write_text("E")
    else:
        raise AssertionError(action)


def _stamp(entry: os.stat_result) -> tuple[int, ...]:
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_nlink


def _check_changes(action: str, stage: str, target: Path) -> None:
    parent = target.parent
    root = parent.parent
    original = root / "old" if action == "parent" else parent
    if (original / "report").read_text() != "R":
        raise AssertionError
    if action == "parent" and target.read_text() != "replacement":
        raise AssertionError
    if action == "alias" and (root / "alias").exists() != (stage != "after"):
        raise AssertionError
    if action == "entry" and (parent / "new").read_text() != "E":
        raise AssertionError
    recreated = action in {"replace", "edit"} and stage == "after"
    if (original / "a").exists() != recreated:
        raise AssertionError


@pytest.mark.parametrize("action", ["replace", "edit", "parent", "alias", "open", "entry"])
@pytest.mark.parametrize("stage", ["before", "between", "after"])
def test_independent_orders(tmp_path: Path, action: str, stage: str) -> None:
    """Unconditionally unlink relative to an open directory to expose primitive behavior."""
    parent = tmp_path / "parent"
    parent.mkdir()
    target = parent / "a"
    target.write_text("A")
    (parent / "report").write_text("R")
    original = _stamp(target.stat())
    with ExitStack() as resources:
        descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        resources.callback(os.close, descriptor)

        def actor(when: str) -> None:
            if when != stage:
                return
            if action != "open":
                with running(_change, action, target):
                    pass
            elif when == "after":
                with pytest.raises(FileNotFoundError):
                    resources.enter_context(target.open())
            else:
                handle = resources.enter_context(target.open())
                resources.callback(_read_held, handle)

        actor("before")
        same = _stamp(os.stat("a", dir_fd=descriptor)) == original
        if same != (stage != "before" or action not in {"replace", "edit", "alias"}):
            raise AssertionError
        actor("between")
        os.unlink("a", dir_fd=descriptor)
        actor("after")
        _check_changes(action, stage, target)


def _read_held(handle: TextIO) -> None:
    if handle.read() != "A" or os.fstat(handle.fileno()).st_nlink != 0:
        raise AssertionError


def _expect(channel: Connection, value: bytes) -> None:
    if not channel.poll(30) or channel.recv_bytes() != value:
        raise AssertionError(value)


def _act(review: Review, action: str) -> None:
    if action == "remove":
        removed = attempt_locked(review)
        (review.root / "outcome").write_text("removed" if removed else "retained")
    elif action == "revoked" or (review.output.exists() and observe(review.output) == review):
        (review.root / action).touch()


def _participant(review: Review, action: str, control: Connection, witness: Connection) -> None:
    with control, witness, exclusive(review):
        witness.send_bytes(b"L")
        _expect(control, b"G")
        _act(review, action)


@pytest.mark.parametrize("marker", ["keep", "claim", "revoked"])
@pytest.mark.parametrize("first", ["marker", "remove"])
def test_participant_order_and_overlap(tmp_path: Path, marker: str, first: str) -> None:
    """Block the competitor, then exercise both serialized orders."""
    review, report = build(tmp_path)
    actions = [marker, "remove"] if first == "marker" else ["remove", marker]
    for action in actions:
        worker, client = Pipe(duplex=False)
        observer, witness = Pipe(duplex=False)
        with (
            client,
            worker,
            observer,
            witness,
            running(_participant, review, action, worker, witness),
        ):
            witness.close()
            worker.close()
            _expect(observer, b"L")
            with pytest.raises(BlockingIOError), exclusive(review):
                raise AssertionError
            client.send_bytes(b"G")
    if review.output.exists() != (first == "marker"):
        raise AssertionError
    if (review.root / marker).exists() != (first == "marker" or marker == "revoked"):
        raise AssertionError
    expected = "removed" if first == "remove" else "retained"
    if (review.root / "outcome").read_text() != expected:
        raise AssertionError
    if report.read_text() != "compile completed\n":
        raise AssertionError


def _disconnect_worker(
    review: Review, stage: str, request: Connection, witness: Connection, control: Connection
) -> None:
    with request, witness, control, exclusive(review):
        _expect(request, b"G")
        if stage == "after" and not attempt_locked(review):
            raise AssertionError
        witness.send_bytes(b"L")
        if not request.poll(30):
            raise AssertionError
        with pytest.raises(EOFError):
            request.recv_bytes()
        witness.send_bytes(b"D")
        _expect(control, b"G")
        if stage == "before" and not attempt_locked(review):
            raise AssertionError
        (review.root / "outcome").write_text("removed")
        witness.send_bytes(b"R")
        _expect(control, b"G")


@pytest.mark.parametrize("stage", ["before", "after"])
def test_disconnect_does_not_release_worker_lock(tmp_path: Path, stage: str) -> None:
    """Witness EOF before unlink or after unlink but before the owner records its result."""
    review, report = build(tmp_path)
    request, client = Pipe(duplex=False)
    control, resume = Pipe(duplex=False)
    observer, witness = Pipe(duplex=False)
    outcome = review.root / "outcome"
    with (
        client,
        request,
        observer,
        witness,
        control,
        resume,
        running(_disconnect_worker, review, stage, request, witness, control),
    ):
        request.close()
        witness.close()
        control.close()
        client.send_bytes(b"G")
        _expect(observer, b"L")
        client.close()
        _expect(observer, b"D")
        with pytest.raises(BlockingIOError), exclusive(review):
            raise AssertionError
        if review.output.exists() != (stage == "before") or outcome.exists():
            raise AssertionError
        resume.send_bytes(b"G")
        _expect(observer, b"R")
        with pytest.raises(BlockingIOError), exclusive(review):
            raise AssertionError
        if outcome.read_text() != "removed" or review.output.exists():
            raise AssertionError
        resume.send_bytes(b"G")
    with exclusive(review):
        if report.read_text() != "compile completed\n":
            raise AssertionError

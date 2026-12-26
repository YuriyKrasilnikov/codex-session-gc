# Copyright (c) 2026 Yuriy Krasilnikov
# SPDX-License-Identifier: Apache-2.0
"""Disposable trials of a single owner's Python build."""

import fcntl
import multiprocessing
import os
import py_compile
import stat
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from multiprocessing.process import BaseProcess

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux filesystem trial")


@contextmanager
def running[**P](
    task: Callable[P, object], *args: P.args, **kwargs: P.kwargs
) -> Iterator[BaseProcess]:
    """Start without inheriting the owner's open files and bound every wait."""
    child = multiprocessing.get_context("spawn").Process(target=task, args=args, kwargs=kwargs)
    child.start()
    try:
        yield child
        child.join(30)
        if child.exitcode != 0:
            raise AssertionError(child.exitcode)
    finally:
        if child.is_alive():
            child.kill()
            child.join(30)
        child.close()


def _mount(path: Path) -> tuple[str, str]:
    descriptor = os.open(path, os.O_PATH | os.O_NOFOLLOW)
    try:
        info = Path(f"/proc/self/fdinfo/{descriptor}").read_text()
        mount = next(line.split()[1] for line in info.splitlines() if line.startswith("mnt_id:"))
        rows = Path("/proc/self/mountinfo").read_text().splitlines()
        row = next(line for line in rows if line.startswith(mount + " "))
        return mount, row.split(" - ")[1].split()[0]
    finally:
        os.close(descriptor)


type Identity = tuple[int, int, int, int]


def _identity(path: Path) -> Identity:
    entry = path.lstat()
    return entry.st_dev, entry.st_ino, entry.st_uid, entry.st_mode


@dataclass(frozen=True)
class Review:
    """Keep exact bytes for this small output and bind the selected namespace."""

    output: Path
    mount: tuple[str, str]
    directories: tuple[Identity, ...]
    file: Identity
    size: int
    mtime: int
    ctime: int
    content: bytes

    @property
    def root(self) -> Path:
        """Return the owner-created job root."""
        return self.output.parent.parent


def observe(output: Path) -> Review | None:
    """Inspect only the fixed regular output under fresh private directories."""
    root = output.parent.parent
    if output != root / "scratch" / "module.pyc" or root.resolve() != root:
        return None
    mount = _mount(root)
    if mount[1] not in {"overlay", "ext4", "xfs", "tmpfs", "btrfs"}:
        return None
    directories = root, output.parent
    for path in directories:
        entry = path.lstat()
        if (
            entry.st_mode != stat.S_IFDIR | 0o700
            or entry.st_uid != os.geteuid()
            or _mount(path) != mount
        ):
            return None
    entry = output.lstat()
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1 or entry.st_uid != os.geteuid():
        return None
    if _mount(output) != mount:
        return None
    return Review(
        output,
        mount,
        tuple(map(_identity, directories)),
        _identity(output),
        entry.st_size,
        entry.st_mtime_ns,
        entry.st_ctime_ns,
        output.read_bytes(),
    )


def build(base: Path) -> tuple[Review, Path]:
    """Issue the only build, join the compiler and hand the output to its owner."""
    root = base / "job"
    root.mkdir(mode=0o700)
    scratch = root / "scratch"
    scratch.mkdir(mode=0o700)
    source = root / "module.py"
    output = scratch / "module.pyc"
    report = root / "report.txt"
    source.write_text("answer = 42\n")
    (root / "gate").touch(exist_ok=False)
    with running(py_compile.compile, str(source), cfile=str(output), doraise=True):
        pass
    report.write_text("compile completed\n")
    reviewed = observe(output)
    if reviewed is None or not reviewed.content:
        raise AssertionError
    return reviewed, report


@contextmanager
def exclusive(review: Review) -> Iterator[None]:
    """Serialize the closed set of participants on the owner's permanent gate."""
    with (review.root / "gate").open() as gate:
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def attempt_locked(review: Review) -> bool:
    """Check the one-shot job while its owner holds the gate."""
    if any((review.root / name).exists() for name in ("keep", "claim", "revoked", "retired")):
        return False
    if observe(review.output) != review:
        return False
    review.output.unlink()
    return True


def _write(progress: Path, stop: Path) -> None:
    with progress.open("xb") as stream:
        while not stop.exists():
            stream.write(b".")
            stream.flush()
            time.sleep(0.005)


def _advanced(progress: Path, previous: int) -> int:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if progress.exists() and progress.stat().st_size > previous:
            return progress.stat().st_size
        time.sleep(0.005)
    raise AssertionError


def test_finished_compile_and_unrelated_work(tmp_path: Path) -> None:
    """Require unrelated writes before, during and after the owner's critical section."""
    progress, stop = tmp_path / "progress", tmp_path / "stop"
    with running(_write, progress, stop) as writer:
        first = _advanced(progress, 0)
        review, report = build(tmp_path)
        with exclusive(review):
            _advanced(progress, first)
            if review.output.stat().st_blocks <= 0 or not attempt_locked(review):
                raise AssertionError
            after = _advanced(progress, progress.stat().st_size)
            if review.output.exists() or report.read_text() != "compile completed\n":
                raise AssertionError
        _advanced(progress, after)
        if not writer.is_alive():
            raise AssertionError
        stop.touch()


@pytest.mark.parametrize("change", ["replace", "alias", "edit", "parent", "claim", "reuse"])
def test_before_check(tmp_path: Path, change: str) -> None:
    """Retain changed or claimed outputs, including identical bytes after known reuse."""
    review, report = build(tmp_path)
    output = review.output
    with exclusive(review):
        if change == "replace":
            replacement = tmp_path / "replacement"
            replacement.write_bytes(review.content)
            replacement.replace(output)
        elif change == "alias":
            (tmp_path / "alias").hardlink_to(output)
        elif change == "edit":
            output.write_bytes(b"changed")
        elif change == "parent":
            old = output.parent.rename(tmp_path / "old")
            output.parent.mkdir(mode=0o700)
            (old / output.name).rename(output)
        elif change == "claim":
            (review.root / "claim").touch()
            with output.open("rb") as consumer:
                if attempt_locked(review) or consumer.read() != review.content:
                    raise AssertionError
        else:
            (review.root / "retired").touch()
            if observe(output) != review or attempt_locked(review):
                raise AssertionError
            output.write_bytes(review.content)
        before = output.read_bytes()
        if attempt_locked(review) or output.read_bytes() != before or not report.exists():
            raise AssertionError


def _replace(output: Path) -> None:
    replacement = output.with_name("replacement")
    replacement.write_text("new")
    replacement.replace(output)


def test_independent_replacement_after_check_removes_replacement(tmp_path: Path) -> None:
    """Show that even an exact check and participating lock leave an outsider free."""
    review, _ = build(tmp_path)
    with exclusive(review):
        if observe(review.output) != review:
            raise AssertionError
        with running(_replace, review.output):
            pass
        if review.output.read_text() != "new":
            raise AssertionError
        review.output.unlink()
        if review.output.exists():
            raise AssertionError


def test_alias_and_open_handle_survive_name_removal(tmp_path: Path) -> None:
    """Inspect remaining links and allocated blocks through the last open reader."""
    review, _ = build(tmp_path)
    alias = tmp_path / "alias"
    alias.hardlink_to(review.output)
    with review.output.open("rb") as handle:
        review.output.unlink()
        if alias.read_bytes() != review.content or alias.stat().st_nlink != 1:
            raise AssertionError
        alias.unlink()
        held = os.fstat(handle.fileno())
        if held.st_nlink != 0 or held.st_blocks <= 0 or handle.read() != review.content:
            raise AssertionError


def test_existing_writer(tmp_path: Path) -> None:
    """Changing mode cannot revoke the already open writer."""
    review, _ = build(tmp_path)
    with review.output.open("r+b") as writer:
        review.output.chmod(0o400)
        writer.write(b"changed")
    if not review.output.read_bytes().startswith(b"changed"):
        raise AssertionError


def test_new_entry_is_not_selected(tmp_path: Path) -> None:
    """An unrelated new entry survives removal of the original selection."""
    review, report = build(tmp_path)
    new = review.output.with_name("new")
    new.write_text("later")
    with exclusive(review):
        if not attempt_locked(review) or not report.exists() or new.read_text() != "later":
            raise AssertionError

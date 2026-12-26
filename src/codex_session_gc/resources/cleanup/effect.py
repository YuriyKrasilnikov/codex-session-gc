# Copyright (c) 2026
"""Single-name removal for a closed set of cooperating job participants.

The owner keeps the namespace stable and all handles quiescent until settlement.
The registry orders participating decisions. Linux has no unlink-if-version.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessPolicy, Right
from codex_session_gc.resources.attempts import Outcome, State
from codex_session_gc.resources.inventory import Binding, Inventory
from codex_session_gc.resources.registry import authorize, guard, mark_removed, version_id

if TYPE_CHECKING:
    from collections.abc import Iterator

    from codex_session_gc.resources.access import AccessContext, Grant
    from codex_session_gc.resources.attempts import Target
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.sqlite_engine import Connection


_CHUNK = 64 * 1024


class _UnsupportedFilesystemError(OSError):
    """The host cannot provide the tested local filesystem contract."""


def _mount(fd: int) -> str:
    with Path(f"/proc/self/fdinfo/{fd}").open("rb") as info:
        for line in info:
            if line.startswith(b"mnt_id:"):
                return str(int(line.partition(b":")[2]))
    raise OSError


def _supported(mount: str) -> bool:
    with Path("/proc/self/mountinfo").open("rb") as table:
        for line in table:
            if line.startswith(mount.encode() + b" "):
                return line.partition(b" - ")[2].partition(b" ")[0] in {
                    b"overlay",
                    b"ext4",
                }
    return False


def _parent(stack: ExitStack, target: Target, roots: tuple[Path, ...]) -> tuple[int, str]:
    if sys.platform != "linux":
        raise _UnsupportedFilesystemError
    path = Path("/")
    previous = None
    mount = None
    for part, expected in zip(target.path.parent.parts, target.parents, strict=True):
        path /= part
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(
            part,
            flags | (os.O_RDONLY if path == target.path.parent else os.O_PATH),
            dir_fd=previous,
        )
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) != expected:
            raise OSError
        if path in roots and mount is None:
            mount = _mount(fd)
            if not _supported(mount):
                raise _UnsupportedFilesystemError
        if mount is not None and (
            info.st_uid != os.geteuid()
            or info.st_mode != stat.S_IFDIR | 0o700
            or _mount(fd) != mount
        ):
            raise OSError
        previous = fd
    if previous is None or mount is None:
        raise OSError
    return previous, mount


@dataclass(frozen=True, slots=True)
class _File:
    parent: int
    descriptor: int
    seal: str
    blocks: int
    size: int

    def digest(self, target: Target) -> str:
        """Read the exact observed extent without following a moving EOF."""
        content = hashlib.sha256()
        for offset in range(0, self.size, _CHUNK):
            count = min(_CHUNK, self.size - offset)
            data = os.pread(self.descriptor, count, offset)
            if len(data) != count:
                raise OSError
            content.update(data)
        if version_id(os.fstat(self.descriptor)) != target.version_id:
            raise OSError
        return content.hexdigest()


def _file(stack: ExitStack, target: Target, roots: tuple[Path, ...]) -> _File:
    parent, mount = _parent(stack, target, roots)
    fd = os.open(
        target.path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
    )
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_size < 0
        or info.st_nlink != 1
        or info.st_uid != os.geteuid()
        or version_id(info) != target.version_id
        or _mount(fd) != mount
    ):
        raise OSError
    metadata = (mount, info.st_uid, info.st_mode, info.st_blocks)
    seal = hashlib.sha256(json.dumps(metadata).encode()).hexdigest()
    return _File(parent, fd, seal, info.st_blocks, info.st_size)


@dataclass(frozen=True, slots=True)
class Job:
    """Resolve owner-controlled files under a transaction's current grant."""

    context: AccessContext
    grant: Grant
    service_roots: tuple[Path, ...]

    def current(self, actor: str) -> Grant | None:
        """Supply only the actor authorized by the enclosing transaction."""
        return self.grant if self.grant.actor == actor else None

    @contextmanager
    def opened(self, target: Target) -> Iterator[_File]:
        """Check actual directories and compare the name with the open file."""
        inventory = Inventory(AccessPolicy(self, self.service_roots), self.context)
        binding = Binding(target.path, target.version_id, target.parents)

        def matches() -> bool:
            items = inventory.observe((target.path,)).items
            return len(items) == 1 and items[0].binding == binding and items[0].links == 1

        if not matches():
            raise OSError
        with ExitStack() as stack:
            file = _file(stack, target, self.grant.roots)
            info = os.stat(target.path.name, dir_fd=file.parent, follow_symlinks=False)
            if (
                info.st_nlink != 1
                or version_id(info) != target.version_id
                or not os.path.samestat(info, os.fstat(file.descriptor))
                or not matches()
            ):
                raise OSError
            yield file

    def inspect(self, target: Target) -> tuple[str | None, str | None, tuple[str, ...]]:
        """Read one authorized candidate outside any SQLite transaction."""
        try:
            with self.opened(target) as file:
                return file.seal, file.digest(target), ()
        except _UnsupportedFilesystemError:
            return None, None, ("unsupported_filesystem",)
        except OSError:
            return None, None, ("file_or_parent_unavailable",)

    def unchanged(self, target: Target, seal: str) -> bool:
        """Check continued presence under the operator's no-reuse guarantee."""
        try:
            with self.opened(target) as file:
                return file.seal == seal
        except OSError:
            return False


def inspect(
    registry: Registry, context: AccessContext, target: Target
) -> tuple[str | None, str | None, tuple[str, ...]]:
    """Check the current grant and holds before opening a file for hashing."""
    with registry.read() as db:
        authorize(db, context, Right.OBSERVE)
        grant = authorize(db, context, Right.FINISHED_OUTPUTS)
        current = guard(db, context, target.version_id, target.path)
        if current.blocked or current.revision != target.revision:
            return None, None, ("protection_changed",)
    return Job(context, grant, registry.service_roots).inspect(target)


@dataclass(frozen=True, slots=True)
class Executor:
    """Check contents before dispatch and rebind the version under the lock."""

    context: AccessContext
    registry: Registry
    seals: dict[Target, tuple[str, str]]
    prepared: set[Target] = field(default_factory=set, init=False)

    def prepare(self, target: Target) -> None:
        """Check bytes without holding the registry writer lock."""
        seal, content, _ = inspect(self.registry, self.context, target)
        if (seal, content) == self.seals[target]:
            self.prepared.add(target)

    def __call__(self, db: Connection, target: Target) -> Outcome:
        """Report uncertainty for any failure from unlink through settlement."""
        grant = authorize(db, self.context, Right.FINISHED_OUTPUTS)
        if target not in self.prepared:
            return Outcome(State.REFUSED, "content or binding unavailable")
        job = Job(self.context, grant, self.registry.service_roots)
        started = False
        try:
            with job.opened(target) as file:
                if file.seal != self.seals[target][0]:
                    return Outcome(State.REFUSED, "changed")
                started = True
                os.unlink(target.path.name, dir_fd=file.parent)
                os.fsync(file.parent)
                links = os.fstat(file.descriptor).st_nlink
                if links:
                    return Outcome(State.UNCERTAIN, "unexpected surviving links")
        except OSError:
            if started:
                return Outcome(State.UNCERTAIN, "effect unresolved")
            return Outcome(State.REFUSED, "binding unavailable")
        mark_removed(db, self.context, target.version_id, target.path)
        return Outcome(
            State.CONFIRMED,
            "names_removed=1 links_remaining=0 "
            f"allocated_blocks_before={file.blocks} recovered_bytes=unknown",
        )

# Copyright (c) 2026

"""Bounded, read-only observations using descriptor-relative lookups."""

from __future__ import annotations

import os
import stat
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING

from codex_session_gc.resources.access import AccessDeniedError, Right
from codex_session_gc.resources.version import version_id

from .observation import Binding, Identity, Observation, Parents, Report, Status

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext, AccessPolicy, Grant


def _identity(info: os.stat_result) -> Identity:
    if not info.st_ino:
        raise OSError
    return info.st_dev, info.st_ino


@dataclass(frozen=True, slots=True)
class _Scope:
    roots: tuple[Path, ...]
    excluded: tuple[Path, ...]
    identities: frozenset[Identity]

    def admits(self, path: Path) -> bool:
        return (
            path.anchor == "/"
            and ".." not in path.parts
            and "\x00" not in str(path)
            and any(path.is_relative_to(root) for root in self.roots)
            and not any(path.is_relative_to(root) for root in self.excluded)
        )

    @contextmanager
    def directory(self, path: Path) -> Iterator[tuple[int, Parents]]:
        if not hasattr(os, "O_PATH"):
            raise OSError
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_PATH
        descriptor = os.open("/", flags)
        chain = []
        try:
            for part in path.parts:
                if part != "/":
                    child = os.open(part, flags, dir_fd=descriptor)
                    os.close(descriptor)
                    descriptor = child
                identity = _identity(os.fstat(descriptor))
                if identity in self.identities:
                    raise PermissionError
                chain.append(identity)
            yield descriptor, tuple(chain)
        finally:
            os.close(descriptor)

    def lookup(self, path: Path) -> tuple[Observation, Parents]:
        with self.directory(path.parent) as (descriptor, parents):
            try:
                info = os.stat(path.name, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                return Observation(path, Status.ABSENT), parents
            if not stat.S_ISREG(info.st_mode):
                raise OSError
            identity = _identity(info)
            if identity in self.identities:
                raise PermissionError
            if info.st_nlink < 1:
                raise OSError
            blocks: int | None = getattr(info, "st_blocks", None)
            return Observation(
                path,
                Status.PRESENT,
                Binding(path, version_id(info), parents),
                info.st_size,
                None if blocks is None else blocks * 512,
                info.st_nlink,
                identity,
                info.st_mtime_ns,
                info.st_ctime_ns,
            ), parents


def _scope(grant: Grant, service: tuple[Path, ...]) -> _Scope:
    excluded = set(service)
    identities = set()
    try:
        for root in service:
            excluded.add(root.resolve(strict=False))
            try:
                identities.add(_identity(root.stat()))
            except FileNotFoundError:
                continue
    except OSError, RuntimeError, ValueError:
        raise AccessDeniedError from None
    return _Scope(grant.roots, tuple(sorted(excluded)), frozenset(identities))


def _measure(scope: _Scope, path: Path) -> Observation:
    if not scope.admits(path) or path in scope.roots:
        raise PermissionError
    first = scope.lookup(path)
    if first != scope.lookup(path):
        return Observation(path, Status.CHANGED)
    return first[0]


def _visible(scope: _Scope, paths: Iterable[Path], gaps: set[Status]) -> tuple[Observation, ...]:
    observations = []
    for path in dict.fromkeys(paths):
        try:
            observations.append(_measure(scope, path))
        except PermissionError:
            gaps.add(Status.RESTRICTED)
        except OSError, UnicodeError:
            gaps.add(Status.UNOBSERVED)
    aliases: defaultdict[str, set[tuple[Identity, str]]] = defaultdict(set)
    for item in observations:
        if item.binding is not None:
            aliases[item.binding.version_id].add((item.binding.parents[-1], item.path.name))
    visible = []
    for item in observations:
        # An unaccounted name may belong to service storage. Do not expose
        # the alias, its size, or the number of undisclosed names.
        if item.binding is not None and item.links != len(aliases[item.binding.version_id]):
            gaps.add(Status.DISPUTED)
        else:
            visible.append(item)
    return tuple(visible)


def _listed(scope: _Scope, path: Path, limit: int, gaps: set[Status]) -> tuple[Observation, ...]:
    if not scope.admits(path):
        raise PermissionError
    with scope.directory(path) as (descriptor, parents):
        reader = os.open(".", os.O_RDONLY | os.O_DIRECTORY, dir_fd=descriptor)
        try:
            with os.scandir(reader) as entries:
                names = [path / entry.name for entry in islice(entries, limit)]
                if next(entries, None) is not None:
                    gaps.add(Status.UNOBSERVED)
        finally:
            os.close(reader)
        items = _visible(scope, names, gaps)
        with scope.directory(path) as (_, current):
            if current != parents:
                gaps.add(Status.CHANGED)
                return ()
        return items


@dataclass(frozen=True, slots=True)
class Inventory:
    """Observe explicit files or a single bounded directory under a live grant."""

    policy: AccessPolicy
    context: AccessContext

    def grant(self) -> Grant:
        """Require a current observation grant."""
        return self.policy.authorize(self.context, Right.OBSERVE)

    def _scope(self) -> _Scope:
        return _scope(self.grant(), self.policy.service_roots)

    def _report(self, scope: _Scope, items: tuple[Observation, ...], gaps: set[Status]) -> Report:
        if scope != self._scope():
            raise AccessDeniedError
        return Report(items, frozenset(gaps), time.time_ns())

    def observe(self, paths: Iterable[Path]) -> Report:
        """Observe exact file names, without searching for alternate names."""
        scope = self._scope()
        gaps: set[Status] = set()
        return self._report(scope, _visible(scope, paths, gaps), gaps)

    def directory(self, path: Path, *, limit: int) -> Report:
        """Inspect at most limit direct entries and mark incomplete coverage."""
        if type(limit) is not int or limit <= 0:
            message = "Directory limit must be positive"
            raise ValueError(message)
        scope = self._scope()
        gaps: set[Status] = set()
        try:
            items = _listed(scope, path, limit, gaps)
        except PermissionError:
            gaps.add(Status.RESTRICTED)
            items = ()
        except OSError, UnicodeError:
            gaps.add(Status.UNOBSERVED)
            items = ()
        return self._report(scope, items, gaps)

    def matches(self, binding: Binding) -> bool:
        """Check current removal rights and identity without granting an effect."""
        self.policy.authorize(self.context, Right.REMOVE)
        items = self.observe((binding.path,)).items
        return len(items) == 1 and items[0].binding == binding and items[0].links == 1

# Copyright (c) 2026
"""Real, disposable filesystem effects under a controlled job owner."""

from __future__ import annotations

import json
import multiprocessing
import os
import py_compile
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.attempts import JournalError
from codex_session_gc.resources.cleanup import request
from codex_session_gc.resources.registry import Registry, version_id
from codex_session_gc.sqlite_engine import OperationalError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.sqlite_engine import Connection

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux job trial")
type Object = dict[str, object]


def _build(root: Path, count: int) -> None:
    source = root / "module.py"
    source.write_text("answer = 42\n")
    for i in range(count):
        py_compile.compile(str(source), cfile=str(root / "scratch" / f"{i:04}.pyc"), doraise=True)
    (root / "report").write_text("complete")


def _run(target: Callable[..., None], *args: object, exitcode: int = 0) -> None:
    child = multiprocessing.get_context("spawn").Process(target=target, args=args)
    child.start()
    try:
        child.join(45)
        if child.exitcode != exitcode:
            raise AssertionError(child.exitcode)
    finally:
        if child.is_alive():
            child.kill()
            child.join(15)
        child.close()


class _TrialRegistry(Registry):
    after_first: Callable[[], object] | None = None

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with super().transaction() as db:
            yield db
            removed = (
                self.after_first
                and db.execute("SELECT 1 FROM versions WHERE removed LIMIT 1").fetchone()
            )
        if removed and self.after_first:
            callback, self.after_first = self.after_first, None
            callback()


def _register(registry: Registry, context: AccessContext, paths: list[Path]) -> str:
    group: dict[str, str] = {}
    for start in range(0, len(paths), 256):
        data: Object = {
            "group": "build",
            "producer": "compile",
            "purpose": "temporary",
            "task": "test",
            "chunked": True,
            "request_key": str(start),
            "items": [{"path": str(p)} for p in paths[start : start + 256]],
            **group,
        }
        result = registry.request(context, "register", data)
        if result["rejected"]:
            raise AssertionError(result)
        group = {"group_id": str(result["group_id"])}
    registry.request(context, "complete", {"request_key": "done", **group})
    return group["group_id"]


@dataclass
class _Trial:
    registry: _TrialRegistry
    context: AccessContext
    files: list[Path]
    group: str

    @classmethod
    def start(cls, base: Path, count: int) -> _Trial:
        root = base / "job"
        root.mkdir(mode=0o700)
        scratch = root / "scratch"
        scratch.mkdir(mode=0o700)
        _run(_build, root, count)
        files = sorted(scratch.iterdir())
        service = base / "service"
        service.mkdir()
        registry = _TrialRegistry.create(service / "registry", (service / "images.db",))
        context = registry.provision(Grant("owner", "build", "", frozenset(Right), (root,)))
        return cls(registry, context, files, _register(registry, context, files))

    def plan(self) -> Object:
        return request(self.registry, self.context, "plan", {"group_id": self.group})

    def approval(self) -> Object:
        plan = self.plan()
        if plan["eligible"] != len(self.files):
            raise AssertionError(plan)
        return {
            "plan_id": plan["plan_id"],
            "digest": plan["digest"],
            "confirm": True,
            "operation_id": "once",
        }

    def reopen(self, action: str, data: Object) -> Object:
        return request(Registry(self.registry.path), self.context, action, data)


def _items(result: Object) -> list[Object]:
    items = result["items"]
    if not isinstance(items, list):
        raise TypeError
    return items


def test_membership_checksum_across_plans(tmp_path: Path) -> None:
    """Check every ordered pair across rebuilds, decisions and replacement."""
    trial = _Trial.start(tmp_path, 2)
    pairs: list[list[str | None]] = [[str(path), version_id(path.stat())] for path in trial.files]

    def expected() -> str:
        raw = json.dumps(pairs, separators=(",", ":"), ensure_ascii=True)
        return sha256(raw.encode("ascii")).hexdigest()

    first = trial.plan()
    repeated = trial.plan()
    if (
        first["membership_checksum"] != expected()
        or repeated["membership_checksum"] != expected()
        or first["plan_id"] == repeated["plan_id"]
        or first["digest"] == repeated["digest"]
        or json.dumps(_items(first), sort_keys=True) != json.dumps(_items(repeated), sort_keys=True)
        or first["total"] != repeated["total"]
        or first["eligible"] != repeated["eligible"]
    ):
        raise AssertionError
    trial.registry.request(
        trial.context,
        "decide",
        {
            "request_key": "hold",
            "version_id": version_id(trial.files[0].stat()),
            "decision": "keep",
        },
    )
    held = trial.plan()
    if (
        held["membership_checksum"] != expected()
        or _items(held)[0]["decision"] == _items(first)[0]["decision"]
    ):
        raise AssertionError(held)
    replacement = trial.files[1].with_suffix(".replacement")
    replacement.write_text("replacement")
    replacement.replace(trial.files[1])
    pairs[1][1] = version_id(trial.files[1].stat())
    changed = trial.plan()
    if (
        changed["membership_checksum"] != expected()
        or expected() == first["membership_checksum"]
        or _items(changed)[1]["version_id"] != pairs[1][1]
        or _items(changed)[1]["decision"] != "insufficient"
        or _items(changed)[1]["reasons"] != ("changed",)
    ):
        raise AssertionError(changed)
    old_page = trial.reopen("plan", {"plan_id": first["plan_id"], "offset": 1, "limit": 1})
    if old_page["membership_checksum"] != first["membership_checksum"] or json.dumps(
        _items(old_page), sort_keys=True
    ) != json.dumps(_items(first)[1:], sort_keys=True):
        raise AssertionError(old_page)
    trial.files[1].unlink()
    pairs[1][1] = None
    absent = trial.plan()
    if absent["membership_checksum"] != expected():
        raise AssertionError(absent)
    trial.registry.revoke(trial.context.actor)
    with pytest.raises(AccessDeniedError):
        trial.reopen("plan", {"plan_id": first["plan_id"], "offset": 1, "limit": 1})


def test_pending_use(tmp_path: Path) -> None:
    """One consumer arrives between commits and protects only its exact version."""
    count = 960
    trial = _Trial.start(tmp_path, count)
    survivor = trial.files[1]
    peer = Registry(trial.registry.path)
    other = peer.provision(Grant("reader", "consumer", "", frozenset(Right), (survivor.parent,)))
    _register(peer, other, [survivor])
    versions = [version_id(p.stat()) for p in trial.files]
    approval = trial.approval()
    trial.registry.after_first = lambda: peer.request(
        other,
        "decide",
        {"request_key": "consumer", "decision": "use", "version_id": versions[1], "task": "reader"},
    )
    result = request(trial.registry, trial.context, "confirm", approval)
    if result["result"] != "partial" or result != trial.reopen("confirm", approval):
        raise AssertionError(result)
    items = _items(result)
    while result["next_offset"] is not None:
        result = trial.reopen("status", {"operation_id": "once", "offset": result["next_offset"]})
        items.extend(_items(result))
    expected = ["confirmed"] * count
    expected[1] = "refused"
    if [i["state"] for i in items] != expected or [i["version_id"] for i in items] != versions:
        raise AssertionError
    if list(survivor.parent.iterdir()) != [survivor] or version_id(survivor.stat()) != versions[1]:
        raise AssertionError
    if (survivor.parent.parent / "report").read_text() != "complete":
        raise AssertionError


def test_changed_objects(tmp_path: Path) -> None:
    """Only the unchanged control disappears, including with a late service alias."""
    trial = _Trial.start(tmp_path, 5)
    approval = trial.approval()
    edited, replaced, linked, image, control = trial.files
    edited.write_text("edited")
    replaced.unlink()
    replaced.write_text("new")
    new = linked.with_suffix(".other")
    new.hardlink_to(linked)
    database = trial.registry.path.parent / "images.db"
    database.write_text("service")
    image.unlink()
    image.hardlink_to(database)
    result = trial.reopen("confirm", approval)
    if [i["state"] for i in _items(result)] != ["refused"] * 4 + ["confirmed"]:
        raise AssertionError(result)
    if (
        edited.read_text() != "edited"
        or replaced.read_text() != "new"
        or not new.samefile(linked)
        or not image.samefile(database)
        or control.exists()
    ):
        raise AssertionError


def _crash(path: Path, approval: Object, point: str) -> None:
    registry = Registry(path)
    unlink = os.unlink

    def disconnect(name: str, *, dir_fd: int) -> None:
        if point == "after":
            unlink(name, dir_fd=dir_fd)
        os._exit(27)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "unlink", disconnect)
        request(registry, registry.launch("owner"), "confirm", approval)


@pytest.mark.parametrize("after", [False, True])
def test_crash(tmp_path: Path, *, after: bool) -> None:
    """A lost result cannot justify trying again, even under a new operation ID."""
    trial = _Trial.start(tmp_path, 2)
    approval = trial.approval()
    first, second = trial.files
    original = version_id(first.stat())
    _run(_crash, trial.registry.path, approval, "after" if after else "before", exitcode=27)
    if first.exists() == after or not second.exists():
        raise AssertionError
    result = trial.reopen("confirm", approval)
    if [i["state"] for i in _items(result)] != ["uncertain", "unattempted"]:
        raise AssertionError(result)
    recovery: Object = {"operation_id": "once", "index": 0, "version_id": original}
    with pytest.raises(JournalError):
        trial.reopen("reconcile", {**recovery, "state": "confirmed"})
    competing = trial.reopen("confirm", {**approval, "operation_id": "other"})
    if [i["state"] for i in _items(competing)] != ["refused", "confirmed"]:
        raise AssertionError(competing)
    if after:
        with pytest.raises(JournalError):
            trial.reopen("reconcile", recovery)
    elif _items(trial.reopen("reconcile", recovery))[0]["state"] != "refused" or not first.exists():
        raise AssertionError


def test_authority(tmp_path: Path) -> None:
    """A caller cannot opt into a controlled job or extend a frozen selection."""
    trial = _Trial.start(tmp_path, 2)
    approval = trial.approval()
    root = trial.files[0].parent.parent
    reader = trial.registry.provision(
        Grant("reader", "build", "", frozenset(Right) - {Right.FINISHED_OUTPUTS}, (root,))
    )
    view = request(trial.registry, reader, "plan", {"group_id": trial.group})
    if view["eligible"] != 0:
        raise AssertionError
    with pytest.raises(AccessDeniedError):
        request(trial.registry, reader, "confirm", approval)
    with pytest.raises(AccessDeniedError):
        request(trial.registry, reader, "plan", {"plan_id": approval["plan_id"]})
    with pytest.raises(AccessDeniedError):
        trial.reopen("confirm", {**approval, "digest": "other"})
    with pytest.raises(JournalError):
        trial.reopen("confirm", {**approval, "confirm": 1})
    with pytest.raises(JournalError):
        trial.reopen("confirm", {**approval, "finished_outputs": True})
    page = trial.reopen("plan", {"plan_id": approval["plan_id"], "limit": 1})
    if page["digest"] != approval["digest"] or page["next_offset"] != 1:
        raise AssertionError(page)
    scratch = root / "scratch"
    scratch.rename(root / "moved")
    scratch.mkdir(mode=0o700)
    for path in trial.files:
        path.write_text("replacement")
    if trial.reopen("confirm", approval)["result"] != "refused":
        raise AssertionError
    if any(path.read_text() != "replacement" for path in trial.files):
        raise AssertionError


@pytest.mark.parametrize("change", ["keep", "revoke"])
def test_between_effects(tmp_path: Path, change: str) -> None:
    """The next item sees a newly committed Keep or revocation."""
    trial = _Trial.start(tmp_path, 3)
    approval = trial.approval()
    first, second, third = trial.files
    old = version_id(first.stat())
    peer = Registry(trial.registry.path)
    if change == "keep":
        trial.registry.after_first = lambda: peer.request(
            trial.context,
            "decide",
            {"request_key": "hold", "version_id": version_id(second.stat()), "decision": "keep"},
        )
        result = request(trial.registry, trial.context, "confirm", approval)
        if [i["state"] for i in _items(result)] != ["confirmed", "refused", "confirmed"]:
            raise AssertionError(result)
        with pytest.raises(AccessDeniedError):
            peer.request(
                trial.context,
                "decide",
                {"request_key": "old", "decision": "use", "task": "new", "version_id": old},
            )
    else:
        trial.registry.after_first = lambda: peer.revoke(trial.context.actor)
        with pytest.raises(AccessDeniedError):
            request(trial.registry, trial.context, "confirm", approval)
    if first.exists() or not second.exists() or third.exists() != (change == "revoke"):
        raise AssertionError


def test_unsupported_and_lost_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A nonprivate work tree cannot qualify. An ambiguous effect stops dispatch."""
    trial = _Trial.start(tmp_path, 2)
    first, second = trial.files
    first.parent.chmod(0o750)
    if trial.plan()["eligible"] != 0:
        raise AssertionError
    first.parent.chmod(0o700)
    approval = trial.approval()

    def fail(_fd: int) -> None:
        raise OSError

    monkeypatch.setattr(os, "fsync", fail)
    result = trial.reopen("confirm", approval)
    if (
        [i["state"] for i in _items(result)] != ["uncertain", "unattempted"]
        or first.exists()
        or not second.exists()
    ):
        raise AssertionError(result)


def test_overlap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prove competing writes time out while the real effect holds the transaction."""
    trial = _Trial.start(tmp_path, 1)
    approval = trial.approval()
    peer = Registry(trial.registry.path)
    version = version_id(trial.files[0].stat())
    context = trial.context
    unlink = os.unlink
    keep: Object = {"request_key": "keep", "decision": "keep", "version_id": version}
    use: Object = {
        "request_key": "use",
        "decision": "use",
        "task": "consumer",
        "version_id": version,
    }
    other = {**approval, "operation_id": "competing"}

    def overlap(name: str, *, dir_fd: int) -> None:
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = (
                pool.submit(peer.revoke, context.actor),
                pool.submit(peer.request, context, "decide", keep),
                pool.submit(peer.request, context, "decide", use),
                pool.submit(request, peer, context, "confirm", approval),
                pool.submit(request, peer, context, "confirm", other),
            )
            for future in futures:
                with pytest.raises(OperationalError, match="locked"):
                    future.result(timeout=15)
        unlink(name, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", overlap)
    result = trial.reopen("confirm", approval)
    if result["result"] != "confirmed" or trial.files[0].exists():
        raise AssertionError(result)
    for decision in keep, use:
        with pytest.raises(AccessDeniedError):
            peer.request(context, "decide", decision)
    if trial.reopen("confirm", other)["result"] != "refused":
        raise AssertionError
    peer.revoke(context.actor)
    with pytest.raises(AccessDeniedError):
        trial.reopen("confirm", approval)


def test_unknown_mount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unqualified mount remains visible but cannot receive an executable plan."""
    trial = _Trial.start(tmp_path, 1)
    approval = trial.approval()
    monkeypatch.setattr(
        "codex_session_gc.resources.cleanup.effect._supported", lambda _mount: False
    )
    plan = trial.plan()
    if plan["eligible"] != 0 or "unsupported_filesystem" not in str(_items(plan)[0]["reasons"]):
        raise AssertionError(plan)
    if trial.reopen("confirm", approval)["result"] != "refused" or not trial.files[0].exists():
        raise AssertionError


def test_file_read_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Include the exact limit and never read a large sparse output or its replacement."""
    limit = 64 * 1024
    trial = _Trial.start(tmp_path, 1)
    folder = trial.files[0].parent
    small, large, changed = (folder / name for name in ("small", "large", "changed"))
    for path, size in ((large, 2**31), (small, limit), (changed, limit)):
        with path.open("xb") as output:
            output.truncate(size)
    result = trial.registry.request(
        trial.context,
        "register",
        {
            "request_key": "sizes",
            "group": "sizes",
            "purpose": "size boundary",
            "producer": "job",
            "task": "test",
            "items": [{"path": str(p)} for p in (small, large, changed)],
        },
    )
    trial.group = str(result["group_id"])
    pread = os.pread
    reads = []

    def count(fd: int, size: int, offset: int) -> bytes:
        reads.append((os.fstat(fd).st_ino, size))
        return pread(fd, size, offset)

    monkeypatch.setattr(os, "pread", count)
    plan = trial.plan()
    expected = [(changed.stat().st_ino, limit), (small.stat().st_ino, limit)]
    if (
        reads != expected
        or plan["eligible"] != len(expected)
        or "read_budget_exceeded" not in str(_items(plan)[1]["reasons"])
    ):
        raise AssertionError(plan)
    changed.unlink()
    changed.write_bytes(b"X" * (limit + 1))
    result = trial.reopen(
        "confirm",
        {
            "plan_id": plan["plan_id"],
            "digest": plan["digest"],
            "operation_id": "bounded",
            "confirm": True,
        },
    )
    if (
        result["result"] != "partial"
        or reads != [*expected, expected[1]]
        or small.exists()
        or not large.exists()
        or not changed.exists()
    ):
        raise AssertionError(result)


@pytest.mark.parametrize("count", [1024, 1025])
def test_group_read_budget(tmp_path: Path, count: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Four registration chunks fit. The first excess claim prevents even inventory."""
    trial = _Trial.start(tmp_path, count)
    maximum = 1024
    if count == maximum:
        if trial.plan()["eligible"] != maximum:
            raise AssertionError
        return

    def unexpected(*_args: object) -> None:
        raise AssertionError

    monkeypatch.setattr(
        "codex_session_gc.resources.inventory.registered.RegisteredPlanner.group", unexpected
    )
    with pytest.raises(AccessDeniedError):
        trial.plan()


def _registered_pairs(trial: _Trial) -> list[tuple[object, object]]:
    result: list[tuple[object, object]] = []
    data: Object = {"group_id": trial.group, "limit": 100}
    while True:
        page = trial.registry.request(trial.context, "lookup", data)
        if page["complete"] is not True:
            raise AssertionError(page)
        result.extend((item["path"], item["version_id"]) for item in _items(page))
        if page["cursor"] is None:
            return result
        data["cursor"] = page["cursor"]


@pytest.mark.parametrize("count", [1023, 1024])
def test_group_boundary_pages_match_registration(tmp_path: Path, count: int) -> None:
    """Every name and version appears in order at the supported boundary."""
    trial = _Trial.start(tmp_path, count)
    expected = [(str(path), version_id(path.stat())) for path in trial.files]
    if len(trial.files) != count or len(expected) != count:
        raise AssertionError
    registered = _registered_pairs(trial)
    if len(registered) != count or registered != expected:
        raise AssertionError
    page = trial.plan()
    if page["eligible"] != count or page["total"] != count:
        raise AssertionError(page)
    items = _items(page)
    while page["next_offset"] is not None:
        page = trial.reopen("plan", {"plan_id": page["plan_id"], "offset": page["next_offset"]})
        items.extend(_items(page))
    if len(items) != count or [(item["path"], item["version_id"]) for item in items] != expected:
        raise AssertionError
    if _registered_pairs(trial) != expected:
        raise AssertionError


def test_oversized_registration_has_complete_lookup(tmp_path: Path) -> None:
    """The registered lookup includes the final name of a 1,025-name group."""
    count = 1025
    trial = _Trial.start(tmp_path, count)
    expected = [(str(path), version_id(path.stat())) for path in trial.files]
    if len(trial.files) != count or len(expected) != count:
        raise AssertionError
    registered = _registered_pairs(trial)
    if len(registered) != count or registered != expected:
        raise AssertionError


def test_group_duplicate_boundary_and_order(tmp_path: Path) -> None:
    """Preserve declarations and protected versions across a full plan review."""
    maximum = 1024
    root = tmp_path / "job"
    root.mkdir(mode=0o700)
    (root / "scratch").mkdir(mode=0o700)
    _run(_build, root, maximum - 1)
    files = sorted((root / "scratch").iterdir())
    if len(files) != maximum - 1:
        raise AssertionError
    service = tmp_path / "service"
    service.mkdir()
    registry = _TrialRegistry.create(service / "registry", (service / "images.db",))
    context = registry.provision(Grant("owner", "build", "", frozenset(Right), (root,)))
    declared = [*reversed(files), files[0]]
    group = _register(registry, context, declared)
    registry.request(
        context,
        "decide",
        {"request_key": "hold", "decision": "keep", "version_id": version_id(files[0].stat())},
    )

    trial = _Trial(registry, context, files, group)

    expected = [(str(path), version_id(path.stat())) for path in declared]
    if len(expected) != maximum or _registered_pairs(trial) != expected:
        raise AssertionError
    result = request(registry, context, "plan", {"group_id": group})
    items = _items(result).copy()
    plan_id = result["plan_id"]
    while result["next_offset"] is not None:
        result = request(
            registry, context, "plan", {"plan_id": plan_id, "offset": result["next_offset"]}
        )
        items.extend(_items(result))
    expected_plan = [(str(path), version_id(path.stat())) for path in files]
    if (
        len(items) != maximum - 1
        or [(row["path"], row["version_id"]) for row in items] != expected_plan
        or _registered_pairs(trial) != expected
    ):
        raise AssertionError
    held = items[0]
    if held["decision"] != "retained" or held["reasons"] != ("keep",):
        raise AssertionError(held)


def test_large_file_explicit_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A larger review can opt in without monopolizing the registry during either pass."""
    trial = _Trial.start(tmp_path, 1)
    size = 64 * 1024**2 + 1
    path = trial.files[0].with_suffix(".log")
    with path.open("xb") as stream:
        stream.truncate(size)
    result = trial.registry.request(
        trial.context,
        "register",
        {
            "request_key": "log",
            "group": "log",
            "purpose": "build log",
            "producer": "job",
            "task": "test",
            "items": [{"path": str(path)}],
        },
    )
    trial.group = str(result["group_id"])
    peer = Registry(trial.registry.path)
    pread = os.pread
    total = 0
    chunk = 64 * 1024

    def count(fd: int, length: int, offset: int) -> bytes:
        nonlocal total
        if length > chunk or offset != total % size:
            raise AssertionError
        if not offset:
            with peer.transaction() as db:
                db.execute("SELECT 1")
        total += length
        return pread(fd, length, offset)

    monkeypatch.setattr(os, "pread", count)
    if trial.plan()["eligible"] != 0 or total:
        raise AssertionError
    plan = trial.reopen("plan", {"group_id": trial.group, "read_budget_bytes": size})
    if plan["eligible"] != 1 or total != size:
        raise AssertionError(plan)
    approval: Object = {
        "plan_id": plan["plan_id"],
        "digest": plan["digest"],
        "operation_id": "log",
        "confirm": True,
    }
    confirmed = trial.reopen("confirm", approval)
    if (
        confirmed["result"] != "confirmed"
        or path.exists()
        or confirmed != trial.reopen("confirm", approval)
        or total != 2 * size
    ):
        raise AssertionError(confirmed)

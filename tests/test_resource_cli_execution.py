# Copyright (c) 2026
"""Two independent finished jobs with opposite CLI and stdio handoffs."""

from __future__ import annotations

import asyncio
import fcntl
import json
import multiprocessing
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from codex_session_gc.resources.registry import version_id
from tests.mcp_native_fixture import ROOT, logical_rows, make_home
from tests.test_clients_resources import Clients

if TYPE_CHECKING:
    from collections.abc import Iterator
    from multiprocessing.connection import Connection

    from mcp import ClientSession

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux finished jobs")
type Reply = dict[str, Any]

_COUNT = 1000
_USED = 978
_CANDIDATES = 960
_MARK = "PRIVATE-JOB-BODY"
_OPERATION = {"operation_id": "retire-build"}


def _equal(value: object, expected: object) -> None:
    if value != expected:
        pytest.fail(f"Expected {expected!r}, received {value!r}")


def _supported(path: Path) -> bool:
    descriptor = os.open(path, os.O_PATH)
    try:
        info = Path(f"/proc/self/fdinfo/{descriptor}").read_text()
        mount = next(line.split()[1] for line in info.splitlines() if line.startswith("mnt_id:"))
        rows = Path("/proc/self/mountinfo").read_text().splitlines()
        entry = next(line for line in rows if line.startswith(mount + " "))
        return entry.partition(" - ")[2].split()[0] in {"overlay", "ext4"}
    finally:
        os.close(descriptor)


@dataclass
class Job:
    """Test process owns all names and closes all writers before review."""

    clients: Clients
    paths: list[Path]
    versions: list[str]
    blocks: list[int]
    edited: dict[int, str]

    def manifest(self, start: int, end: int) -> Reply:
        """Return one bounded chunk with known metadata."""
        return {
            "group": "build",
            "producer": "compiler",
            "purpose": "scratch",
            "task": "build",
            "request_key": f"chunk-{start}",
            "items": [
                {"path": str(p), "participant": f"worker-{i % 2}"}
                for i, p in enumerate(self.paths[start:end])
            ],
        }

    def verify(self, results: list[Reply]) -> None:
        """Check every ordinal, name, generation and observed allocation."""
        _equal(len(results), _CANDIDATES)
        for i, item in enumerate(results):
            _equal(
                (item["index"], item["version_id"], item["state"]),
                (i, self.versions[i], "refused" if i == 0 else "confirmed"),
            )
            if i:
                _equal(
                    item["evidence"],
                    "names_removed=1 links_remaining=0 "
                    f"allocated_blocks_before={self.blocks[i]} recovered_bytes=unknown",
                )
        survivors = [self.paths[0], *self.paths[960:990]]
        _equal(sorted(self.paths[0].parent.iterdir()), survivors)
        for path in survivors:
            index = self.paths.index(path)
            _equal(version_id(path.stat()), self.edited.get(index, self.versions[index]))
            suffix = "-edited" if index in self.edited else ""
            _equal(path.read_text(), f"{_MARK}-{index}{suffix}")
        _equal((self.clients.database.parent / "session").read_text(), _MARK)
        _equal((self.clients.root / "unrelated").read_text(), _MARK)
        for path in self.clients.database.parent.glob("registry*"):
            if _MARK.encode() in path.read_bytes():
                pytest.fail("Private body in registry")


@pytest.fixture
def job(tmp_path: Path) -> Job:
    """Start a finished build with one thousand outputs."""
    return _build(tmp_path, _COUNT)


def _build(tmp_path: Path, count: int) -> Job:
    """Create a private job with no independent writers or open handles."""
    if not _supported(tmp_path):
        pytest.skip("Finished job trial requires OverlayFS or ext4")
    service = tmp_path / "service"
    service.mkdir()
    (service / "session").write_text(_MARK)
    root = tmp_path / "job"
    root.mkdir(mode=0o700)
    scratch = root / "out"
    scratch.mkdir(mode=0o700)
    (root / "unrelated").write_text(_MARK)
    paths = [scratch / f"{i:04}" for i in range(count)]
    for i, path in enumerate(paths):
        path.write_text(f"{_MARK}-{i}")
    clients = Clients(service / "registry", root)
    clients.cli("init")
    clients.grant(
        "writer",
        "atlas",
        "observe",
        "register",
        "protect",
        "administer",
        "remove",
        "finished_outputs",
    )
    clients.grant("peer", "birch", "register", "protect", "observe")
    clients.grant("observer", "atlas", "observe")
    return Job(
        clients,
        paths,
        [version_id(p.stat()) for p in paths],
        [p.stat().st_blocks for p in paths],
        {},
    )


async def _call(session: ClientSession, action: str, data: Reply) -> Reply:
    result = await session.call_tool("resource_" + action, {"data": data})
    if result.is_error or result.structured_content is None:
        pytest.fail(str(result.content))
    if _MARK in json.dumps(result.structured_content) or _MARK in str(result.content):
        pytest.fail("Private body in transport")
    return dict(result.structured_content)


async def _register(job: Job, session: ClientSession, *, via_sdk: bool) -> Reply:
    group: Reply = {}
    for start in range(0, _COUNT, 250):
        manifest = {
            **job.manifest(start, start + 250),
            **group,
            "chunked": True,
            "unchecked": _COUNT - start - 250,
        }
        reply = (
            await _call(session, "register", manifest)
            if via_sdk
            else job.clients.cli("register", data=manifest)
        )
        _equal(reply["rejected"], [])
        _equal([a["version_id"] for a in reply["accepted"]], job.versions[start : start + 250])
        group = {"group_id": reply["group_id"]}
    completion = {**group, "request_key": "done"}
    if via_sdk:
        await _call(session, "complete", completion)
    else:
        job.clients.cli("complete", data=completion)
    job.clients.cli("register", actor="peer", data=job.manifest(0, 1))
    for index in range(960, 985):
        decision = {
            "request_key": f"protect-{index}",
            "version_id": job.versions[index],
            "decision": "keep",
        }
        if index >= _USED:
            decision.update(decision="use", task="concurrent")
        await _call(session, "decide", decision)
    return group


async def _pages(session: ClientSession, action: str, selector: Reply, first: Reply) -> list[Reply]:
    items: list[Reply] = first["items"].copy()
    page = first
    while page["next_offset"] is not None:
        _equal(page["next_offset"], len(items))
        page = await _call(session, action, {**selector, "offset": len(items)})
        items.extend(page["items"])
    return items


async def _review(job: Job, session: ClientSession, plan: Reply) -> Reply:
    _equal((plan["total"], plan["eligible"]), (_COUNT, _CANDIDATES))
    key = {"plan_id": plan["plan_id"]}
    _equal(await _call(session, "plan", key), plan)
    entries = await _pages(session, "plan", key, plan)
    _equal([e["path"] for e in entries], list(map(str, job.paths)))
    _equal([e["registered_versions"] for e in entries], [[v] for v in job.versions])
    _equal([e["version_id"] for e in entries if e["decision"] == "candidate"], job.versions[:960])
    for i in range(960, 985):
        if ("keep" if i < _USED else "use") not in entries[i]["reasons"]:
            pytest.fail(str(entries[i]))
    _equal([e["reasons"] for e in entries[985:]], [["changed"]] * 5 + [["absent"]] * 10)
    query = {"filters": {"protected": True}, "limit": 5}
    local = job.clients.cli("query", data=query)
    remote = await _call(session, "query", query)
    for field in ("items", "totals", "membership_digest"):
        _equal(local[field], remote[field])
    approval = {**key, **_OPERATION, "digest": plan["digest"], "confirm": True}
    job.clients.cli("confirm", actor="observer", data=approval, error=True)
    job.clients.cli("confirm", data={**approval, "confirm": False}, error=True)
    job.clients.cli(
        "decide",
        actor="peer",
        data={
            "request_key": "late",
            "decision": "use",
            "task": "publish",
            "version_id": job.versions[0],
        },
    )
    return approval


@pytest.mark.parametrize("sdk_confirm", [False, True])
def test_finished_job(job: Job, *, sdk_confirm: bool) -> None:
    """Approve exactly 960 candidates, protect one late and reopen the attempt."""

    async def scenario() -> list[Reply]:
        async with job.clients.sdk() as session:
            group = await _register(job, session, via_sdk=sdk_confirm)
        await asyncio.to_thread(_retire_missing, job)
        async with job.clients.sdk() as session:
            plan = (
                job.clients.cli("plan", data=group)
                if sdk_confirm
                else await _call(session, "plan", group)
            )
            approval = await _review(job, session, plan)
            result = (
                await _call(session, "confirm", approval)
                if sdk_confirm
                else job.clients.cli("confirm", data=approval)
            )
        _equal(result["result"], "partial")
        job.clients.cli("status", actor="peer", data=_OPERATION, error=True)
        async with job.clients.sdk() as session:
            _equal(
                job.clients.cli("status", data=_OPERATION),
                await _call(session, "status", _OPERATION),
            )
            replay = (
                job.clients.cli("confirm", data=approval)
                if sdk_confirm
                else await _call(session, "confirm", approval)
            )
            _equal(replay, result)
            return await _pages(session, "status", _OPERATION, result)

    job.verify(asyncio.run(asyncio.wait_for(scenario(), timeout=900)))
    report = job.clients.cli("lookup", data={"version_id": job.versions[960]})
    _equal(report["items"][0]["keep"], expected=True)
    _equal(report["items"][0]["path"], str(job.paths[960]))


def _retire_missing(job: Job) -> None:
    for index in range(985, 990):
        path = job.paths[index]
        path.write_text(f"{_MARK}-{index}-edited")
        job.edited[index] = version_id(path.stat())
    for path in job.paths[990:]:
        path.unlink()


def test_unaccounted_alias(tmp_path: Path) -> None:
    """An additional service name withholds the entire manifest."""
    job = _build(tmp_path, 2)
    alias = job.clients.database.parent / "image.db"
    alias.hardlink_to(job.paths[0])
    reply = job.clients.cli("register", data=job.manifest(0, 2))
    _equal(len(reply["accepted"]), 2)
    job.clients.cli("plan", data={"group_id": reply["group_id"]}, error=True)
    _equal((alias.samefile(job.paths[0]), alias.stat().st_nlink), (True, 2))
    _equal(job.paths[1].read_text(), f"{_MARK}-1")


def _stop(clients: Clients, approval: Reply, point: str) -> None:
    unlink = os.unlink

    def interrupt(name: str, *, dir_fd: int) -> None:
        if point == "after":
            unlink(name, dir_fd=dir_fd)
        os._exit(27)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "unlink", interrupt)
        clients.cli("confirm", data=approval)


def _interrupt(job: Job, approval: Reply, point: str) -> None:
    worker = multiprocessing.get_context("spawn").Process(
        target=_stop,
        args=(job.clients, approval, point),
    )
    worker.start()
    try:
        worker.join(60)
        _equal(worker.exitcode, 27)
    finally:
        if worker.is_alive():
            worker.kill()
            worker.join(15)
        worker.close()


@pytest.mark.parametrize("point", ["before", "after"])
def test_interrupted_cli_reopened_by_sdk(tmp_path: Path, point: str) -> None:
    """Lose the CLI at the effect, recover through a new SDK process and replay."""
    job = _build(tmp_path, 2)
    local = job.clients.cli
    group = local("register", data=job.manifest(0, 2))
    plan = local("plan", data={"group_id": group["group_id"]})
    approval = {**_OPERATION, "plan_id": plan["plan_id"], "digest": plan["digest"], "confirm": True}
    _interrupt(job, approval, point)
    pending = local("status", data=_OPERATION)
    _equal([r["state"] for r in pending["items"]], ["uncertain", "unattempted"])
    verify = {**_OPERATION, "index": 0, "version_id": job.versions[0]}

    async def recover() -> None:
        async with job.clients.sdk("observer") as reader:
            tools = {tool.name for tool in (await reader.list_tools()).tools}
            _equal(tools.intersection({"resource_confirm", "resource_reconcile"}), set())
            _equal(await _call(reader, "status", _OPERATION), pending)
            refused = await reader.call_tool("resource_confirm", {"data": approval})
            _equal(refused.is_error, expected=True)
        async with job.clients.sdk() as session:
            _equal(await _call(session, "confirm", approval), pending)
            if point == "before":
                reconciled = await _call(session, "reconcile", verify)
                _equal(reconciled["items"][0]["state"], "refused")
            else:
                refused = await session.call_tool("resource_reconcile", {"data": verify})
                _equal(refused.is_error, expected=True)

    asyncio.run(asyncio.wait_for(recover(), timeout=180))
    final = local("status", data=_OPERATION)
    _equal(final["items"][0]["state"], "refused" if point == "before" else "uncertain")
    _equal(local("confirm", data=approval), final)
    _equal(job.paths[0].exists(), point == "before")
    _equal(version_id(job.paths[1].stat()), job.versions[1])


def test_decisions_and_query_pages(tmp_path: Path) -> None:
    """Share decisions, due dates and a caller-bound filtered cursor after restart."""
    job = _build(tmp_path, 3)
    local = job.clients.cli
    local("register", data=job.manifest(0, 3))
    target = job.versions[2]
    query = {
        "filters": {"protected": True},
        "sort": "path",
        "limit": 1,
        "fields": ["version_id", "path"],
    }

    async def review() -> None:
        async with job.clients.sdk() as session:
            for index, version in enumerate(job.versions[:2]):
                decisions: list[Reply] = [
                    {"decision": "annotate", "purpose": "protected report"},
                    {"decision": "keep"},
                    {"decision": "use", "task": "publish"},
                    {"decision": "release", "task": "publish"},
                    {"decision": "review", "review_at": "2030-01-01T00:00:00Z"},
                    {"decision": "successor", "target": target, "reproduction": "build-1"},
                ]
                for decision in decisions:
                    data = {
                        "version_id": version,
                        "request_key": f"{index}-{decision['decision']}",
                        **decision,
                    }
                    if index:
                        local("decide", data=data)
                    else:
                        await _call(session, "decide", data)
                selector = {"version_id": version}
                row = local("lookup", data=selector)
                _equal(await _call(session, "lookup", selector), row)
                item = row["items"][0]
                _equal((item["keep"], item["purpose"]), (True, "protected report"))
                _equal([r["kind"] for r in item["relationships"]], ["successor"])
            due = {"before": "2031-01-01T00:00:00Z"}
            _equal(
                [i["version_id"] for i in (await _call(session, "due", due))["items"]],
                job.versions[:2],
            )
        first = local("query", data=query)
        _equal(first["totals"]["count"], 2)
        _equal(first["items"][0]["version_id"], job.versions[0])
        continuation = {**query, "cursor": first["cursor"]}
        local("query", actor="peer", data=continuation, error=True)
        async with job.clients.sdk() as session:
            second = await _call(session, "query", continuation)
            _equal(second["items"][0]["version_id"], job.versions[1])
            _equal(second["totals"], first["totals"])
            _equal(second["cursor"], None)

    asyncio.run(asyncio.wait_for(review(), timeout=180))


def _append_rollout(path: Path, channel: Connection) -> None:
    locks = path.parents[1] / "thread-writer-locks"
    with (locks / f"{ROOT}.lock").open("a") as lock, path.open("ab") as stream:
        with (locks / ".coordination.lock").open("a") as coordinator:
            fcntl.flock(coordinator, fcntl.LOCK_EX)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for ordinal in range(2, 5):
            if not channel.poll(60):
                raise TimeoutError
            text = channel.recv()
            payload = {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            }
            row = {
                "timestamp": "2026-06-01T00:00:00Z",
                "ordinal": ordinal,
                "type": "response_item",
                "payload": payload,
            }
            stream.write(json.dumps(row).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
            channel.send(ordinal)


@contextmanager
def _writer(writer: Path) -> Iterator[Connection]:
    context = multiprocessing.get_context("spawn")
    local_end, peer_end = context.Pipe()
    worker = context.Process(target=_append_rollout, args=(writer, peer_end))

    with local_end, peer_end:
        worker.start()
        try:
            yield local_end
            worker.join(30)
            _equal(worker.exitcode, 0)
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join(15)
            worker.close()


def test_session_writer_during_resource_removal(tmp_path: Path) -> None:
    """An independent rollout writer retains its file and lock across both effects."""
    job = _build(tmp_path, 2)
    home = job.clients.database.parent / "neighbor"
    paths = make_home(home)
    rows = logical_rows(home)
    original = {key: path.read_bytes() for key, path in paths.items()}
    writer = paths[ROOT]
    local = job.clients.cli
    registered = local("register", data=job.manifest(0, 2))
    plan = local("plan", data={"group_id": registered["group_id"]})
    approval = {**_OPERATION, "plan_id": plan["plan_id"], "digest": plan["digest"], "confirm": True}
    unlink = os.unlink
    observed = []

    def check_session() -> None:
        _equal(logical_rows(home), rows)
        for key, path in paths.items():
            if key != ROOT:
                _equal(path.read_bytes(), original[key])

    def write(text: str, ordinal: int) -> None:
        local_end.send(text)
        if not local_end.poll(30):
            pytest.fail("Writer did not respond")
        _equal(local_end.recv(), ordinal)
        check_session()

    def checked_unlink(name: str, *, dir_fd: int) -> None:
        unlink(name, dir_fd=dir_fd)
        observed.append(name)
        if len(observed) == 1:
            _equal(job.paths[1].exists(), expected=True)
            write("during", 3)

    with _writer(writer) as local_end:
        write("before", 2)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(os, "unlink", checked_unlink)
            reply = local("confirm", data=approval)
        _equal([r["state"] for r in reply["items"]], ["confirmed", "confirmed"])
        write("after", 4)
    _equal(observed, [p.name for p in job.paths])
    _equal(list(job.paths[0].parent.iterdir()), [])
    payload = writer.read_bytes()
    _equal(payload[: len(original[ROOT])], original[ROOT])
    messages = [
        json.loads(line)["payload"]["content"][0]["text"]
        for line in payload[len(original[ROOT]) :].splitlines()
    ]
    _equal(messages, ["before", "during", "after"])

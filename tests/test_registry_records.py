# Copyright (c) 2026
"""Independent project launches using the same durable registry."""

from __future__ import annotations

import json
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.registry import (
    Registry,
    RegistryError,
    dispatch_version,
    group_items,
    guard,
    mark_removed,
    no_hidden_claims,
    reserve_version,
    settle_version,
    version_id,
    visible,
    visible_versions,
)

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext

type Result = dict[str, Any]


def _equal(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"{actual!r} differs from {expected!r}")


@dataclass(frozen=True)
class Project:
    """One operator-provisioned launch."""

    registry: Registry
    context: AccessContext
    root: Path

    def call(self, action: str, **data: object) -> Result:
        """Issue a client request."""
        return self.registry.request(self.context, action, data)

    def manifest(self, *names: str, **options: object) -> Result:
        """Register files from this project."""
        data: Result = {
            "request_key": "batch",
            "group": "run",
            "task": "build",
            "purpose": "draft",
            "producer": "project",
            "items": [{"path": str(self.root / name)} for name in names],
        }
        return self.call("register", **{**data, **options})

    def decide(self, decision: str, version: str, **options: object) -> Result:
        """Make an attributed project decision."""
        return self.call(
            "decide",
            decision=decision,
            version_id=version,
            request_key=json.dumps([decision, version, options]),
            **options,
        )

    def record(self, version: str) -> Result:
        """Read the first claim for a version."""
        result: Result = self.call("lookup", version_id=version)["items"][0]
        return result

    def other(self, project: str = "birch") -> Project:
        """Grant another project access to the same paths."""
        context = self.registry.provision(
            Grant(project, project, "", frozenset(Right), (self.root,))
        )
        return Project(self.registry, context, self.root)


@pytest.fixture
def atlas(tmp_path: Path) -> Project:
    """Initialize a registry with separate project and service locations."""
    state = tmp_path / "state"
    state.mkdir()
    root = tmp_path / "work"
    root.mkdir()
    for name in ("report", "one", "two"):
        (root / name).write_text("private-file-content")
    registry = Registry.create(state / "db", (root / "logs",))
    grant = Grant("writer", "atlas", "", frozenset(Right), (root,), frozenset({"selected"}))
    return Project(registry, registry.provision(grant), root)


def test_manifest_partial_replay_and_finalize(atlas: Project) -> None:
    """An unfinished request remains blocked across restart and altered replay."""
    first = atlas.manifest("report", "absent", chunked=True, unchecked=1)
    group = first["group_id"]
    version = first["accepted"][0]["version_id"]
    _equal(first["rejected"], [{"index": 1, "reason": "invalid_or_unavailable"}])
    _equal(first["unchecked"], 1)
    restarted = replace(atlas, registry=Registry(atlas.registry.path))
    _equal(restarted.manifest("report", "absent", chunked=True, unchecked=1), first)
    with pytest.raises(RegistryError):
        restarted.manifest("report", chunked=True, unchecked=1)
    _equal(restarted.record(version)["reasons"], ["incomplete"])
    with pytest.raises(RegistryError):
        restarted.call("complete", group_id=group, request_key="finish")
    with atlas.registry.read() as db, pytest.raises(AccessDeniedError):
        list(group_items(db, atlas.context, group))
    second = restarted.manifest("one", request_key="more", group_id=group)
    _equal(second["complete"], expected=False)
    restarted.call("complete", group_id=group, request_key="finish")
    with atlas.registry.read() as db:
        paths = [r["path"] for r in group_items(db, atlas.context, group)]
    _equal(paths, [str(atlas.root / name) for name in ("report", "one")])
    _equal(restarted.record(version)["blocked"], expected=False)
    _equal(atlas.manifest("report", "absent", chunked=True, unchecked=1), first)


def test_facts_corrections_and_no_content(atlas: Project) -> None:
    """Different tasks share one version with separately attributed facts."""
    first = atlas.manifest("report")
    version = first["accepted"][0]["version_id"]
    atlas.manifest("report", request_key="also", task="verify")
    atlas.decide("annotate", version, purpose="release", tags=["ready"])
    claims = atlas.call("lookup", version_id=version)["items"]
    _equal([c["task"] for c in claims], ["build", "verify"])
    _equal([c["purpose"] for c in claims], ["release", "release"])
    for source, kind in (
        ("intent", "execution"),
        ("tool_result", "read"),
        ("observation", "missing"),
    ):
        atlas.decide(
            "fact",
            version,
            source=source,
            kind=kind,
            session="selected",
            participant="editor",
            call="attempt",
            occurred_at="2020-01-01T12:00:00Z",
        )
    with pytest.raises(RegistryError):
        atlas.decide("fact", version, source="intent", kind="execution", command="private-command")
    with pytest.raises(AccessDeniedError):
        atlas.decide("fact", version, source="claim", kind="edit", session="foreign")
    events = atlas.call("events", version_id=version)["items"]
    _equal(events[0]["purpose"], "draft")
    info = (atlas.root / "report").stat()
    blocks = getattr(info, "st_blocks", None)
    _equal(events[1]["logical_bytes"], info.st_size)
    _equal(events[1]["allocated_bytes"], blocks * 512 if blocks is not None else None)
    _equal(events[-1]["kind"], "missing")
    _equal(events[-1]["occurred_at"], "2020-01-01T12:00:00.000000+00:00")
    _equal(len({event["event_key"] for event in events}), len(events))
    _equal(events[-1]["actor"], "writer")
    content = atlas.registry.path.read_bytes()
    if b"private-file-content" in content or b"private-command" in content:
        pytest.fail("Unexpected private data")


def test_isolated_holds_and_transfer(atlas: Project) -> None:
    """A transfer cannot clear independent use, hidden consumers or Keep."""
    a = atlas.manifest("report")["accepted"][0]["version_id"]
    birch = atlas.other()
    with pytest.raises(AccessDeniedError):
        birch.record(a)
    b = birch.manifest("report")["accepted"][0]["version_id"]
    _equal(a, b)
    birch.decide("use", b, task="confidential")
    atlas.decide("use", a, task="review")
    atlas.decide("release", a, task="review")
    _equal(atlas.record(a)["reasons"], ["protected"])
    _equal(atlas.record(a)["relationships"], [])
    atlas.decide("keep", a)
    atlas.manifest("report", request_key="fresh")
    atlas.decide("transfer", a, project="birch")
    _equal(atlas.record(a)["reasons"], ["transfer_pending", "keep", "protected"])
    birch.decide("accept", b)
    birch.decide("release", b, task="confidential")
    with atlas.registry.transaction() as db:
        db.execute("REINDEX")
    _equal(birch.record(a)["reasons"], ["protected"])
    atlas.decide("unkeep", a)
    _equal(birch.record(a)["reasons"], [])
    _equal(atlas.record(a)["reasons"], ["not_owner"])


def test_cycles_and_conflicting_successors(atlas: Project) -> None:
    """A dispute remains visible while the dependency cycle is broken."""
    items = atlas.manifest("report", "one", "two")["accepted"]
    a, b, c = [i["version_id"] for i in items]
    atlas.decide("depend", a, target=b)
    atlas.decide("depend", b, target=a)
    _equal(atlas.record(a)["cycle"], expected=True)
    _equal(atlas.record(b)["reasons"], ["dependency"])
    atlas.decide("successor", a, target=b, reproduction="recipe-a")
    atlas.decide("successor", a, target=c, reproduction="recipe-b")
    atlas.decide("dispute", a, target=c)
    atlas.decide("unlink", b, target=a)
    record = atlas.record(a)
    _equal(record["cycle"], expected=False)
    _equal(record["reasons"], ["disputed"])
    _equal(
        sorted(
            link["reproduction"] for link in record["relationships"] if link["kind"] == "successor"
        ),
        ["recipe-a", "recipe-b"],
    )
    _equal(atlas.record(c)["relationships"][0]["version_id"], a)


def test_group_postponement_and_permissions(atlas: Project) -> None:
    """A new date changes the due list, with no automatic disposition."""
    group = atlas.manifest("one", "two", review_at="2022-01-01T12:00:00Z")["group_id"]
    cutoff = "2023-01-01T00:00:00Z"
    _equal(len(atlas.call("due", before=cutoff)["items"]), 2)
    atlas.call(
        "decide",
        decision="review",
        review_at="2025-01-01T00:00:00Z",
        group_id=group,
        request_key="later",
    )
    _equal(atlas.call("due", before=cutoff)["items"], [])
    atlas.call("decide", decision="keep", group_id=group, request_key="protect")
    actor = atlas.registry.provision(
        Grant("peer", "atlas", "", frozenset({Right.PROTECT}), (atlas.root,))
    )
    with pytest.raises(AccessDeniedError):
        atlas.registry.request(
            actor, "decide", {"decision": "unkeep", "group_id": group, "request_key": "clear"}
        )
    _equal([item["keep"] for item in atlas.call("lookup", group_id=group)["items"]], [True, True])


def test_aliases_services_and_replacement(atlas: Project) -> None:
    """Only real, permitted paths acquire a binding and aliases remain held."""
    path = atlas.root / "one"
    os.link(path, atlas.root / "alias")
    (atlas.root / "shortcut").symlink_to(path)
    (atlas.root / "logs").mkdir()
    (atlas.root / "logs" / "secret").touch()
    batch = atlas.manifest("one", "alias", "shortcut", "logs/secret", "../state/db")
    first, second = batch["accepted"]
    _equal(first["version_id"], second["version_id"])
    _equal(first["resource_id"], second["resource_id"])
    _equal(atlas.record(first["version_id"])["reasons"], ["ambiguous"])
    _equal([i["index"] for i in batch["rejected"]], [2, 3, 4])
    (atlas.root / "two").replace(path)
    fresh = atlas.manifest("one", request_key="replaced")["accepted"][0]
    _equal(fresh["resource_id"], first["resource_id"])
    _equal(fresh["version_id"], version_id(path.stat()))
    if fresh["version_id"] == first["version_id"]:
        pytest.fail("Replacement reused a version")


def test_cursor_and_revocation(atlas: Project) -> None:
    """Only a live grant with a current page can read the continuation."""
    group = atlas.manifest("one", "two")["group_id"]
    page = atlas.call("lookup", group_id=group, limit=1)
    _equal(atlas.call("lookup", group_id=group, limit=1), page)
    cursor = page["cursor"]
    with pytest.raises(AccessDeniedError):
        atlas.other().call("lookup", group_id=group, limit=1, cursor=cursor)
    version = page["items"][0]["version_id"]
    atlas.decide("keep", version)
    with pytest.raises(AccessDeniedError):
        atlas.call("lookup", group_id=group, limit=1, cursor=cursor)
    atlas.registry.revoke(atlas.context.actor)
    with pytest.raises(AccessDeniedError):
        atlas.call("discover")
    with atlas.registry.read() as db, pytest.raises(AccessDeniedError):
        visible(db, atlas.context, version)


def _process_decision(project: Project, version: str, decision: str) -> None:
    options = {"task": "audit"} if decision == "use" else {}
    project.decide(decision, version, **options)


def test_process_order_and_retired_version(atlas: Project) -> None:
    """Two simultaneous writers leave both holds in place after restart."""
    version = atlas.manifest("report")["accepted"][0]["version_id"]
    path = atlas.root / "report"
    with ProcessPoolExecutor(
        max_workers=2, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        futures = [pool.submit(_process_decision, atlas, version, d) for d in ("use", "keep")]
        for future in futures:
            future.result(timeout=30)
    with Registry(atlas.registry.path).transaction() as db:
        _equal(guard(db, atlas.context, version, path).reasons, ("keep", "use"))
        with pytest.raises(AccessDeniedError):
            mark_removed(db, atlas.context, version, path)
    atlas.decide("unkeep", version)
    atlas.decide("release", version, task="audit")
    with atlas.registry.transaction() as db:
        path.unlink()
        mark_removed(db, atlas.context, version, path)
    with pytest.raises(AccessDeniedError):
        atlas.decide("use", version, task="late")


def test_schema_refusal_and_atomicity(atlas: Project) -> None:
    """Never reinitialize a newer database or publish a partial claim."""
    with pytest.raises(AccessDeniedError):
        atlas.manifest(
            items=[
                {"path": str(atlas.root / "one")},
                {"path": str(atlas.root / "two"), "session": "unauthorized"},
            ]
        )
    with atlas.registry.transaction() as db:
        _equal(db.execute("SELECT count(*) FROM claims").fetchone(), (0,))
        db.execute("UPDATE registry_config SET schema_version=2")
    with pytest.raises(RegistryError):
        atlas.call("discover")
    with pytest.raises(RegistryError):
        Registry(atlas.registry.path)


def test_large_relationship_sets(atlas: Project) -> None:
    """Every active use is available without expanding the inline response."""
    version = atlas.manifest("report")["accepted"][0]["version_id"]
    tasks = [f"task-{n:02}" for n in range(21)]
    for task in tasks:
        atlas.decide("use", version, task=task)
    _equal(atlas.record(version)["more"], expected=True)
    query: Result = {"version_id": version, "relationships": True, "limit": 13}
    first = atlas.call("lookup", **query)
    second = atlas.call("lookup", **query, cursor=first["cursor"])
    _equal([r["task"] for r in first["items"] + second["items"]], tasks)
    _equal(second["cursor"], None)


def test_restricted_view_and_regeneration(atlas: Project) -> None:
    """A second grant with limited paths cannot replay a broader response."""
    root = atlas.root / "limited"
    root.mkdir()
    (root / "local").touch()
    registered = atlas.manifest("one", "limited/local", review_at="2020-01-01T00:00:00Z")
    grant = Grant("peer", "atlas", "", frozenset(Right), (root,))
    peer = replace(atlas, context=atlas.registry.provision(grant))
    with pytest.raises(AccessDeniedError):
        peer.manifest("one", "limited/local", review_at="2020-01-01T00:00:00Z")
    with pytest.raises(AccessDeniedError):
        peer.call("lookup", group_id=registered["group_id"])
    limited = peer.call("due", before="2021-01-01T00:00:00Z")
    _equal([item["path"] for item in limited["items"]], [str(root / "local")])
    path = atlas.root / "one"
    old = registered["accepted"][0]
    atlas.decide("keep", old["version_id"])
    path.write_text("replacement over the same inode")
    new = atlas.manifest("one", request_key="fresh")["accepted"][0]
    _equal(new["resource_id"], old["resource_id"])
    _equal(atlas.record(new["version_id"])["reasons"], ["ambiguous"])
    _equal(atlas.record(old["version_id"])["keep"], expected=True)


def _submit(project: Project) -> Result:
    return project.manifest("report")


def _expect_revocation(project: Project) -> None:
    with pytest.raises(AccessDeniedError):
        _submit(project)


def test_concurrent_replay_and_revocation(atlas: Project) -> None:
    """Independent processes reuse one durable reply and check the latest grant."""
    with ProcessPoolExecutor(
        max_workers=2, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        futures = [pool.submit(_submit, atlas) for _ in range(2)]
        first, second = [f.result(timeout=30) for f in futures]
        _equal(first, second)
        _equal(len(atlas.call("lookup", group_id=first["group_id"])["items"]), 1)
        atlas.registry.revoke(atlas.context.actor)
        pool.submit(_expect_revocation, atlas).result(timeout=30)


def test_group_and_replay_recheck_all_claims(atlas: Project) -> None:
    """A restricted claim outside the group still restricts that version."""
    context = atlas.registry.provision(
        Grant("limited", "atlas", "", frozenset(Right), (atlas.root,))
    )
    limited = replace(atlas, context=context)
    batch = limited.manifest("one", "two")
    partial = limited.manifest("one", chunked=True, request_key="partial")
    version = batch["accepted"][0]["version_id"]
    fact: Result = {
        "request_key": "fact",
        "decision": "fact",
        "kind": "read",
        "source": "claim",
        "session": "selected",
        "version_id": version,
    }
    atlas.call("decide", **fact)
    with pytest.raises(AccessDeniedError):
        limited.call("decide", **fact)
    atlas.manifest(
        request_key="restricted", items=[{"path": str(atlas.root / "one"), "session": "selected"}]
    )
    with pytest.raises(AccessDeniedError):
        limited.call("lookup", group_id=batch["group_id"])
    with pytest.raises(AccessDeniedError):
        limited.manifest("one", "two")
    with pytest.raises(AccessDeniedError):
        limited.call("complete", group_id=partial["group_id"], request_key="finish")
    with atlas.registry.read() as db:
        with pytest.raises(AccessDeniedError):
            list(group_items(db, context, batch["group_id"]))
        _equal(visible_versions(db, context, (version,)), expected=False)
        _equal(no_hidden_claims(db, context, (version,)), expected=False)
        _equal(visible_versions(db, context, ("missing",)), expected=False)
        _equal(no_hidden_claims(db, context, ("missing",)), expected=True)


def test_retired_source_can_release_dependency(atlas: Project) -> None:
    """A retired source cannot acquire obligations, but its existing edges are releasable."""
    a, b = [item["version_id"] for item in atlas.manifest("one", "two")["accepted"]]
    atlas.decide("depend", a, target=b)
    path = atlas.root / "one"
    with atlas.registry.transaction() as db:
        path.unlink()
        mark_removed(db, atlas.context, a, path)
    _equal(atlas.record(b)["reasons"], ["dependency"])
    atlas.decide("unlink", a, target=b)
    _equal(atlas.record(b)["reasons"], [])
    with pytest.raises(AccessDeniedError):
        atlas.call("decide", request_key="again", decision="depend", version_id=a, target=b)


def _crash(registry: Registry) -> None:
    with registry.transaction() as db:
        db.execute("PRAGMA cache_size=1")
        db.execute("DELETE FROM grants")
        db.execute("CREATE TABLE spill(data BLOB)")
        db.execute("INSERT INTO spill VALUES(zeroblob(1048576))")
        os._exit(0)


def test_existing_registry_recovers_hot_journal(atlas: Project) -> None:
    """Force dirty SQLite pages to disk before losing the writer process."""
    path = atlas.registry.path
    child = multiprocessing.get_context("spawn").Process(target=_crash, args=(atlas.registry,))
    child.start()
    child.join(30)
    if child.is_alive():
        child.kill()
        child.join()
        pytest.fail("Crash writer did not exit")
    _equal(child.exitcode, 0)
    journal = path.with_name(path.name + "-journal")
    if not journal.read_bytes().startswith(bytes.fromhex("d9d505f920a163d7")):
        pytest.fail("Expected a hot rollback journal")
    _equal(Registry(path).launch("writer"), atlas.context)
    _equal(journal.exists(), expected=False)


def test_acquisition_barrier(atlas: Project) -> None:
    """A durable reservation outlives the writer until a conclusive outcome."""
    a, b = [item["version_id"] for item in atlas.manifest("one", "two")["accepted"]]
    with atlas.registry.transaction() as db:
        reserve_version(db, a)
    restarted = replace(atlas, registry=Registry(atlas.registry.path))
    with pytest.raises(AccessDeniedError):
        restarted.decide("use", a, task="late")
    with pytest.raises(AccessDeniedError):
        restarted.decide("depend", b, target=a)
    with pytest.raises(AccessDeniedError):
        restarted.manifest("one", request_key="another")
    with restarted.registry.transaction() as db:
        settle_version(db, a, removed=False)
    restarted.decide("use", a, task="late")
    restarted.decide("release", a, task="late")
    with atlas.registry.transaction() as db:
        reserve_version(db, a)
        settle_version(db, a, removed=True)
    with pytest.raises(AccessDeniedError):
        restarted.decide("use", a, task="after")


def test_shared_cycle_budget(atlas: Project) -> None:
    """A page may not silently conclude a long dependency chain is acyclic."""
    names = [str(n) for n in range(128)]
    for name in names:
        (atlas.root / name).touch()
    batch = atlas.manifest(*names)
    versions = [item["version_id"] for item in batch["accepted"]]
    for a, b in pairwise(versions):
        atlas.decide("depend", a, target=b)
    page = atlas.call("lookup", group_id=batch["group_id"], limit=25)
    _equal([r["cycle"] for r in page["items"]], [None] * 25)
    _equal(atlas.record(versions[-1])["cycle"], expected=False)


def test_pending_keep_and_worker_scope(atlas: Project) -> None:
    """A failed worker leaves a visible barrier and group Keep rolls back in full."""
    batch = atlas.manifest("one", "two")
    a, b = [item["version_id"] for item in batch["accepted"]]
    path = atlas.root / "two"
    with atlas.registry.transaction() as db:
        reserve_version(db, b)

    def lose_reply() -> None:
        with atlas.registry.transaction() as db:
            _equal(guard(db, atlas.context, b, path).reasons, ("reserved",))
            with dispatch_version(db, atlas.context, b):
                _equal(guard(db, atlas.context, b, path).blocked, expected=False)
                _equal(
                    guard(db, atlas.context, b, path, right=Right.OBSERVE).reasons, ("reserved",)
                )
                path.unlink()
                mark_removed(db, atlas.context, b, path)
                raise RuntimeError

    with pytest.raises(RuntimeError):
        lose_reply()
    _equal(atlas.record(b)["reasons"], ["reserved"])
    with pytest.raises(AccessDeniedError):
        atlas.decide("keep", b)
    with pytest.raises(AccessDeniedError):
        atlas.call("decide", group_id=batch["group_id"], decision="keep", request_key="group-keep")
    _equal(atlas.record(a)["keep"], expected=False)
    with atlas.registry.transaction() as db:
        settle_version(db, b, removed=True)
    _equal(atlas.record(b)["reasons"], ["removed"])


def test_worker_cannot_ignore_earlier_hold(atlas: Project) -> None:
    """The dispatch exception is specific to the current reservation."""
    version = atlas.manifest("one")["accepted"][0]["version_id"]
    atlas.decide("keep", version)
    with atlas.registry.transaction() as db:
        reserve_version(db, version)
        path = atlas.root / "one"
        with dispatch_version(db, atlas.context, version):
            _equal(guard(db, atlas.context, version, path).reasons, ("keep",))
        _equal(guard(db, atlas.context, version, path).reasons, ("reserved", "keep"))
        settle_version(db, version, removed=False)
    _equal(atlas.record(version)["reasons"], ["keep"])

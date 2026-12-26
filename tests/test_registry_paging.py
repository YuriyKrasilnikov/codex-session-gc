# Copyright (c) 2026
"""Durable registry continuation checks across independent launches."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.registry import Registry

from .test_registry_records import Project

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def launches(tmp_path: Path) -> tuple[Project, Project]:
    """Give another writer in the same project access to an additional session."""
    state = tmp_path / "state"
    state.mkdir()
    registry = Registry.create(state / "registry", ())
    work = tmp_path / "outputs"
    work.mkdir()
    for name in ("report", "one", "two", "three"):
        (work / name).touch()
    grant = Grant("first", "project", "", frozenset(Right), (work,))
    first = Project(registry, registry.provision(grant), work)
    alternate = Registry(registry.path)
    writer = alternate.provision(replace(grant, actor="second", sessions=frozenset({"private"})))
    return first, Project(alternate, writer, work)


def test_release_invalidates_positional_continuation(launches: tuple[Project, Project]) -> None:
    """Release before the page boundary must not silently skip the last use."""
    first, writer = launches
    version = first.manifest("report")["accepted"][0]["version_id"]
    tasks = [f"use-{i:02}" for i in range(26)]
    for task in tasks:
        writer.decide("use", version, task=task)
    query = {"version_id": version, "relationships": True, "limit": 25}
    page = first.call("lookup", **query)
    if [row["task"] for row in page["items"]] != tasks[:-1]:
        pytest.fail("Incorrect first page")
    restarted = replace(first, registry=Registry(first.registry.path))
    writer.decide("use", version, task=tasks[0])
    tail = restarted.call("lookup", cursor=page["cursor"], **query)
    if tail["items"] != [{"kind": "use", "task": tasks[-1]}]:
        pytest.fail("Unchanged replay lost the last use")
    writer.decide("release", version, task=tasks[0])
    with pytest.raises(AccessDeniedError):
        restarted.call("lookup", cursor=page["cursor"], **query)
    fresh = restarted.call("lookup", **query)
    if [row["task"] for row in fresh["items"]] != tasks[1:] or fresh["cursor"] is not None:
        pytest.fail("Refreshed uses do not include the last item")


def test_incoming_link_and_membership_changes(launches: tuple[Project, Project]) -> None:
    """Both endpoints matter, including visibility of an incoming link's source."""
    first, writer = launches
    target, a, b, c = [
        row["version_id"] for row in first.manifest("report", "one", "two", "three")["accepted"]
    ]
    query = {"version_id": target, "relationships": True, "limit": 1}
    for source in (a, b):
        writer.decide("depend", source, target=target)
    before = first.call("lookup", **query)
    writer.decide("depend", c, target=target)
    with pytest.raises(AccessDeniedError):
        first.call("lookup", cursor=before["cursor"], **query)
    after = first.call("lookup", **query)
    writer.decide("depend", c, target=target)
    first.call("lookup", cursor=after["cursor"], **query)
    writer.manifest(
        request_key="scope", items=[{"path": str(first.root / "three"), "session": "private"}]
    )
    with pytest.raises(AccessDeniedError):
        first.call("lookup", cursor=after["cursor"], **query)
    current = first.call("lookup", version_id=target, relationships=True)
    if {item["version_id"] for item in current["items"]} != {a, b}:
        pytest.fail("Refreshed relationships exposed a restricted incoming source")


def test_claim_event_and_grant_changes(launches: tuple[Project, Project]) -> None:
    """Check stale continuations separately for new claims, new events and changed grants."""
    first, writer = launches
    version = first.manifest("report")["accepted"][0]["version_id"]
    query = {"version_id": version, "limit": 1}
    before = first.call("events", **query)
    writer.manifest("report", request_key="second-task", task="publish")
    with pytest.raises(AccessDeniedError):
        first.call("events", cursor=before["cursor"], **query)
    claims = first.call("lookup", **query)
    writer.manifest("report", request_key="third-task", task="verify")
    with pytest.raises(AccessDeniedError):
        first.call("lookup", cursor=claims["cursor"], **query)
    events = first.call("events", **query)
    writer.decide("fact", version, kind="read", source="observation")
    with pytest.raises(AccessDeniedError):
        first.call("events", cursor=events["cursor"], **query)
    claims = first.call("lookup", **query)
    fresh = writer.registry.provision(
        Grant("first", "project", "", frozenset({Right.OBSERVE}), (first.root,))
    )
    for context in (first.context, fresh):
        with pytest.raises(AccessDeniedError):
            replace(first, context=context).call("lookup", cursor=claims["cursor"], **query)


def test_append_invalidates_group_page(launches: tuple[Project, Project]) -> None:
    """A newly observed file changes group membership even without prior claims."""
    first, writer = launches
    batch = first.manifest("one", "two", chunked=True)
    query = {"group_id": batch["group_id"], "limit": 1}
    page = first.call("lookup", **query)
    writer.manifest("three", group_id=batch["group_id"], request_key="append")
    with pytest.raises(AccessDeniedError):
        first.call("lookup", cursor=page["cursor"], **query)

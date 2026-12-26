# Copyright (c) 2026

"""Review through real grants, version holds and transaction-bound decisions."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.inventory import Claim, Decision, Manifest, Status
from codex_session_gc.resources.inventory.registered import registered_planner
from codex_session_gc.resources.registry import Registry, version_id, visible

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext


def _registry(root: Path) -> Registry:
    service = root / "state"
    service.mkdir()
    return Registry.create(service / "registry.sqlite", ())


def _register(registry: Registry, context: AccessContext, *paths: Path) -> str:
    result = registry.request(
        context,
        "register",
        {
            "request_key": uuid4().hex,
            "group": "reports",
            "task": "make",
            "producer": "build",
            "purpose": "test",
            "items": [{"path": str(path)} for path in paths],
        },
    )
    if result["rejected"] or not result["complete"]:
        raise AssertionError(result)
    return str(result["group_id"])


def _decide(
    registry: Registry,
    context: AccessContext,
    path: Path,
    decision: str,
    **options: str,
) -> None:
    registry.request(
        context,
        "decide",
        {
            "request_key": uuid4().hex,
            "version_id": version_id(path.stat()),
            "decision": decision,
            **options,
        },
    )


@pytest.mark.parametrize("decision", ["keep", "use", "review", "successor", "unlink"])
def test_decision_revision(tmp_path: Path, decision: str) -> None:
    """An intervening decision requires another review, even after a release."""
    registry = _registry(tmp_path)
    context = registry.provision(Grant("actor", "project", "", frozenset(Right), (tmp_path,)))
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.touch()
    b.touch()
    group = _register(registry, context, b, a)
    if decision == "unlink":
        _decide(registry, context, a, "depend", target=version_id(b.stat()))
    with registered_planner(registry, context) as planner:
        review = planner.review(planner.group(group), evaluated_ns=12)
        first = review.items[0]
        if first.decision != Decision.CANDIDATE or first.binding is None:
            raise AssertionError(first)
    options = {
        "keep": {},
        "use": {"task": "job"},
        "review": {"review_at": "2031-01-01T00:00:00Z"},
        "successor": {"target": version_id(b.stat()), "reproduction": "build"},
        "unlink": {"target": version_id(b.stat())},
    }
    _decide(registry, context, a, decision, **options[decision])
    with registered_planner(registry, context) as planner:
        (rechecked,) = planner.recheck(review, (first.binding,))
        if rechecked.decision != Decision.RETAINED or "revision_changed" not in rechecked.reasons:
            raise AssertionError(rechecked)
        if decision in {"keep", "use"} and decision not in rechecked.reasons:
            raise AssertionError(rechecked)
    if not a.exists() or not b.exists():
        raise AssertionError


def test_private_dependency_and_revocation(tmp_path: Path) -> None:
    """A hidden consumer can retain a shared resource without identification."""
    registry = _registry(tmp_path)
    grant = Grant("actor", "project", "", frozenset(Right), (tmp_path,))
    context = registry.provision(grant)
    other = registry.provision(Grant("other", "private", "", frozenset(Right), (tmp_path,)))
    report = tmp_path / "report"
    consumer = tmp_path / "hidden"
    report.touch()
    consumer.touch()
    group = _register(registry, context, report)
    _register(registry, other, report, consumer)
    with registered_planner(registry, context) as planner:
        review = planner.review(planner.group(group), evaluated_ns=2)
        (item,) = review.items
        if item.binding is None:
            raise AssertionError(item)
    _decide(registry, other, consumer, "depend", target=item.binding.version_id)
    with registered_planner(registry, context) as planner:
        (held,) = planner.recheck(review, (item.binding,))
        if held.reasons != ("protected", "revision_changed"):
            raise AssertionError(held)
    registry.revoke(context.actor)
    with pytest.raises(AccessDeniedError), registered_planner(registry, context):
        raise AssertionError


def test_explicit_and_registered_versions(tmp_path: Path) -> None:
    """A changed address cannot inherit the candidate status of its old version."""
    registry = _registry(tmp_path)
    context = registry.provision(Grant("a", "p", "", frozenset(Right), (tmp_path,)))
    file = tmp_path / "file"
    file.touch()
    group = _register(registry, context, file)
    file.rename(tmp_path / "old")
    file.touch()
    with registered_planner(registry, context) as planner:
        (old,) = planner.review(planner.group(group), evaluated_ns=2).items
        if old.observation.status != Status.CHANGED or old.decision != Decision.INSUFFICIENT:
            raise AssertionError(old)
        manifest = Manifest((Claim(file),), 1, complete=True)
        (new,) = planner.review(manifest, evaluated_ns=2).items
        if new.decision != Decision.UNAVAILABLE or new.revision:
            raise AssertionError(new)


def test_incomplete_group_and_partial_observation(tmp_path: Path) -> None:
    """Unfinished registration cannot supply an executable or complete review."""
    registry = _registry(tmp_path)
    context = registry.provision(Grant("a", "p", "", frozenset(Right), (tmp_path,)))
    file = tmp_path / "file"
    file.touch()
    group = registry.request(
        context,
        "register",
        {
            "request_key": "part",
            "group": "batch",
            "task": "build",
            "producer": "unit",
            "purpose": "stage",
            "unchecked": 1,
            "items": [{"path": str(file)}],
        },
    )
    with registered_planner(registry, context) as planner:
        with pytest.raises(AccessDeniedError):
            planner.group(str(group["group_id"]))
        manifest = Manifest((Claim(file),), 1, complete=True)
        (item,) = planner.review(manifest, evaluated_ns=1).items
        if item.decision != Decision.RETAINED or "incomplete" not in item.reasons:
            raise AssertionError(item)


def test_stale_visibility_blocks_whole_snapshot(tmp_path: Path) -> None:
    """New private claims restrict even other pages under unchanged grants."""
    registry = _registry(tmp_path)
    reader = registry.provision(Grant("a", "p", "", frozenset(Right), (tmp_path,)))
    writer = registry.provision(
        Grant("b", "p", "", frozenset(Right), (tmp_path,), frozenset({"s"}))
    )
    first = tmp_path / "first"
    last = tmp_path / "last"
    newly_private = tmp_path / "newly_private"
    newly_private.touch()
    unregistered = tmp_path / "unregistered"
    first.touch()
    last.touch()
    unregistered.touch()
    group = _register(registry, reader, first, last)
    with registered_planner(registry, reader) as planner:
        known = planner.group(group)
        snapshot = planner.review(known, evaluated_ns=2)
        direct = planner.review(Manifest((Claim(last),), 1, complete=True), evaluated_ns=2)
        before = Manifest((Claim(newly_private),), 1, complete=True)
        provisional = planner.review(before, evaluated_ns=2)
        unrelated = planner.review(
            Manifest((Claim(unregistered),), 1, complete=True), evaluated_ns=2
        )
        binding = planner.page(snapshot, offset=0, limit=1)[0].binding
        if binding is None:
            raise AssertionError
    reply = registry.request(
        writer,
        "register",
        {
            "request_key": "private",
            "group": "restricted",
            "task": "t",
            "producer": "tool",
            "purpose": "recheck",
            "items": [{"path": str(path), "session": "s"} for path in (last, newly_private)],
        },
    )
    if reply["rejected"]:
        raise AssertionError(reply)
    with registered_planner(registry, reader) as planner:
        if visible(planner.db, reader, version_id(last.stat())):
            raise AssertionError
        for old in (snapshot, direct, provisional):
            with pytest.raises(AccessDeniedError):
                planner.page(old, offset=0, limit=1)
            with pytest.raises(AccessDeniedError):
                planner.summary(old)
        with pytest.raises(AccessDeniedError):
            planner.recheck(snapshot, (binding,))
        with pytest.raises(AccessDeniedError):
            planner.review(known, evaluated_ns=3)
        with pytest.raises(AccessDeniedError):
            planner.review(before, evaluated_ns=3)
        if planner.page(unrelated, offset=0, limit=1) != unrelated.items:
            raise AssertionError
        if planner.summary(unrelated).versions != 1:
            raise AssertionError

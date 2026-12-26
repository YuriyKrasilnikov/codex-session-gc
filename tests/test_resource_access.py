# Copyright (c) 2026

"""Resource access decisions use only trusted grants and current state."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest

from codex_session_gc.resources.access import (
    AccessContext,
    AccessDeniedError,
    AccessPolicy,
    Grant,
    Query,
    ReferenceKind,
    Right,
    Selectors,
    removal_blocked,
)


class Source:
    """Mutable trusted grant source for the test."""

    def __init__(self, grant: Grant) -> None:
        """Install the initial grant."""
        self.grant: Grant | None = grant

    def current(self, actor: str) -> Grant | None:
        """Return the grant currently held by the operator."""
        return self.grant if self.grant and self.grant.actor == actor else None


def test_grants_paths_cursors_and_revocation(tmp_path: Path) -> None:
    """Paths and identifiers cannot create rights or revive a stale cursor."""
    work = tmp_path / "work"
    work.mkdir()
    service = tmp_path / "service"
    service.mkdir()
    secret = service / "secret"
    secret.write_text("private")
    alias = work / "alias"
    os.link(secret, alias)
    output = work / "output"
    output.touch()
    grant = Grant("atlas", "project", "1", frozenset(Right), (work,))
    source = Source(grant)
    policy = AccessPolicy(source, (service,))
    context = AccessContext.from_grant(grant)
    if not policy.permits_path(context, Right.REMOVE, output):
        raise AssertionError
    if policy.permits_path(context, Right.REMOVE, alias):
        raise AssertionError
    if policy.permits_path(context, Right.REMOVE, secret):
        raise AssertionError
    with pytest.raises(AccessDeniedError):
        policy.authorize(context, Right.OBSERVE, Selectors(project="other"))
    with pytest.raises(AccessDeniedError):
        policy.authorize(context, Right.READ_HISTORY, Selectors(current_session=True))
    with pytest.raises(AccessDeniedError):
        policy.authorize(context, Right.READ_HISTORY, Selectors(session="ungranted"))


def test_cursor_reference_revocation(tmp_path: Path) -> None:
    """Cursors and opaque references cannot cross authorization revisions."""
    grant = Grant("atlas", "project", "1", frozenset(Right), (tmp_path,))
    source = Source(grant)
    policy = AccessPolicy(source, ())
    context = AccessContext.from_grant(grant)
    records = [("atlas", "b"), ("birch", "private"), ("atlas", "a")]
    query: Query[tuple[str, str]] = Query("all", lambda g, r: g.actor == r[0], lambda r: r[1], 1)
    page, total, cursor = policy.page(context, records, query)
    token = policy.issue_reference(context, ReferenceKind.OPERATION, Right.OBSERVE, "op")
    snapshot = policy.issue_reference(context, ReferenceKind.SNAPSHOT, Right.OBSERVE, "snapshot")
    with pytest.raises(AccessDeniedError):
        policy.resolve_reference(context, ReferenceKind.SNAPSHOT, token, lambda _g, _v: True)
    with pytest.raises(AccessDeniedError):
        policy.page(context, records, replace(query, identity="different"), cursor=cursor)
    with pytest.raises(AccessDeniedError):
        policy.authorize(None, Right.OBSERVE)
    if page != [("atlas", "a")]:
        raise AssertionError
    expected_total = 2
    if total != expected_total:
        raise AssertionError
    if cursor is None:
        raise AssertionError
    source.grant = replace(grant, revision="2")
    with pytest.raises(AccessDeniedError):
        policy.page(context, records, query, cursor=cursor)
    with pytest.raises(AccessDeniedError):
        policy.resolve_reference(context, ReferenceKind.OPERATION, token, lambda _g, _v: True)
    with pytest.raises(AccessDeniedError):
        policy.resolve_reference(context, ReferenceKind.SNAPSHOT, snapshot, lambda _g, _v: True)
    if not removal_blocked(protected=False, has_consumers=True):
        raise AssertionError


def test_nested_and_relative_service_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Protect service paths and aliases without reading their contents."""
    work = tmp_path / "work"
    work.mkdir()
    service = work / "registry"
    service.mkdir()
    data = service / "state"
    data.touch()
    alias = work / "alias"
    os.link(data, alias)
    symbolic = work / "symbolic"
    symbolic.symlink_to(service, target_is_directory=True)
    output = work / "output"
    output.touch()
    grant = Grant("actor", "project", "1", frozenset(Right), (work,))
    policy = AccessPolicy(Source(grant), (service,))
    context = AccessContext.from_grant(grant)
    monkeypatch.chdir(work)
    paths = [Path("registry/../registry/state"), Path("symbolic/state"), alias, output]
    expected = [False, False, False, True]
    if policy.permits_paths(context, Right.REMOVE, paths) != expected:
        raise AssertionError
    with pytest.raises(AccessDeniedError):
        policy.authorize(context, Right.OBSERVE, Selectors(current_actor=True))


def test_search_cannot_inspect_hidden_records(tmp_path: Path) -> None:
    """Search runs only on records admitted by trusted visibility rules."""
    grant = Grant("atlas", "atlas", "1", frozenset({Right.OBSERVE}), (tmp_path,))
    policy = AccessPolicy(Source(grant), ())
    seen: list[tuple[str, str]] = []

    def matches(record: tuple[str, str]) -> bool:
        seen.append(record)
        return True

    query: Query[tuple[str, str]] = Query(
        "search", lambda g, r: g.project == r[0], lambda r: r[1], 5, matches
    )
    policy.page(AccessContext.from_grant(grant), [("birch", "secret"), ("atlas", "a")], query)
    if seen != [("atlas", "a")]:
        raise AssertionError


def test_service_root_rejects_parent_after_symlink(tmp_path: Path) -> None:
    """Parent traversal must not be collapsed before a service symlink resolves."""
    work = tmp_path / "work"
    child = work / "sub" / "child"
    child.mkdir(parents=True)
    registry = work / "sub" / "registry"
    registry.mkdir()
    protected = registry / "state"
    protected.touch()
    (work / "link").symlink_to(child, target_is_directory=True)
    grant = Grant("actor", "project", "1", frozenset(Right), (work,))
    source = Source(grant)
    with pytest.raises(ValueError, match="parent traversal"):
        AccessPolicy(source, (work / "link" / ".." / "registry",))
    policy = AccessPolicy(source, (registry,))
    if policy.permits_path(AccessContext.from_grant(grant), Right.REMOVE, protected):
        raise AssertionError

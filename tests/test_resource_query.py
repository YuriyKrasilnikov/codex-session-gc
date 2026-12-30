# Copyright (c) 2026
"""Stable review across page sizes and changing records on a real local registry."""

from __future__ import annotations

import json
from concurrent.futures import CancelledError
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import uuid4

import pytest

from codex_session_gc.resources import query as query_module
from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.query import query_fields, query_options, request
from codex_session_gc.resources.query._page import Page
from codex_session_gc.resources.query._rows import rows as query_rows
from codex_session_gc.resources.registry import Registry, RegistryError, reserve_version, version_id
from codex_session_gc.sqlite_engine import connect

if TYPE_CHECKING:
    from pathlib import Path

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.query._page import Stream
    from codex_session_gc.resources.registry._model import Session

type Object = dict[str, object]


@dataclass
class _Workspace:
    registry: Registry
    context: AccessContext
    root: Path

    def write(self, name: str, size: int) -> Path:
        path = self.root / name
        path.write_bytes(b"x" * size)
        return path

    def register(self, *files: Path, task: str = "build", **options: object) -> str:
        result = self.registry.request(
            self.context,
            "register",
            {
                "request_key": uuid4().hex,
                "task": task,
                "group": "run",
                "purpose": "archive",
                "tags": ["batch"],
                "producer": "compiler",
                "items": [{"path": str(path), "participant": "worker"} for path in files],
                **options,
            },
        )
        if result["rejected"]:
            raise AssertionError(result)
        return str(result["group_id"])

    def decide(self, file: Path, decision: str, **options: str) -> None:
        self.registry.request(
            self.context,
            "decide",
            {
                "request_key": uuid4().hex,
                "decision": decision,
                "version_id": version_id(file.stat()),
                **options,
            },
        )

    def query(self, **options: object) -> Object:
        return request(self.registry, self.context, "query", options)


@pytest.fixture
def workspace(tmp_path: Path) -> _Workspace:
    """Set up a private registry directory and an authorized project."""
    service = tmp_path / "service"
    service.mkdir()
    registry = Registry.create(service / "r.db", ())
    context = registry.provision(
        Grant("review", "primary", "", frozenset(Right), (tmp_path,), frozenset({"internal"}))
    )
    return _Workspace(registry, context, tmp_path)


def _items(page: Object) -> list[Object]:
    rows = page["items"]
    if not isinstance(rows, list):
        raise TypeError(page)
    return rows


def _totals(page: Object) -> Object:
    totals = page["totals"]
    if not isinstance(totals, dict):
        raise TypeError(page)
    return totals


def _compare(work: _Workspace, **options: object) -> list[Object]:
    complete = work.query(**options)
    page = work.query(limit=1, **options)
    rows = _items(page).copy()
    when = page["evaluated_at"]
    while page["cursor"]:
        work.registry = Registry(work.registry.path)
        page = work.query(limit=2, cursor=page["cursor"], **options)
        if page["evaluated_at"] != when or any(
            page[k] != complete[k] for k in ("membership_digest", "totals", "snapshot")
        ):
            raise AssertionError(page)
        rows.extend(_items(page))
    if rows != _items(complete):
        raise AssertionError(rows)
    return rows


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_pagination(workspace: _Workspace, direction: str) -> None:
    """Size ties, reused paths and multiple names preserve membership and reasons."""
    work = workspace
    report = work.write("report.md", 5)
    alias = work.root / "alias"
    alias.hardlink_to(report)
    generation = work.write("progress", 2)
    work.register(report, alias, generation, work.write("last", 5))
    work.register(report, task="publish")
    work.decide(report, "keep")
    generation.write_bytes(b"longer")
    work.register(generation)
    versions = _compare(work, sort="size", direction=direction)
    expected = [2, 5, 5, 6]
    if [r["logical_bytes"] for r in versions] != sorted(expected, reverse=direction == "desc"):
        raise AssertionError(versions)
    base = work.query()
    totals = _totals(base)
    if (totals["shared_bytes"], totals["logical_bytes"], totals["count"]) != (5, 18, 4):
        raise AssertionError(totals)
    if totals["reasons"] != {"keep": 1, "ambiguous": 3}:
        raise AssertionError(totals)
    for group in ("project", "group_id", "task", "directory", "type", "participant", "purpose"):
        _compare(work, group_by=group, sort="size", direction=direction)
        page = work.query(group_by=group)
        if _totals(page) != totals or base["membership_digest"] != page["membership_digest"]:
            raise AssertionError(page)
    resource = _items(work.query(filters={"path": str(generation)}))[0]["resource_id"]
    generations = _items(work.query(filters={"resource_id": resource}))
    if {r["logical_bytes"] for r in generations} != {2, 6}:
        raise AssertionError(resource)
    only = _items(work.query(filters={"task": "publish", "protected": True}, fields=["path"]))
    if only != [{"path": str(report)}]:
        raise AssertionError(only)


def test_incoming_dependencies_preserve_scope_and_kind(workspace: _Workspace) -> None:
    """Visible, hidden and other-project links retain only their intended targets."""
    work = workspace
    public = work.root / "visible"
    public.mkdir()
    target, source, downstream, hidden = [
        work.write(name, size)
        for name, size in (
            ("visible/target", 3),
            ("visible/source", 4),
            ("visible/downstream", 5),
            ("restricted-source", 6),
        )
    ]
    work.register(target, source, downstream, hidden)
    target_id, source_id, hidden_id, downstream_id = (
        version_id(path.stat()) for path in (target, source, hidden, downstream)
    )
    work.decide(source, "depend", target=target_id)
    work.decide(hidden, "depend", target=target_id)
    work.decide(source, "successor", target=target_id, reproduction="synthetic")
    work.decide(target, "depend", target=downstream_id)
    (work.root / "foreign").mkdir()
    foreign_source = work.write("foreign/source", 7)
    foreign = _Workspace(
        work.registry,
        work.registry.provision(Grant("other-owner", "other", "", frozenset(Right), (work.root,))),
        work.root,
    )
    foreign.register(target, foreign_source)
    foreign.decide(foreign_source, "depend", target=target_id)
    reader = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("limited", "primary", "", frozenset({Right.OBSERVE}), (public,))
        ),
        public,
    )

    def check(reasons: dict[str, list[str]], counts: dict[str, int]) -> None:
        ordinary = reader.query(sort="path", limit=1)
        rows = _compare(reader, sort="path")
        if {str(row["version_id"]): row["reasons"] for row in rows} != reasons:
            raise AssertionError(rows)
        if _totals(ordinary)["count"] != len(reasons) or _totals(ordinary)["reasons"] != counts:
            raise AssertionError(ordinary)
        grouped = reader.query(group_by="task", limit=1)
        grouped_rows = _items(grouped)
        if (
            grouped["totals"] != ordinary["totals"]
            or grouped["membership_digest"] != ordinary["membership_digest"]
            or len(grouped_rows) != 1
            or grouped_rows[0]["key"] != "build"
            or _totals(grouped_rows[0]) != ordinary["totals"]
        ):
            raise AssertionError(grouped)
        direct = reader.registry.request(reader.context, "lookup", {"version_id": target_id})
        (inspected,) = _items(direct)
        if inspected["reasons"] != reasons[target_id]:
            raise AssertionError(direct)
        relationships = reader.registry.request(
            reader.context, "lookup", {"version_id": target_id, "relationships": True}
        )
        if any(
            map(
                json.dumps((relationships, rows, grouped, ordinary, direct)).__contains__,
                (hidden_id, version_id(foreign_source.stat()), str(hidden), str(foreign_source)),
            )
        ):
            raise AssertionError(relationships)

    initial = {target_id: ["dependency", "protected"], source_id: [], downstream_id: ["dependency"]}
    check(initial, {"dependency": 2, "protected": 1})
    if not any(
        row["kind"] == "depend" and row["version_id"] == source_id and row["target"] == target_id
        for row in _items(
            reader.registry.request(
                reader.context, "lookup", {"version_id": target_id, "relationships": True}
            )
        )
    ):
        raise AssertionError
    work.decide(source, "unlink", target=target_id)
    check(initial, {"dependency": 2, "protected": 1})
    links = work.registry.request(
        work.context, "lookup", {"version_id": target_id, "relationships": True}
    )
    if not any(
        row["kind"] == "successor" and row["version_id"] == source_id for row in _items(links)
    ):
        raise AssertionError(links)
    work.decide(hidden, "unlink", target=target_id)
    remaining = {target_id: ["protected"], source_id: [], downstream_id: ["dependency"]}
    check(remaining, {"dependency": 1, "protected": 1})
    foreign.decide(foreign_source, "unlink", target=target_id)
    remaining[target_id] = []
    check(remaining, {"dependency": 1})


def test_evidence(workspace: _Workspace) -> None:
    """Combine exact facts, confidence, classifications and directional work lookups."""
    work = workspace
    a, b = work.write("a.xyz", 10), work.write("b", 20)
    group = work.register(a, b)
    work.decide(a, "fact", kind="creation", source="claim", participant="writer")
    work.decide(a, "fact", kind="edit", source="tool_result", participant="editor")
    work.decide(
        a,
        "fact",
        kind="read",
        source="observation",
        participant="reader",
        occurred_at="2001-03-01T00:00:00Z",
    )
    work.decide(
        b,
        "fact",
        kind="use",
        source="intent",
        participant="reader",
        occurred_at="2000-01-01T00:00:00Z",
    )
    work.decide(a, "use", task="deploy")
    work.decide(b, "depend", target=version_id(a.stat()))
    work.decide(a, "candidate")
    filters = {
        "creator": "writer",
        "participant": "editor",
        "operation": "edit",
        "confidence": "tool_result",
        "group_id": group,
        "type": ".xyz",
        "project": "primary",
        "producer": "compiler",
        "purpose": "archive",
        "directory": str(work.root),
        "tag": "batch",
        "state": "candidate",
        "task": "deploy",
        "reason": "dependency",
        "dependency": version_id(b.stat()),
        "after": "2000-01-01T00:00:00Z",
        "before": "3025-01-01T00:00:00Z",
        "min_size": 10,
        "max_size": 10,
    }
    (row,) = _items(work.query(filters=filters))
    if (
        row["last_use"] != "2001-03-01T00:00:00.000000+00:00"
        or str(row["observed_from"]) > str(row["observed_at"])
        or "claim" not in str(row["sources"])
    ):
        raise AssertionError(row)
    if _items(work.query(filters={**filters, "participant": "reader"})):
        raise AssertionError
    (unknown,) = _items(work.query(filters={"unknown_last_use": True}))
    evidence = row["evidence"]
    if not isinstance(evidence, dict) or evidence["participant"] != "editor":
        raise AssertionError(row)
    (editor,) = _items(work.query(group_by="participant", filters={"operation": "edit"}))
    if editor["key"] != "editor":
        raise AssertionError(editor)
    ordered = _compare(work, sort="last_use")
    if unknown["path"] != str(b) or [r["path"] for r in ordered] != [str(a), str(b)]:
        raise AssertionError(unknown)
    tasks = {r["key"] for r in _items(work.query(group_by="task"))}
    if tasks != {"build", "deploy"}:
        raise AssertionError(tasks)


def test_scope(workspace: _Workspace) -> None:
    """Visibility precedes ranking, reason counts and participant matching."""
    work = workspace
    public = work.root / "public"
    public.mkdir()
    visible = work.write("public/view", 1)
    other = work.write("private", 99)
    work.register(visible, other)
    work.decide(
        visible, "fact", kind="edit", source="claim", session="internal", participant="hidden"
    )
    foreign = _Workspace(
        work.registry,
        work.registry.provision(Grant("outsider", "other", "", frozenset(Right), (work.root,))),
        work.root,
    )
    foreign.register(visible, work.write("public/foreign", 100))
    foreign.decide(visible, "use", task="classified")
    narrow = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("narrow", "primary", "", frozenset({Right.OBSERVE}), (public,))
        ),
        public,
    )
    page = narrow.query(sort="size", direction="desc", limit=1)
    if _totals(page)["count"] != 1 or _totals(page)["reasons"] != {"protected": 1}:
        raise AssertionError(page)
    if any(term in json.dumps(page) for term in ("hidden", "classified", "private", "foreign")):
        raise AssertionError(page)
    if narrow.query(check_versions=[version_id(other.stat())])["matched_versions"] != []:
        raise AssertionError
    for key, term in (("participant", "hidden"), ("task", "classified"), ("project", "other")):
        if _items(narrow.query(filters={key: term})):
            raise AssertionError(key)
    alias = work.root / "restricted"
    alias.hardlink_to(visible)
    work.register(visible, alias)
    if _items(narrow.query(filters={"version_id": version_id(alias.stat())})):
        raise AssertionError


def test_continuation(workspace: _Workspace) -> None:
    """Continuations reject changed grants, queries, reservations and decisions."""
    work = workspace
    one = work.write("a", 1)
    work.register(one, work.write("b", 2))
    cursor = work.query(limit=1)["cursor"]
    foreign = work.registry.provision(Grant("other", "primary", "", frozenset(Right), (work.root,)))
    with pytest.raises(AccessDeniedError):
        request(work.registry, foreign, "query", {"cursor": cursor})
    with pytest.raises(AccessDeniedError):
        work.query(cursor=cursor, sort="size")
    work.decide(one, "candidate")
    with pytest.raises(AccessDeniedError):
        work.query(cursor=cursor)
    cursor = work.query(limit=1)["cursor"]
    with work.registry.transaction() as db:
        reserve_version(db, version_id(one.stat()))
    with pytest.raises(AccessDeniedError):
        work.query(cursor=cursor)
    cursor = work.query(limit=1)["cursor"]
    work.registry.revoke(work.context.actor)
    with pytest.raises(AccessDeniedError):
        work.query(cursor=cursor)


def test_missing_measurements(workspace: _Workspace) -> None:
    """An older registration with no byte evidence remains visible and unmeasured."""
    work = workspace
    work.register(work.write("zero", 0))
    with work.registry.transaction() as db:
        db.execute("""UPDATE facts SET detail=json_remove(detail,'$.logical_bytes',
        '$.allocated_bytes') WHERE detail->>'kind'='present'""")
    work.register(work.write("new", 0))
    page = work.query(sort="size")
    if [r["logical_bytes"] for r in _items(page)] != [0, None]:
        raise AssertionError(page)
    totals = _totals(page)
    if (
        totals["unknown_logical"],
        totals["unknown_allocation"],
        totals["recoverable_bytes"],
        totals["verified_bytes"],
    ) != (1, 1, None, None):
        raise AssertionError(totals)
    for invalid in ({"limit": 0}, {"filters": {"min_size": True}}, {"fields": ["actor"]}):
        with pytest.raises(RegistryError):
            work.query(**invalid)


def test_large_group(workspace: _Workspace) -> None:
    """A largest file registered in the last chunk leads the first response."""
    work = workspace
    count = 1000
    files = [work.write(f"result-{i}", i) for i in range(count)]
    group = work.register(*files[:250], chunked=True)
    for start in range(250, count, 250):
        work.register(*files[start : start + 250], group_id=group)
    work.registry.request(work.context, "complete", {"request_key": uuid4().hex, "group_id": group})
    page = work.query(filters={"group_id": group}, sort="size", direction="desc", limit=1)
    if _items(page)[0]["path"] != str(files[-1]) or _totals(page)["logical_bytes"] != sum(
        range(count)
    ):
        raise AssertionError(page)
    (bucket,) = _items(work.query(group_by="group_id"))
    if bucket["key"] != group or bucket["totals"] != page["totals"]:
        raise AssertionError(bucket)


def test_group_labels(workspace: _Workspace) -> None:
    """Duplicate claims must neither multiply group bytes nor change group labels."""
    work = workspace
    path = work.write("same", 99)
    first = work.register(path, path, group="first")
    second = work.register(path, group="second")
    groups = work.query(group_by="group_id")
    if {r["key"]: r["group"] for r in _items(groups)} != {first: "first", second: "second"}:
        raise AssertionError(groups)
    if (_totals(groups)["shared_bytes"], _totals(groups)["count"]) != (0, 1):
        raise AssertionError(groups)
    if any(_totals(row)["count"] != 1 for row in _items(groups)):
        raise AssertionError(groups)


def test_interrupted_query(workspace: _Workspace) -> None:
    """Cancel while SQLite builds the authorized ranking and then retry safely."""
    work = workspace
    files = [work.write(f"file-{i}", i) for i in range(20)]
    work.register(*files)
    polls = iter([False, False, True])
    with pytest.raises(CancelledError):
        request(work.registry, work.context, "query", {}, cancelled=lambda: next(polls))
    work.register(work.write("next", 0))
    if _totals(work.query())["count"] != len(files) + 1:
        raise AssertionError


def test_membership_overlap(workspace: _Workspace) -> None:
    """Navigation may show a subset or unrelated versions without changing the pinned set."""
    work = workspace
    a, b, extra = [work.write(name, i) for i, name in enumerate(("a", "b", "extra"))]
    group = work.register(a, b)
    work.register(extra)
    selected = [version_id(path.stat()) for path in (a, b)]
    query: Object = {"filters": {"group_id": group}, "limit": 1, "fields": ["path"], "sort": "path"}
    original = work.query(**query)
    ids = [*selected, selected[0], "absent", version_id(extra.stat())]
    checked = work.query(**query, check_versions=ids)
    if checked["matched_versions"] != sorted(selected) or "matched_versions" in original:
        raise AssertionError(checked)
    for key in ("totals", "membership_digest", "snapshot", "items"):
        if checked[key] != original[key]:
            raise AssertionError(checked)
    resumed = work.query(**query, cursor=original["cursor"], check_versions=[selected[0]])
    if resumed["matched_versions"] != [selected[0]] or _items(resumed) != [{"path": str(b)}]:
        raise AssertionError(resumed)
    if work.query(check_versions=[])["matched_versions"] != []:
        raise AssertionError
    for invalid in (None, "one", [False], ["x"] * 101):
        with pytest.raises(RegistryError):
            work.query(check_versions=invalid)


def test_discovery(workspace: _Workspace) -> None:
    """The advertised fields are exactly the version projection and accepted as one request."""
    workspace.register(workspace.write("view", 1))
    (row,) = _items(workspace.query(fields=query_fields()))
    if list(row) != query_fields() or {"cycle", "more", "relationships"}.intersection(row):
        raise AssertionError(row)
    options = query_options()
    if options["max_limit"] != options["max_check_versions"] or "group_by" not in options:
        raise AssertionError(options)
    if workspace.query(check_versions=["x"] * 100)["matched_versions"] != []:
        raise AssertionError


def test_bulk_reasons(workspace: _Workspace) -> None:
    """Streamed flags must agree with individual authorized guards, even across owners."""
    work = workspace
    held, source, partial, reserved, plain = [
        work.write(name, 5) for name in ("hold", "source", "partial", "pending", "plain")
    ]
    work.register(held, source, reserved, plain)
    work.register(partial, chunked=True)
    work.decide(held, "keep")
    work.decide(held, "use", task="deploy")
    work.decide(source, "depend", target=version_id(held.stat()))
    work.decide(source, "dispute", target=version_id(held.stat()))
    work.decide(held, "transfer", project="secondary")
    other = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("actor-two", "secondary", "", frozenset(Right), (work.root,))
        ),
        work.root,
    )
    other.register(held)
    other.decide(held, "use", task="external")
    with work.registry.transaction() as db:
        reserve_version(db, version_id(reserved.stat()))
    expected = {
        str(held): ["transfer_pending", "keep", "use", "dependency", "protected"],
        str(source): ["disputed"],
        str(partial): ["incomplete"],
        str(reserved): ["reserved"],
        str(plain): [],
    }
    results = _items(work.query())
    if {row["path"]: row["reasons"] for row in results} != expected:
        raise AssertionError(results)
    for row in results:
        (direct,) = _items(
            work.registry.request(work.context, "lookup", {"version_id": row["version_id"]})
        )
        if any(row[key] != direct[key] for key in direct.keys() & row.keys()):
            raise AssertionError(row)
    (external,) = _items(other.query())
    if external["reasons"] != ["not_owner", "transfer_pending", "use", "protected"]:
        raise AssertionError(external)
    (unblocked,) = _items(work.query(filters={"protected": False}))
    if unblocked["path"] != str(plain):
        raise AssertionError(unblocked)


def _check_relationship_controls(work: _Workspace, source_id: str, hidden_id: str) -> None:
    for extra in ({"dependency": hidden_id}, {"operation": "dispute"}, {"participant": "secret"}):
        if not _items(work.query(filters={"version_id": source_id, **extra})):
            raise AssertionError(extra)
    foreign = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("foreign-query", "other", "", frozenset({Right.OBSERVE}), (work.root,))
        ),
        work.root,
    )
    if _items(foreign.query(filters={"version_id": source_id})):
        raise AssertionError(source_id)


def test_exact_version_relationship_scope(workspace: _Workspace) -> None:
    """Relationship evidence uses the complete authorized set of target versions."""
    work = workspace
    visible_dir = work.root / "visible"
    visible_dir.mkdir()
    source = work.write("visible/source", 4)
    target = work.write("visible/target", 6)
    hidden = work.write("hidden", 8)
    work.register(source, target, hidden)
    source_id, target_id, hidden_id = (version_id(p.stat()) for p in (source, target, hidden))
    work.decide(source, "depend", target=target_id)
    work.decide(source, "depend", target=hidden_id)
    work.decide(source, "dispute", target=hidden_id)
    work.decide(
        source, "fact", kind="edit", source="claim", session="internal", participant="secret"
    )
    _check_relationship_controls(work, source_id, hidden_id)
    narrow = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("narrow-query", "primary", "", frozenset({Right.OBSERVE}), (visible_dir,))
        ),
        visible_dir,
    )
    full = narrow.query()
    selected = narrow.query(
        filters={"version_id": source_id}, check_versions=[source_id, target_id]
    )
    expected = next(row for row in _items(full) if row["version_id"] == source_id)
    if _items(selected) != [expected] or selected["matched_versions"] != [source_id]:
        raise AssertionError(selected)
    if selected["snapshot"] != full["snapshot"] or _totals(selected)["count"] != 1:
        raise AssertionError(selected)
    if not _items(narrow.query(filters={"version_id": source_id, "dependency": target_id})):
        raise AssertionError
    for extra in ({"dependency": hidden_id}, {"operation": "dispute"}, {"participant": "secret"}):
        if _items(narrow.query(filters={"version_id": source_id, **extra})):
            raise AssertionError(extra)
    if not _items(narrow.query(filters={"version_id": source_id, "operation": "depend"})):
        raise AssertionError
    if _items(narrow.query(filters={"version_id": "absent"})):
        raise AssertionError


def test_exact_version_group_pages_and_cursor(workspace: _Workspace) -> None:
    """Grouping and continuation retain the selected membership and complete totals."""
    work = workspace
    source, other = work.write("source", 4), work.write("other", 6)
    work.register(source, other)
    work.decide(source, "use", task="publish")
    source_id, other_id = version_id(source.stat()), version_id(other.stat())
    filters = {"version_id": source_id}
    base = work.query(filters=filters, check_versions=[source_id, other_id])
    grouped = work.query(filters=filters, group_by="task", limit=1)
    second = work.query(
        filters=filters,
        group_by="task",
        limit=1,
        cursor=grouped["cursor"],
        check_versions=[source_id, other_id],
    )
    keys = {_items(grouped)[0]["key"], _items(second)[0]["key"]}
    if keys != {"build", "publish"} or second["matched_versions"] != [source_id]:
        raise AssertionError(second)
    for page in (grouped, second):
        if (
            page["membership_digest"] != base["membership_digest"]
            or page["totals"] != base["totals"]
        ):
            raise AssertionError(page)
        if _totals(_items(page)[0])["logical_bytes"] != source.stat().st_size:
            raise AssertionError(page)
    work.decide(other, "fact", kind="edit", source="claim", participant="other")
    changed = work.query(filters=filters)
    if (
        changed["snapshot"] == base["snapshot"]
        or changed["membership_digest"] != base["membership_digest"]
    ):
        raise AssertionError(changed)
    with pytest.raises(AccessDeniedError):
        work.query(filters=filters, group_by="task", cursor=grouped["cursor"])


def test_exact_version_hidden_alias(workspace: _Workspace) -> None:
    """A later claim outside the grant hides the whole physical version."""
    work = workspace
    visible_dir = work.root / "visible"
    visible_dir.mkdir()
    source = work.write("visible/source", 4)
    alias = work.root / "private-alias"
    alias.hardlink_to(source)
    source_id = version_id(source.stat())
    if version_id(alias.stat()) != source_id:
        raise AssertionError
    work.register(source)
    narrow = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("narrow-alias", "primary", "", frozenset({Right.OBSERVE}), (visible_dir,))
        ),
        visible_dir,
    )
    if not _items(narrow.query(filters={"version_id": source_id})):
        raise AssertionError
    work.register(alias)
    if version_id(alias.stat()) != source_id:
        raise AssertionError
    if _items(narrow.query(filters={"version_id": source_id})):
        raise AssertionError


def test_missing_or_hidden_version_skips_rows(workspace: _Workspace) -> None:
    """An empty exact selection keeps snapshot, totals and overlap without scanning rows."""
    work = workspace
    public = work.root / "public"
    public.mkdir()
    visible = work.write("public/view", 1)
    hidden = work.write("private", 2)
    work.register(visible, hidden)
    narrow = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("narrow-empty", "primary", "", frozenset({Right.OBSERVE}), (public,))
        ),
        public,
    )
    visible_id, hidden_id = version_id(visible.stat()), version_id(hidden.stat())
    baseline = narrow.query()
    empty = narrow.query(filters={"project": "other"}, check_versions=[visible_id, hidden_id])
    with patch.object(query_module, "rows", side_effect=AssertionError("Unexpected row scan")):
        for version in ("absent", hidden_id):
            for options in ({"fields": ["path"]}, {"group_by": "task"}):
                page = narrow.query(
                    filters={"version_id": version},
                    check_versions=[visible_id, hidden_id],
                    **options,
                )
                if _items(page) or page["matched_versions"] or page["cursor"]:
                    raise AssertionError(page)
                if (
                    _totals(page) != _totals(empty)
                    or page["snapshot"] != baseline["snapshot"]
                    or page["membership_digest"] != empty["membership_digest"]
                ):
                    raise AssertionError(page)
    with patch.object(query_module, "rows", wraps=query_rows) as scan:
        if not _items(narrow.query(filters={"version_id": visible_id})):
            raise AssertionError
        if not _items(narrow.query()):
            raise AssertionError
        expected_calls = 2
        if scan.call_count != expected_calls:
            raise AssertionError(scan.call_count)


def test_empty_version_query_still_checks_cursor_and_rights(workspace: _Workspace) -> None:
    """Skipping row construction cannot accept another selection or a revoked grant."""
    work = workspace
    work.register(work.write("one", 1), work.write("two", 2))
    cursor = work.query(limit=1)["cursor"]
    foreign = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("foreign-cursor", "primary", "", frozenset({Right.OBSERVE}), (work.root,))
        ),
        work.root,
    )
    foreign_cursor = foreign.query(limit=1)["cursor"]
    with patch.object(query_module, "rows", side_effect=AssertionError("Unexpected row scan")):
        for token in (cursor, foreign_cursor):
            with pytest.raises(AccessDeniedError):
                work.query(filters={"version_id": "absent"}, cursor=token)
        with pytest.raises(CancelledError):
            request(
                work.registry,
                work.context,
                "query",
                {"filters": {"version_id": "absent"}},
                cancelled=lambda: True,
            )
        work.registry.revoke(work.context.actor)
        with pytest.raises(AccessDeniedError):
            work.query(filters={"version_id": "absent"})


@pytest.mark.parametrize("grouping", [None, "task"])
def test_revocation_after_page_construction_denies_response(
    workspace: _Workspace, grouping: str | None
) -> None:
    """A grant withdrawn after ranking is checked before releasing the page."""
    work = workspace
    with closing(connect(work.registry.path)) as db:
        mode = db.execute("PRAGMA journal_mode=WAL").fetchone()
        if mode != ("wal",):
            raise AssertionError(mode)
    kept, other = work.write("kept", 1), work.write("other", 2)
    work.register(kept, other)
    work.decide(kept, "keep")
    reader = _Workspace(
        work.registry,
        work.registry.provision(
            Grant("fresh-reader", "primary", "", frozenset({Right.OBSERVE}), (work.root,))
        ),
        work.root,
    )
    options: Object = {"limit": 1}
    if grouping is None:
        options["sort"] = "path"
    else:
        options["group_by"] = grouping
    baseline = work.query(**options)
    if not _items(baseline) or _totals(baseline)["count"] != len((kept, other)):
        raise AssertionError(baseline)
    if not grouping and not any(row["keep"] for row in _items(work.query())):
        raise AssertionError(baseline)
    original = Page.collect
    revoked = False

    def revoke_after_collection(
        page: Page,
        session: Session,
        stream: Stream,
        cursor: object,
        check_versions: frozenset[str] | None,
    ) -> Object:
        nonlocal revoked
        result = original(page, session, stream, cursor, check_versions)
        work.registry.revoke(work.context.actor)
        revoked = True
        return result

    with patch.object(Page, "collect", revoke_after_collection), pytest.raises(AccessDeniedError):
        work.query(**options)
    if not revoked:
        raise AssertionError
    fresh = reader.query(**options)
    for key in ("items", "totals", "membership_digest", "snapshot"):
        if fresh[key] != baseline[key]:
            raise AssertionError(fresh)
    if not any(row["keep"] for row in _items(reader.query())):
        raise AssertionError(fresh)

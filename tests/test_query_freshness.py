# Copyright (c) 2026
"""Query publication respects concurrent changes to the visible registry."""

from __future__ import annotations

import re
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import closing
from threading import get_ident
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

import pytest

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.resources import query as query_module
from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.query._page import Page
from codex_session_gc.resources.query._rows import snapshot
from codex_session_gc.resources.registry import Registry, _store, version_id
from codex_session_gc.resources.registry._validation import RegistryError
from codex_session_gc.sqlite_engine import connect

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from codex_session_gc.resources.query._page import Stream
    from codex_session_gc.resources.registry._model import Session
    from codex_session_gc.sqlite_engine import Connection


class _CoordinatedRegistry(Registry):
    before_read_begin: Callable[[], None] | None = None

    def _begin(self, db: Connection, *, write: bool) -> None:
        if not write and self.before_read_begin is not None:
            self.before_read_begin()
        super()._begin(db, write=write)


def _clients(
    root: Path, mode: str
) -> tuple[_CoordinatedRegistry, ResourceClient, ResourceClient, str, str]:
    """Create two scopes sharing one version and an unrelated version."""
    project = root / "project"
    foreign = root / "foreign"
    service = root / "service"
    for path in (project, foreign, service):
        path.mkdir(mode=0o700)
    registry = _CoordinatedRegistry.create(service / "db", ())
    with closing(connect(registry.path)) as db:
        selected = db.execute(f"PRAGMA journal_mode={mode}").fetchone()
        if selected is None or selected[0].lower() != mode.lower():
            raise AssertionError(mode)

    def client(actor: str, scope: str, roots: tuple[Path, ...]) -> ResourceClient:
        grant = Grant(actor, scope, "", frozenset(Right), roots)
        return ResourceClient(registry, registry.provision(grant))

    owner = client("owner", "primary", (project,))
    other = client("other", "secondary", (project, foreign))
    first, last, independent = project / "a", project / "z", foreign / "separate"
    for path in (first, last, independent):
        path.write_bytes(b"content")

    def register(client: ResourceClient, paths: list[Path], key: str) -> None:
        result = client.request(
            "register",
            {
                "request_key": key,
                "task": "build",
                "group": "run",
                "producer": "test",
                "purpose": "fixture",
                "items": [{"path": str(path)} for path in paths],
            },
        )
        if not result["complete"] or result["rejected"]:
            raise AssertionError(result)

    register(owner, [first, last], "primary")
    register(other, [last, independent], "secondary")
    return registry, owner, other, version_id(last.stat()), version_id(independent.stat())


@pytest.mark.parametrize("mode", ["WAL", "DELETE"])
@pytest.mark.parametrize("target_scope", ["shared", "independent"])
def test_keep_during_query(tmp_path: Path, mode: str, target_scope: str) -> None:
    """Keep visible outside the page invalidates it, while unrelated Keep does not."""
    registry, owner, other, target, independent = _clients(tmp_path, mode)
    options = {"sort": "path", "limit": 1, "fields": ["path", "version_id", "keep", "reasons"]}
    baseline = owner.request("query", options)
    totals = cast("dict[str, object]", baseline["totals"])
    if not baseline["cursor"] or totals["reasons"]:
        raise AssertionError(baseline)
    original_collect = Page.collect
    pending = None
    query_thread = get_ident()
    with ThreadPoolExecutor(max_workers=1) as pool:

        def collect(
            page: Page,
            session: Session,
            stream: Stream,
            cursor: object,
            check_versions: frozenset[str] | None,
        ) -> dict[str, object]:
            nonlocal pending
            result = original_collect(page, session, stream, cursor, check_versions)
            selected = target if target_scope == "shared" else independent
            pending = pool.submit(
                other.request,
                "decide",
                {"request_key": "keep", "decision": "keep", "version_id": selected},
            )
            if mode == "WAL" and pending.result(timeout=10)["count"] != 1:
                raise AssertionError
            return result

        def wait_for_writer() -> None:
            if (
                get_ident() == query_thread
                and pending is not None
                and pending.result(timeout=10)["count"] != 1
            ):
                raise AssertionError

        registry.before_read_begin = wait_for_writer
        with patch.object(Page, "collect", collect):
            if target_scope == "shared":
                message = re.escape("Resource view changed. Refresh and retry.")
                with pytest.raises(RegistryError, match=message):
                    owner.request("query", options)
            else:
                result = owner.request("query", options)
                for key in ("items", "totals", "snapshot"):
                    if result[key] != baseline[key]:
                        raise AssertionError(result)
    _check_after_keep(owner, options, baseline, target_scope)


def _check_after_keep(
    owner: ResourceClient,
    options: dict[str, object],
    baseline: dict[str, object],
    target_scope: str,
) -> None:
    if target_scope == "shared":
        current = owner.request("query", options)
        if cast("dict[str, object]", current["totals"])["reasons"] != {"protected": 1}:
            raise AssertionError(current)
    elif not owner.request("query", {**options, "cursor": baseline["cursor"]})["items"]:
        raise AssertionError


@pytest.mark.parametrize("replacement", ["revoked", "regranted"])
def test_revoked_context_takes_priority(tmp_path: Path, replacement: str) -> None:
    """A withdrawn grant is refused even if the page was already built."""
    registry, owner, other, target, _ = _clients(tmp_path, "WAL")
    original = Page.collect

    def collect(
        page: Page,
        session: Session,
        stream: Stream,
        cursor: object,
        check_versions: frozenset[str] | None,
    ) -> dict[str, object]:
        result = original(page, session, stream, cursor, check_versions)
        receipt = other.request(
            "decide",
            {"request_key": "keep-before-revoke", "decision": "keep", "version_id": target},
        )
        if receipt["count"] != 1:
            raise AssertionError(receipt)
        registry.revoke("owner")
        if replacement == "regranted":
            registry.provision(
                Grant(
                    "owner",
                    "primary",
                    "",
                    frozenset(Right),
                    (registry.path.parent.parent / "project",),
                )
            )
        return result

    with patch.object(Page, "collect", collect), pytest.raises(AccessDeniedError):
        owner.request("query", {})


def test_registry_replacement_during_query(tmp_path: Path) -> None:
    """Replacing the database between snapshots refuses the page."""
    registry, owner, _, _, _ = _clients(tmp_path, "DELETE")
    replacement = Registry.create(registry.path.parent / "replacement", ())
    original = Page.collect

    def collect(
        page: Page,
        session: Session,
        stream: Stream,
        cursor: object,
        check_versions: frozenset[str] | None,
    ) -> dict[str, object]:
        result = original(page, session, stream, cursor, check_versions)
        replacement.path.replace(registry.path)
        return result

    with patch.object(Page, "collect", collect), pytest.raises(RegistryError):
        owner.request("query", {})


def test_registry_replacement_during_open(tmp_path: Path) -> None:
    """A same-name replacement during construction is detected."""
    registry, _, _, _, _ = _clients(tmp_path, "DELETE")
    replacement = Registry.create(registry.path.parent / "replacement", ())

    def connection(database: str | Path, *, uri: bool = False) -> Connection:
        db = connect(database, uri=uri)
        replacement.path.replace(registry.path)
        return db

    with patch.object(_store, "connect", connection), pytest.raises(RegistryError):
        Registry(registry.path)


def test_unchanged_query_does_not_repeat_snapshot(tmp_path: Path) -> None:
    """An unchanged database does not require a second visible-scope pass."""
    _, owner, _, _, _ = _clients(tmp_path, "WAL")
    with patch.object(query_module, "snapshot", wraps=snapshot) as observed:
        result = owner.request("query", {"limit": 1})
    if not result["items"] or observed.call_count != 1:
        raise AssertionError((result, observed.call_count))


def test_cancel_after_collection(tmp_path: Path) -> None:
    """Cancellation after collection still prevents publication."""
    _, owner, _, _, _ = _clients(tmp_path, "WAL")
    original = Page.collect
    cancelled = False

    def collect(
        page: Page,
        session: Session,
        stream: Stream,
        cursor: object,
        check_versions: frozenset[str] | None,
    ) -> dict[str, object]:
        nonlocal cancelled
        result = original(page, session, stream, cursor, check_versions)
        cancelled = True
        return result

    with patch.object(Page, "collect", collect), pytest.raises(CancelledError):
        owner.request("query", {}, cancelled=lambda: cancelled)


def test_foreign_keep_outside_page_refuses(tmp_path: Path) -> None:
    """A confirmed foreign Keep invalidates a page that has not been returned."""
    _, owner, other, target, _ = _clients(tmp_path, "WAL")
    original = Page.collect
    receipt: dict[str, object] | None = None

    def collect(
        page: Page,
        session: Session,
        stream: Stream,
        cursor: object,
        check_versions: frozenset[str] | None,
    ) -> dict[str, object]:
        nonlocal receipt
        result = original(page, session, stream, cursor, check_versions)
        receipt = other.request(
            "decide", {"request_key": "foreign-keep", "decision": "keep", "version_id": target}
        )
        return result

    with patch.object(Page, "collect", collect):
        message = re.escape("Resource view changed. Refresh and retry.")
        with pytest.raises(RegistryError, match=message):
            owner.request("query", {"sort": "path", "limit": 1})
    if receipt is None or receipt["count"] != 1:
        raise AssertionError(receipt)

# Copyright (c) 2026
"""Read registered resource versions and grouped explanations without live filesystem traversal."""

from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import contextmanager
from typing import TYPE_CHECKING, cast

from codex_session_gc.resources.access import Right
from codex_session_gc.resources.registry import authorize
from codex_session_gc.resources.registry._access import allowed
from codex_session_gc.resources.registry._model import Session
from codex_session_gc.resources.registry._query import PAGE_LIMIT
from codex_session_gc.resources.registry._validation import (
    RegistryError,
    digest,
    fields,
    instant,
    number,
    require,
    text,
)
from codex_session_gc.sqlite_engine import DatabaseError, Row

from ._page import Page
from ._rows import FIELDS, rows, snapshot

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from codex_session_gc.resources.access import AccessContext
    from codex_session_gc.resources.registry import Registry
    from codex_session_gc.resources.registry._validation import Object
    from codex_session_gc.sqlite_engine import Connection

_LABELS = (
    "project",
    "group_id",
    "group",
    "task",
    "creator",
    "producer",
    "participant",
    "type",
    "purpose",
    "operation",
    "tag",
    "state",
    "confidence",
    "dependency",
    "version_id",
    "resource_id",
    "session",
    "reason",
)
_FLAGS = ("protected", "unknown_last_use")
_TIMES = ("before", "after")
_SIZES = ("min_size", "max_size")
_PATHS = ("path", "directory")
_GROUPS = ("project", "group_id", "task", "participant", "directory", "type", "purpose")
_ORDERS = ("version_id", "size", "path", "last_use", "observed_at", "review_at")


_FILTERS = (*_LABELS, *_FLAGS, *_TIMES, *_SIZES, *_PATHS)
_GROUP_ORDERS = ("key", "size", "count")
_DIRECTIONS = ("asc", "desc")


def query_fields() -> list[str]:
    """List fields that can be projected from individual versions."""
    return list(FIELDS)


def query_options() -> dict[str, object]:
    """Describe the available query controls without inspecting project records."""
    return {
        "filters": list(_FILTERS),
        "sort": list(_ORDERS),
        "group_by": list(_GROUPS),
        "group_sort": list(_GROUP_ORDERS),
        "direction": list(_DIRECTIONS),
        "max_limit": PAGE_LIMIT,
        "max_check_versions": PAGE_LIMIT,
    }


def _check_versions(data: Object) -> frozenset[str] | None:
    if "check_versions" not in data:
        return None
    versions = data["check_versions"]
    if not isinstance(versions, list) or len(versions) > PAGE_LIMIT:
        message = "Invalid version selection"
        raise RegistryError(message)
    return frozenset(map(text, versions))


def _normalize(key: str, value: object) -> object:
    if key in _FLAGS:
        require(condition=type(value) is bool)
        return value
    if key in _TIMES:
        return instant(value)
    if key in _SIZES:
        return number(value, 2**63 - 1)
    if key in _PATHS:
        return text(value, 4096)
    if key == "type" and value == "":
        return ""
    return text(value)


def _filters(data: Object) -> Object:
    values = fields(data.get("filters", {}), *_FILTERS)
    return {key: _normalize(key, values[key]) if key in values else None for key in _FILTERS}


def _projection(data: Object) -> tuple[str, ...]:
    if "fields" not in data:
        return FIELDS
    selected = data["fields"]
    if not isinstance(selected, list) or not selected or "group_by" in data:
        message = "Invalid field selection"
        raise RegistryError(message)
    require(condition=len(selected) <= len(FIELDS) and all(k in FIELDS for k in selected))
    return tuple(selected)


def _page(data: Object, binding: str) -> Page:
    grouping = text(data["group_by"]) if "group_by" in data else None
    require(condition=grouping is None or grouping in _GROUPS)
    orders = _GROUP_ORDERS if grouping else _ORDERS
    sort = text(data.get("sort", orders[0]))
    direction = data.get("direction", "asc")
    limit = number(data.get("limit", 25), PAGE_LIMIT)
    require(condition=sort in orders and direction in _DIRECTIONS and limit > 0)
    return Page(sort, direction == "desc", grouping, _projection(data), limit, binding)


@contextmanager
def _cancellable(db: Connection, cancelled: Callable[[], bool] | None) -> Iterator[None]:
    if cancelled is None:
        yield
        return
    if cancelled():
        raise CancelledError
    stopped = False

    def check() -> int:
        nonlocal stopped
        stopped = cancelled()
        return int(stopped)

    db.set_progress_handler(check, 1000)
    try:
        yield
        if cancelled():
            raise CancelledError
    except DatabaseError:
        if not stopped:
            raise
        raise CancelledError from None
    finally:
        db.set_progress_handler(None, 0)


def request(
    registry: Registry,
    context: AccessContext,
    action: str,
    data: dict[str, object],
    *,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, object]:
    """Revalidate a read and bind continuation to the visible snapshot and launch grant."""
    with registry.read_pair() as snapshots:
        db = next(snapshots)
        with _cancellable(db, cancelled):
            return _request_snapshots(db, snapshots, context, action, data)


def _request_snapshots(
    db: Connection,
    snapshots: Iterator[Connection],
    context: AccessContext,
    action: str,
    data: dict[str, object],
) -> dict[str, object]:
    session = Session(db, authorize(db, context, Right.OBSERVE))
    allowed(condition=action == "query")
    fields(
        data,
        "filters",
        "sort",
        "direction",
        "group_by",
        "fields",
        "limit",
        "cursor",
        "check_versions",
    )
    digest(data)
    filters = _filters(data)
    check_versions = _check_versions(data)
    db.row_factory = Row
    initial_version = db.execute("PRAGMA main.data_version").fetchone()
    observed = snapshot(session, cast("str | None", filters["version_id"]))
    revision = observed.digest
    selection = {k: v for k, v in data.items() if k not in {"cursor", "limit", "check_versions"}}
    binding = digest([context.actor, context.project, context.revision, revision, selection])
    page = _page(data, binding)
    stream = () if observed.exact_visible is False else rows(session, filters, page.grouping)
    result = page.collect(session, iter(stream), data.get("cursor"), check_versions)
    next(snapshots)
    grant = authorize(db, context, Right.OBSERVE)
    db.row_factory = Row
    final_version = db.execute("PRAGMA main.data_version").fetchone()
    unchanged = (
        initial_version is not None
        and final_version is not None
        and len(initial_version) == 1
        and len(final_version) == 1
        and type(initial_version[0]) is int
        and type(final_version[0]) is int
        and initial_version[0] == final_version[0]
    )
    if not unchanged and snapshot(Session(db, grant), None).digest != revision:
        message = "Resource view changed. Refresh and retry."
        raise RegistryError(message)
    return {**result, "snapshot": revision}

# Copyright (c) 2026
"""Immutable navigation and authorization-aware presentation of resource pages."""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, cast

from rich.text import Text

from codex_session_gc.resources.access import AccessDeniedError

from .console_display import clean

if TYPE_CHECKING:
    from collections.abc import Callable

    from .resource_commands import ResourceClient

type Record = dict[str, object]
type ReadMode = Literal["select", "refresh", "browse"]

GROUPING = ("group_id", "task", "participant", "directory", "type", "purpose", "")
SIZE = 25


def describe(fields: Record) -> str:
    """Render bounded authorized evidence, including full IDs and missing observations."""

    def show(value: object) -> str:
        return clean(json.dumps(value, ensure_ascii=False)) if value is not None else "unknown"

    return "\n".join(f"{key.replace('_', ' ')}  {show(value)}" for key, value in fields.items())


def parse(expression: str) -> Record:
    """Preserve exact names and let the shared query validate fields and values."""
    filters: Record = {}
    for part in shlex.split(expression):
        key, sep, value = part.partition("=")
        if not sep or not key or key in filters:
            message = "Use distinct key=value terms."
            raise ValueError(message)
        if key in ("min_size", "max_size"):
            filters[key] = int(value)
        elif key in ("protected", "unknown_last_use") and value in ("true", "false"):
            filters[key] = value == "true"
        else:
            filters[key] = value
    return filters


@dataclass(frozen=True)
class View:
    """A request and its position, without caching prior results."""

    title: str = "Groups"
    grouping: str = "group_id"
    action: str = "query"
    anchor: tuple[str, str] | None = None
    expression: str = ""
    order: str = "size"
    direction: str = "desc"
    cursors: tuple[str, ...] = ()
    row: int = 0

    @property
    def orders(self) -> tuple[str, ...]:
        """Available stable rankings for the current shape."""
        if self.grouping:
            return ("size", "count", "key")
        return ("size", "path", "last_use", "observed_at", "review_at", "version_id")

    def reset(self, expression: str) -> View:
        """Return to page one after changing filters."""
        return replace(self, expression=expression, cursors=(), row=0)

    def request(self) -> Record:
        """Keep contextual selectors separate from mutable filter text."""
        if self.action == "scan" and self.anchor:
            kind, name = self.anchor
            return {"directory": name} if kind == "directory" else {"paths": [name]}
        data: Record = {"limit": SIZE}
        if self.cursors:
            if self.action == "history_snapshot":
                data["after"] = int(self.cursors[-1])
            else:
                data["cursor"] = self.cursors[-1]
        fixed: Record = dict([self.anchor]) if self.anchor else {}
        if self.action != "query":
            if self.action == "links":
                data["relationships"] = True
            return {**data, **fixed}
        filters = parse(self.expression)
        if fixed.keys() & filters.keys():
            message = "Return to the parent view to change this scope."
            raise ValueError(message)
        if self.grouping:
            data["group_by"] = self.grouping
        return {
            **data,
            "filters": {**fixed, **filters},
            "sort": self.order,
            "direction": self.direction,
        }


@dataclass(frozen=True)
class Group:
    """One sealed registration, independent of cursor or filter."""

    key: str
    count: int
    digest: str
    snapshot: str

    @property
    def review(self) -> View:
        """Read the entire selection in stable pages."""
        return View("Selection", "", anchor=("group_id", self.key))

    def covers(self, view: View) -> bool:
        """Only a full selection review can lead to a group decision."""
        return view.anchor == self.review.anchor and not view.expression and not view.grouping


@dataclass(frozen=True)
class Page:
    """A fresh response for exactly one visible page."""

    view: View
    result: Record
    selection: Group | None
    available: bool
    capabilities: Record
    visible: int | None = None

    @property
    def rows(self) -> list[Record]:
        """Return already scoped visible records only."""
        return cast("list[Record]", self.result["items"])

    @property
    def totals(self) -> Record:
        """Report aggregate bounds over the whole query."""
        return cast("Record", self.result.get("totals", {}))

    def summary(self) -> str:
        """Separate known lengths from uncertainty about space recovery."""
        if self.view.action == "scan":
            gaps = "gaps present" if self.result["gaps"] else "no reported gaps"
            return (
                f"{self.totals['versions']} versions · {self.totals['logical_bytes']} B known · "
                f"{gaps}"
            )
        if totals := self.totals:
            return (
                f"{totals['count']} versions · {totals['logical_bytes']} B known · "
                f"{totals['unknown_logical']} unknown · {totals['unknown_last_use']} use unknown"
            )
        if self.view.action == "history_snapshot":
            return f"Coverage {clean(self.result['coverage'])} · {len(self.rows)} events · unlinked"
        return f"{len(self.rows)} records here · authorized evidence only"

    def selected(self) -> str:
        """Exclude unresolved groups from the hidden count."""
        if not (group := self.selection):
            return "Space selects one full group · Enter opens without selecting"
        if not self.available:
            return "1 unresolved group · G retry · X clear"
        if self.visible is None:
            return f"{group.count} selected · context view · G review · X clear"
        hidden = group.count - self.visible
        return f"{group.count} selected · {hidden} outside page · G review · X clear"


def read(
    client: ResourceClient,
    view: View,
    selection: Group | None,
    *,
    mode: ReadMode,
    cancelled: Callable[[], bool],
) -> Page:
    """Recheck sealed membership independently from the currently displayed query."""
    selecting = mode == "select"
    capabilities = client.request("discover", {})
    available = False
    if selecting or selection:
        key = view.anchor[1] if selecting and view.anchor else ""
        if not selecting and selection:
            key = selection.key
        available = client.request("lookup", {"group_id": key, "limit": 1})["complete"] is True
    action = "lookup" if view.action == "links" else view.action
    result = client.request(action, view.request(), cancelled=cancelled)
    if action == "history_snapshot":
        result["items"] = result.pop("events")
        result["cursor"] = result["after"]
    page = Page(view, result, selection, available, capabilities)
    if selecting:
        count = int(str(page.totals["count"]))
        if not available or not count or not view.anchor:
            message = "Select a completed, non-empty group."
            raise ValueError(message)
        group = Group(
            view.anchor[1], count, str(result["membership_digest"]), str(result["snapshot"])
        )
        return replace(page, selection=group, visible=len(page.rows))
    if not selection:
        return page
    return _overlap(client, page, selection, cancelled, refreshing=mode == "refresh")


def _overlap(
    client: ResourceClient,
    page: Page,
    group: Group,
    cancelled: Callable[[], bool],
    *,
    refreshing: bool,
) -> Page:
    """Compare one page to full authorized membership, even outside the selected group."""
    if group.covers(page.view):
        membership = page.result
        visible: int | None = len(page.rows)
    else:
        versions = page.view.action == "query" and not page.view.grouping
        membership = client.request(
            "query",
            {
                "filters": {"group_id": group.key},
                "limit": 1,
                "fields": ["version_id"],
                "check_versions": [row["version_id"] for row in page.rows] if versions else [],
            },
            cancelled=cancelled,
        )
        visible = len(cast("list[str]", membership["matched_versions"])) if versions else None
    totals = cast("Record", membership["totals"])
    snapshot = str(membership["snapshot"])
    if (
        not page.available
        or totals["count"] != group.count
        or membership["membership_digest"] != group.digest
        or page.result.get("snapshot", snapshot) != snapshot
        or (not refreshing and group.snapshot != snapshot)
    ):
        raise AccessDeniedError
    return replace(page, selection=replace(group, snapshot=snapshot), visible=visible)


def columns(view: View) -> tuple[str, ...]:
    """Put identifying context first, including on narrow terminals."""
    if view.grouping:
        return (view.grouping.replace("_id", "").title(), "Versions", "Known B", "Key")
    if view.action == "query":
        return ("Name", "State", "Bytes", "Task", "Path")
    if view.action == "scan":
        return ("Name", "Status", "Bytes", "Links", "Path")
    if view.action == "history_snapshot":
        return ("Operation", "Outcome", "Reported path")
    return ("Kind", "Task / actor", "Evidence")


def cells(view: View, item: Record) -> tuple[Text, ...]:
    """Keep untrusted values out of Rich markup and escape handling."""
    values: tuple[object, ...]
    if view.grouping:
        totals = cast("Record", item["totals"])
        values = (
            item["group"] or item["key"],
            totals["count"],
            totals["logical_bytes"],
            item["key"],
        )
    elif view.action == "query":
        values = (
            str(item["path"]).rsplit("/", 1)[-1],
            "held" if item["blocked"] else item["state"],
            item["logical_bytes"],
            item["task"],
            item["path"],
        )
    elif view.action == "scan":
        values = (
            str(item["path"]).rsplit("/", 1)[-1],
            item["status"],
            item["logical_bytes"],
            item["links"],
            item["path"],
        )
    elif view.action == "history_snapshot":
        values = (item["operation"], item["outcome"], item["path"])
    else:
        values = (
            item.get("kind", "claim"),
            item.get("task") or item.get("actor"),
            item.get("path") or item.get("target") or item.get("source"),
        )
    return tuple(Text(clean(v)[:64] if v is not None else "?") for v in values)

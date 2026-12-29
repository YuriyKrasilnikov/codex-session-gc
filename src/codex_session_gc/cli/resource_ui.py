# Copyright (c) 2026
"""Authorized project review without a session home, helper or background mutations."""

from __future__ import annotations

import asyncio
import shlex
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, ClassVar, cast

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static

from . import resource_commands
from .console_display import clean
from .help_screen import HELP_BINDING, HelpScreen
from .resource_ui_dialogs import DECISIONS, FILTERS, GUIDE, Evidence, Prompt, decision
from .resource_ui_plan import Review
from .resource_ui_view import (
    GROUPING,
    Group,
    Page,
    View,
    cells,
    columns,
    describe,
    parse,
    read,
)

if TYPE_CHECKING:
    from rich.text import Text

    from .resource_commands import ResourceClient
    from .resource_ui_view import ReadMode, Record


def _cycle(options: tuple[str, ...], current: str) -> str:
    return options[(options.index(current) + 1) % len(options)]


def _session(item: Record, view: View) -> str:
    """Follow the selected session, a filtered event, or the displayed claim."""
    if view.anchor and view.anchor[0] == "session":
        return view.anchor[1]
    evidence = item.get("evidence")
    if isinstance(evidence, dict):
        filters = parse(view.expression)
        event_fields = {"session", "participant", "operation", "confidence", "before", "after"}
        if (view.anchor and view.anchor[0] in event_fields) or event_fields.intersection(filters):
            return str(evidence.get("session") or "")
    return str(item.get("session") or "")


def _links(item: Record, view: View) -> dict[str, View]:
    links = {}
    for name, field in (("Task", "task"), ("Versions", "resource_id")):
        if value := item.get(field):
            links[name] = View(name, "", anchor=(field, str(value)))
    if session := _session(item, view):
        links["Session"] = View("Session", "", anchor=("session", session))
    if version := item.get("version_id"):
        if view.action == "scan":
            return {"Versions": View("Exact version", "", anchor=("version_id", str(version)))}
        for name, action in (("Claims", "lookup"), ("Events", "events"), ("Uses", "links")):
            links[name] = View(name, "", action, ("version_id", str(version)))
    if target := item.get("target"):
        if view.anchor == ("version_id", target):
            target = item["version_id"]
        links["Related"] = View("Related", "", anchor=("version_id", str(target)))
    return links


class Browser(Screen[None]):
    """Keep results, navigation and explicit group selection independent."""

    BINDINGS: ClassVar = [
        HELP_BINDING,
        Binding("escape", "back", "Back", priority=True),
        Binding("slash", "filter", "Filter"),
        Binding("space", "select_group", "Select"),
        Binding("g", "review", "Review"),
        Binding("d", "decide", "Decision"),
        Binding("m", "plan", "Plan"),
        Binding("y", "status", "Status"),
        Binding("f", "scan('file')", "File"),
        Binding("k", "scan('directory')", "Directory"),
        Binding("h", "history", "History"),
        Binding("n", "page(1)", "Next"),
        Binding("p", "page(-1)", "Previous"),
        Binding("r", "refresh_page", "Refresh"),
        Binding("i", "info", "Totals"),
        Binding("x", "clear_group", "Clear"),
        Binding("b", "order('grouping')", "Group by"),
        Binding("s", "order('sort')", "Sort"),
        Binding("o", "order('direction')", "Reverse"),
        Binding("v", "link('Versions')", "Versions"),
        Binding("t", "link('Task')", "Task"),
        Binding("u", "link('Session')", "Session"),
        Binding("a", "link('Claims')", "Claims"),
        Binding("l", "link('Uses')", "Links"),
        Binding("e", "link('Events')", "Events"),
        Binding("j", "link('Related')", "Related"),
    ]
    CSS = """
    Browser { layout: vertical; }
    Browser Static { height: 1; padding: 0 1; }
    #scope { background: $primary; color: $text; text-style: bold; }
    #pin { color: $accent; }
    #notice { color: $warning; }
    #results { height: 1fr; }
    """

    def __init__(self, client: ResourceClient) -> None:
        """Use the same router and launch context as the other clients."""
        super().__init__()
        self.client = client
        self.view = View()
        self.page: Page | None = None
        self.selection: Group | None = None
        self.trail: list[View] = []
        self.operation = ""
        self.busy = False
        self.writing = False
        self.cancelled = False
        self.table: DataTable[Text] = DataTable(cursor_type="row", id="results")

    def compose(self) -> ComposeResult:
        """Reserve a scrollable area for rows even in compact terminals."""
        for name in ("scope", "summary", "pin"):
            yield Static(id=name, markup=False)
        yield self.table
        yield Static(id="notice", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        """Read one initial page on a worker."""
        self.table.focus()
        self.set_interval(1, self._clock)
        self.load_view(self.view)

    def _say(self, message: str) -> None:
        self.query_one("#notice", Static).update(clean(message))

    def _clock(self) -> None:
        if not self.page:
            return
        view = self.view
        ranking = f"{view.order} {view.direction}" if view.action == "query" else "registry"
        if view.action == "scan":
            ranking = "observed metadata"
        if stamp := self.page.result.get("evaluated_at"):
            age = datetime.now(UTC) - datetime.fromisoformat(str(stamp))
            ranking += f" · snapshot {max(0, int(age.total_seconds()))}s"
        self.query_one("#scope", Static).update(
            f"{clean(self.client.context.project)} / {clean(view.title)} · "
            f"p{1 + len(view.cursors)} · {ranking} · {clean(view.expression)}"
        )

    def _show(self, page: Page) -> None:
        self.page, self.view, self.selection = page, page.view, page.selection
        self.table.clear(columns=True)
        self.table.add_columns(*columns(self.view))
        for row in page.rows:
            self.table.add_row(*cells(self.view, row))
        self.table.move_cursor(row=self.view.row, animate=False)
        self._clock()
        self.query_one("#summary", Static).update(page.summary())
        self.query_one("#pin", Static).update(page.selected())
        self._say(
            "Enter details · N/P pages · S sort · O reverse · B group · I totals"
            if page.rows
            else "No visible matches · / edit filters · Esc back"
        )

        if page.available and self.selection and self.selection.covers(self.view):
            self._say("M live plan · D decision · Enter details · N/P pages · H history")
        elif self.view.action == "history_snapshot":
            self._say("U session claims · F inspect current file · I coverage")
        elif self.view.action == "scan":
            self._say("V exact registered version · Enter metadata · I gaps and totals")
        elif not page.rows and self.view.title == "Exact version":
            self._say("No visible registration for this version · Esc back")

    def _unavailable(self, message: str) -> None:
        self.page = None
        self.table.clear(columns=True)
        self.query_one("#scope", Static).update("Stale or unavailable · R refresh · Esc back")
        self.query_one("#summary", Static).update("")
        self.query_one("#pin", Static).update(
            "1 unresolved group · R refresh · X clear" if self.selection else ""
        )
        self._say(message)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Suspend navigation and writes during one outstanding request."""
        if self.busy and action not in ("back", "context_help"):
            return None
        if action in ("plan", "decide"):
            return bool(
                self.page
                and self.page.available
                and self.selection
                and self.selection.covers(self.view)
            )
        if action == "scan":
            return "scan" in self._actions()
        if action == "history":
            return "history_snapshot" in self._actions()
        return super().check_action(action, parameters)

    def load_view(self, view: View, *, push: bool = False, mode: ReadMode = "browse") -> None:
        """Run one bounded read, discarding cancelled responses."""
        if self.busy:
            return
        self.busy, self.cancelled = True, False
        self.refresh_bindings()
        self._say("Refreshing · previous page stale · Esc cancel")
        self.run_worker(self._fetch(view, push=push, mode=mode))

    async def _fetch(self, view: View, *, push: bool, mode: ReadMode) -> None:
        try:
            page = await asyncio.to_thread(
                read,
                self.client,
                view,
                self.selection,
                mode=mode,
                cancelled=lambda: self.cancelled,
            )
        except asyncio.CancelledError:
            if not self.cancelled:
                raise
            self._unavailable("Read cancelled · R retry")
        except resource_commands.FAILURES as error:
            self._unavailable(resource_commands.refusal(error))
        else:
            if self.cancelled:
                self._unavailable("Read cancelled · R retry")
                return
            if push:
                self.trail.append(replace(self.view, row=self.table.cursor_row))
            self._show(page)
        finally:
            self.busy = False
            self.refresh_bindings()

    def action_back(self) -> None:
        """Cancel an outstanding read, restore list position or exit at root."""
        if self.writing:
            self._say("Decision submitted · waiting for receipt")
        elif self.busy:
            self.cancelled = True
            self._say("Cancelling read…")
        elif self.trail:
            self.load_view(self.trail.pop())
        else:
            self.app.exit()

    def action_context_help(self) -> None:
        """Do not issue any query when opening help."""
        self.app.push_screen(HelpScreen(GUIDE))

    def action_refresh_page(self) -> None:
        """Restart from a new snapshot with unchanged scope and filters."""
        self.load_view(self.view.reset(self.view.expression), mode="refresh")

    def action_page(self, step: int) -> None:
        """Use only cursors returned for the exact request."""
        cursors = self.view.cursors
        if step > 0 and self.page and (token := self.page.result.get("cursor")):
            cursors = (*cursors, str(token))
        elif step < 0 and cursors:
            cursors = cursors[:-1]
        else:
            self._say("Page boundary · R refresh")
            return
        self.load_view(replace(self.view, cursors=cursors, row=0))

    def action_filter(self) -> None:
        """Edit exact query fields without altering the selection."""
        if self.view.action == "query":
            self.app.push_screen(Prompt("Filters", FILTERS, self.view.expression), self._filter)

    def _filter(self, value: str | None) -> None:
        if value is None:
            return
        view = self.view.reset(value)
        try:
            view.request()
        except ValueError:
            self._say("Invalid filter · use distinct key=value terms outside parent scope")
            return
        self.load_view(view)

    def action_order(self, field: str) -> None:
        """Change one ranking property and discard cursors from the previous order."""
        view = self.view.reset(self.view.expression)
        if view.action != "query":
            return
        if field == "sort":
            view = replace(view, order=_cycle(view.orders, view.order))
        elif field == "direction":
            view = replace(view, direction="asc" if view.direction == "desc" else "desc")
        elif not view.anchor:
            grouping = _cycle(GROUPING, view.grouping)
            name = "Groups" if grouping == "group_id" else grouping.title() or "Versions"
            view = replace(view, grouping=grouping, title=name, order="size")
        self.load_view(view)

    def current(self) -> Record:
        """Get the highlighted record, never implicitly selected."""
        if self.page and self.page.rows:
            return self.page.rows[self.table.cursor_row]
        return {}

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Open a group or show an entire record with navigation hints."""
        if self.busy or event.row_key not in self.table.rows or not self.page:
            return
        item = self.page.rows[event.cursor_row]
        if not item:
            return
        field = self.view.grouping
        if field and item["key"] is not None:
            anchor = (field, str(item["key"]))
            title = str(item["group"] or item["key"])
            filters = [
                part
                for part in shlex.split(self.view.expression)
                if part.partition("=")[0] != field
            ]
            self.load_view(
                View(
                    title,
                    "",
                    anchor=anchor,
                    expression=shlex.join(filters),
                ),
                push=True,
            )
            return
        self.busy, self.cancelled = True, False
        self.refresh_bindings()
        self._say("Checking details · Esc cancel")
        self.run_worker(self._open_details(self.view, item))

    def _matches_snapshot(self, view: View, item: Record) -> bool:
        """Recheck the selected evidence without trusting the current row number."""
        if view.action == "query" and not view.grouping:
            # A version can have several claims. Check only version-wide state.
            result = self.client.request("lookup", {"version_id": item["version_id"], "limit": 1})
            rows = cast("list[Record]", result["items"])
            fields = ("version_id", "revision", "keep", "candidate", "blocked", "reasons")
            return bool(rows) and all(rows[0][key] == item[key] for key in fields)
        page = read(self.client, view, None, mode="browse", cancelled=lambda: self.cancelled)
        return item in page.rows

    async def _open_details(self, view: View, item: Record) -> None:
        """Display a checked snapshot only while its original screen is active."""
        try:
            matches = await asyncio.to_thread(self._matches_snapshot, view, item)
        except asyncio.CancelledError:
            if not self.cancelled:
                raise
            self._unavailable("Read cancelled · R retry")
        except resource_commands.FAILURES as error:
            self._unavailable(resource_commands.refusal(error))
        else:
            if self.cancelled:
                self._unavailable("Read cancelled · R retry")
            elif not matches:
                self._unavailable("Record changed · R refresh and reselect")
            elif self.app.screen is self and self.current() == item:
                self._say("Snapshot · R refresh")
                self.app.push_screen(
                    Evidence(
                        "Page snapshot · Esc then R to refresh\n"
                        "Esc then V versions · A claims · E events · L links · J related "
                        "· T task · U session\n\n" + describe(item)
                    )
                )
            else:
                self._say("Enter details · R refresh")
        finally:
            self.busy = False
            self.refresh_bindings()

    def action_link(self, name: str) -> None:
        """Open related contextual evidence without touching the selection."""
        if view := _links(self.current(), self.view).get(name):
            self.load_view(view, push=True)
        else:
            self._say("No such link on this row · Enter details")

    def action_info(self) -> None:
        """Show exact scope, coverage and aggregate evidence including overlapping holds."""
        if self.page:
            data = {k: v for k, v in self.page.result.items() if k not in ("items", "cursor")}
            if self.selection and self.page.available:
                data["selected_group"] = self.selection.key
            self.app.push_screen(Evidence(describe(self.view.request() | data)))

    def action_select_group(self) -> None:
        """Pin a whole completed group, irrespective of the visible matching subset."""
        if self.view.grouping != "group_id" or not (item := self.current()):
            self._say("Select on the Groups list · Esc back")
            return
        if self.selection:
            self._say("X clears the existing group before selecting another")
            return
        view = View("Selection", "", anchor=("group_id", str(item["key"])))
        self.load_view(view, push=True, mode="select")

    def action_clear_group(self) -> None:
        """Drop selection without changing the displayed page."""
        self.selection = None
        if self.page:
            self.page = replace(self.page, selection=None)
        self.refresh_bindings()
        self.query_one("#pin", Static).update("Selection cleared")

    def action_review(self) -> None:
        """Return to the full group, independent of any filter."""
        if self.selection:
            self.load_view(self.selection.review, push=True)
        else:
            self._say("Space selects a completed group first")

    def _actions(self) -> list[str]:
        return cast("list[str]", self.page.capabilities["actions"]) if self.page else []

    def action_scan(self, kind: str) -> None:
        """Observe only a submitted absolute name or one bounded directory level."""
        initial = str(self.current().get("path") or "")
        if kind == "directory" or not initial.isprintable():
            initial = ""
        self.app.push_screen(
            Prompt(
                f"Inspect {kind}",
                "Enter an absolute path. Inspect current metadata only. A reported name "
                "does not identify the current version or its creator. Directory review "
                "covers up to 100 entries on one level. I shows coverage gaps.",
                initial,
            ),
            lambda value: self._scan(kind, value),
        )

    def _scan(self, kind: str, value: str | None) -> None:
        if value:
            self.load_view(View(kind.title(), "", "scan", (kind, value)), push=True)

    def action_history(self) -> None:
        """Inspect a selected session as independent context only."""
        if "history_snapshot" not in self._actions():
            self._say("No history access for this view")
            return
        session = _session(self.current(), self.view)
        self.app.push_screen(
            Prompt(
                "Session ID",
                "Read imported session evidence only. A path or mention does not prove "
                "which version was used. No file or history changes.",
                session,
            ),
            self._history,
        )

    def _history(self, session: str | None) -> None:
        if session:
            self.load_view(View("History", "", "history_snapshot", ("session", session)), push=True)

    def action_plan(self) -> None:
        """Require explicit full selection review before live observation."""
        if (
            not self.page
            or not self.page.available
            or not self.selection
            or not self.selection.covers(self.view)
        ):
            self._say("G opens the full selection before planning")
            return
        actions = self._actions()
        if "plan" not in actions:
            self._say("No plan access")
            return
        self.app.push_screen(
            Review(self.client, group=self.selection.key, permitted="confirm" in actions),
            self._returned,
        )

    def action_status(self) -> None:
        """Look up an existing receipt independently of the selection."""
        self.app.push_screen(
            Prompt(
                "Operation ID",
                "Read the original outcome without repeating the action.",
                self.operation,
            ),
            self._status,
        )

    def _status(self, operation: str | None) -> None:
        if operation:
            self.app.push_screen(Review(self.client, operation=operation), self._returned)

    def _returned(self, operation: str | None) -> None:
        if operation:
            self.operation = operation
            self.action_refresh_page()

    def action_decide(self) -> None:
        """Present only permitted decisions and name the entire affected group."""
        page = self.page
        if (
            not page
            or not page.available
            or not self.selection
            or not self.selection.covers(self.view)
        ):
            self._say("G opens the full selection for decisions")
            return
        allowed = cast("list[str]", page.capabilities["decisions"])
        choices = [key for key in DECISIONS if key in allowed]
        if not choices:
            self._say("No group decision granted")
            return
        prompt = (
            f"Apply to ALL {self.selection.count} versions including other pages. "
            f"Group {self.selection.key}. No files removed. Enter one decision.\n"
            + "\n".join(f"{name} · {DECISIONS[name]}" for name in choices)
        )
        self.app.push_screen(
            Prompt("Group decision", prompt), lambda answer: self._apply(answer, choices)
        )

    def _apply(self, answer: str | None, choices: list[str]) -> None:
        if answer is None or not self.selection:
            return
        try:
            data = decision(answer, choices)
        except ValueError:
            self._say("Unknown decision or missing value · D retry")
            return
        data.update(group_id=self.selection.key, request_key=uuid.uuid4().hex)
        self.busy = self.writing = True
        self.refresh_bindings()
        self._say("Recording project decision…")
        self.run_worker(self._record(data))

    async def _record(self, data: Record) -> None:
        try:
            reply = await asyncio.to_thread(self.client.request, "decide", data)
        except resource_commands.FAILURES as error:
            self._unavailable(resource_commands.refusal(error))
        else:
            self.writing = False
            self.app.push_screen(Evidence("Decision recorded\n" + describe(reply)))
            self.busy = False
            self.action_refresh_page()
            return
        self.busy = self.writing = False
        self.refresh_bindings()


class Resources(App[None]):
    """Launch only project resources."""

    def __init__(self, client: ResourceClient) -> None:
        """Keep project authority outside editable input."""
        super().__init__()
        self.browser = Browser(client)

    def on_mount(self) -> None:
        """Isolate browser bindings from modals."""
        self.push_screen(self.browser)


def run(client: ResourceClient) -> None:
    """Open an authorized resource console."""
    Resources(client).run()

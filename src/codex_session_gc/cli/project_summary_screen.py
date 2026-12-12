# Copyright (c) 2026
# ruff: noqa: D102, D107, TC001, TC002
"""Read-only project summaries for the current matching histories."""

from __future__ import annotations

from sys import maxsize
from typing import ClassVar, Literal, cast

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import DataTable, Select, Static

from codex_session_gc.cli.help_screen import HELP_BINDING, HelpScreen, help_hint
from codex_session_gc.cli.summary_display import cwd_label, totals_label
from codex_session_gc.inventory.catalogue import SessionEntry
from codex_session_gc.inventory.query import Breakdown, Summary, summarize_catalogue


def _details(b: Breakdown) -> str:
    return " | ".join(
        f"{name}: {totals_label(getattr(b, name))}"
        for name in (
            "total",
            "main",
            "agent",
            "guardian",
            "unknown",
            "closed_agents",
            "active_or_open_agents",
            "unknown_status_agents",
        )
    )


class ProjectSummaryScreen(Screen[str | None]):
    """Inspect and drill down into an exact stored cwd without changing selection."""

    CSS = "ProjectSummaryScreen { overflow-y: auto; }"
    BINDINGS: ClassVar = [HELP_BINDING, Binding("escape", "back", "Back", priority=True)]

    def __init__(self, histories: tuple[SessionEntry, ...]) -> None:
        super().__init__()
        self.histories = histories
        self.paths: list[str] = []
        self.summary: Summary | None = None

    def compose(self) -> ComposeResult:
        yield Select(
            [
                ("All stored bytes", "stored_bytes"),
                ("Closed ordinary agent bytes", "closed_agent_bytes"),
            ],
            value="stored_bytes",
            allow_blank=False,
            id="project-rank",
        )
        yield Static("", id="project-overall", markup=False)
        yield DataTable(id="project-table", cursor_type="row")
        yield Static("", id="project-detail", markup=False)
        yield help_hint()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for column in (
            "Project (stored cwd)",
            "Total",
            "Main",
            "Agent",
            "Guardian",
            "Unknown",
            "Closed",
        ):
            table.add_column(column)
        self._render_summary()
        table.focus()

    def _render_summary(self) -> None:
        rank = cast(
            'Literal["stored_bytes", "closed_agent_bytes"]',
            self.query_one("#project-rank", Select).value,
        )
        summary = summarize_catalogue(self.histories, rank)
        self.summary = summary
        self.query_one("#project-overall", Static).update(
            Text("Overall\n" + _details(summary.overall))
        )
        table = self.query_one(DataTable)
        cursor = table.cursor_row
        table.clear()
        self.paths = [row.cwd for row in summary.projects]
        for ordinal, row in enumerate(summary.projects):
            b = row.breakdown
            label, truncated = cwd_label(row.cwd, 30)
            table.add_row(
                Text(f"{ordinal + 1}: {label}{'…' if truncated else ''}"),
                *(
                    str(x.known_stored_bytes) + ("+" if x.stored_bytes is None else "")
                    for x in (b.total, b.main, b.agent, b.guardian, b.unknown, b.closed_agents)
                ),
                key=row.cwd,
            )
        if table.row_count:
            table.move_cursor(row=min(cursor, table.row_count - 1))
        self._render_detail()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "project-rank" and self.is_mounted:
            self._render_summary()

    def _render_detail(self) -> None:
        table = self.query_one(DataTable)
        summary = self.summary
        detail = ""
        if summary is not None and 0 <= table.cursor_row < len(summary.projects):
            row = summary.projects[table.cursor_row]
            detail = f"Directory: {cwd_label(row.cwd, maxsize)[0]}\n{_details(row.breakdown)}"
        self.query_one("#project-detail", Static).update(Text(detail))

    def _event_is_current(self, event: DataTable.RowHighlighted | DataTable.RowSelected) -> bool:
        table = self.query_one(DataTable)
        return (
            event.data_table is table
            and table.row_count > 0
            and event.cursor_row == table.cursor_row
            and event.row_key == table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        )

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if self._event_is_current(event):
            self._render_detail()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if self._event_is_current(event) and 0 <= event.cursor_row < len(self.paths):
            self.dismiss(self.paths[event.cursor_row])

    def action_context_help(self) -> None:
        row = self.query_one(DataTable).cursor_row
        context = "Project summary"
        topics = ["project_summary"]
        if self.summary and 0 <= row < len(self.summary.projects):
            project = self.summary.projects[row]
            context += f" · {cwd_label(project.cwd, 120)[0]}"
            if project.breakdown.total.stored_bytes is None:
                topics.append("incomplete_size")
        self.app.push_screen(HelpScreen(context, *topics))

    def action_back(self) -> None:
        self.dismiss(None)

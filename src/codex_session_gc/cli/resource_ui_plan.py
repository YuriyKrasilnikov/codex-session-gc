# Copyright (c) 2026
"""Paged observation and explicit confirmation for one closed project output group."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, ClassVar, cast

from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Footer, Static

from . import resource_commands
from .console_display import clean
from .help_screen import HELP_BINDING, HelpScreen
from .resource_ui_dialogs import Prompt
from .resource_ui_view import describe

if TYPE_CHECKING:
    from textual.app import ComposeResult

    from .resource_commands import ResourceClient
    from .resource_ui_view import Record

_HELP = (
    "N/P pages · ↑↓ scroll · Esc back. The plan freezes every name in one completed "
    "group. Candidates require a private, finished job with no other writers, handles, "
    "aliases or name reuse. Keep, active consumers, missing or disputed versions and "
    "other gaps can prevent removal. A confirmed removal unlinks one name. It does not "
    "prove recovered bytes. Save the operation ID before submitting. Use status after "
    "interruption. Uncertain means the effect is unresolved. Do not assume success or retry "
    "with another ID. Confirmed, refused and unattempted describe individual outcomes."
)
_LIMIT = 25


class Review(ModalScreen[str | None]):
    """Keep a frozen plan or a receipt separate from the mutable browser."""

    BINDINGS: ClassVar = [
        HELP_BINDING,
        Binding("escape", "back", "Back", priority=True),
        Binding("n", "page(1)", "Next"),
        Binding("p", "page(-1)", "Previous"),
        Binding("c", "confirm", "Confirm"),
    ]
    CSS = """
    Review { background: $surface; }
    Review VerticalScroll { height: 1fr; padding: 0 1; }
    Review Static { height: auto; }
    #effect { background: $primary; padding: 0 1; }
    #progress { color: $warning; height: 1; }
    """

    def __init__(
        self,
        client: ResourceClient,
        *,
        group: str | None = None,
        operation: str = "",
        permitted: bool = False,
    ) -> None:
        """A receipt lookup never enables confirmation."""
        super().__init__()
        self.client, self.group, self.operation = client, group, operation
        self.permitted = permitted and bool(group) and not operation
        self.plan: Record = {}
        self.start_at = 0
        self.more = False
        self.pending = False
        self.dispatching = False
        self.ready = False

    def compose(self) -> ComposeResult:
        """Keep operation identity visible during submission and recovery."""
        yield Static(id="effect", markup=False)
        with VerticalScroll():
            yield Static(id="records", markup=False)
        yield Static(id="progress", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        """Observe a plan or look up the original operation."""
        self.query_one(VerticalScroll).focus()
        self._load(0)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Make confirmation inaccessible during reads, status or missing grants."""
        if action == "confirm":
            return (
                self.permitted
                and self.ready
                and not self.pending
                and bool(self.plan.get("eligible"))
            )
        return super().check_action(action, parameters)

    def _notice(self, message: str) -> None:
        self.query_one("#progress", Static).update(clean(message))

    def _load(self, offset: int) -> None:
        data: Record = {"limit": _LIMIT, "offset": offset}
        if self.operation:
            data["operation_id"] = self.operation
        elif self.plan:
            data["plan_id"] = self.plan["plan_id"]
        else:
            data["group_id"] = self.group
        self.start_at = offset
        self._request("status" if self.operation else "plan", data)

    def _request(self, action: str, data: Record) -> None:
        self.ready, self.pending = False, True
        self.refresh_bindings()
        self.query_one("#records", Static).update("")
        self.query_one("#effect", Static).update(
            f"Operation {clean(self.operation)}" if self.operation else "Observing group…"
        )
        self._notice("Applying approved plan…" if self.dispatching else "Reading…")
        self.run_worker(self._send(action, data))

    async def _send(self, action: str, data: Record) -> None:
        try:
            result = await asyncio.to_thread(self.client.request, action, data)
        except resource_commands.FAILURES as error:
            self._notice(
                "Check status with the saved ID"
                if self.dispatching
                else resource_commands.refusal(error)
            )
        else:
            if action == "confirm":
                self.dispatching = False
                self._load(0)
                return
            self._display(result)
        self.pending = self.dispatching = False
        self.refresh_bindings()

    def _display(self, result: Record) -> None:
        if self.operation:
            title = f"{result['result']} · Operation {self.operation}"
        else:
            if result["group_id"] != self.group or (
                self.plan and result["digest"] != self.plan["digest"]
            ):
                self._notice("Plan changed · close and review again")
                return
            self.plan = {k: v for k, v in result.items() if k not in ("items", "next_offset")}
            title = (
                f"{result['eligible']} eligible / {result['total']} names · recovered bytes unknown"
            )
        self.ready = True
        self.more = result["next_offset"] is not None
        rows = cast("list[Record]", result["items"])
        contents = [f"{i}. {describe(row)}" for i, row in enumerate(rows, self.start_at + 1)]
        if not self.operation:
            contents.insert(0, describe(self.plan))
        self.query_one("#effect", Static).update(clean(title))
        self.query_one("#records", Static).update("\n\n".join(contents))
        self.query_one(VerticalScroll).scroll_home(animate=False)
        self._notice(
            f"Page {self.start_at // _LIMIT + 1} · {'N more' if self.more else 'last'} · ↑↓ scroll"
        )

    def action_page(self, direction: int) -> None:
        """Continue through this exact plan or receipt only."""
        if self.pending or not self.ready:
            return
        if (direction > 0 and self.more) or (direction < 0 and self.start_at):
            self._load(self.start_at + direction * _LIMIT)

    def action_context_help(self) -> None:
        """Explain consequences without contacting the executor."""
        self.app.push_screen(HelpScreen(_HELP))

    def action_back(self) -> None:
        """Never represent an accepted submission as cancelled."""
        if self.dispatching:
            self._notice("Already submitted · save operation ID for status")
        else:
            self.dismiss(self.operation or None)

    def action_confirm(self) -> None:
        """Ask for an exact phrase tied to all eligible names across every page."""
        if not self.check_action("confirm", ()):
            return
        operation = uuid.uuid4().hex
        phrase = f"REMOVE {self.plan['eligible']}"
        text = (
            f"Save operation ID {operation} for recovery.\n"
            f"Group {self.group} · {self.plan['total']} reviewed names.\n"
            f"Unlink ALL {self.plan['eligible']} eligible names across every page. "
            "This cannot be undone. Changed or newly protected versions may be refused. "
            "Only proceed for finished outputs without independent writers or reuse.\n"
            f"Plan {self.plan['plan_id']} · digest {self.plan['digest']}\n"
            f"Type {phrase} to submit."
        )
        self.app.push_screen(
            Prompt("Confirm removal", text), lambda value: self._submit(value, operation, phrase)
        )

    def _submit(self, value: str | None, operation: str, phrase: str) -> None:
        if value != phrase or not self.check_action("confirm", ()):
            self._notice("Not submitted · plan unchanged")
            return
        self.permitted = False
        self.operation = operation
        self.dispatching = True
        self._request(
            "confirm",
            {
                "operation_id": operation,
                "plan_id": self.plan["plan_id"],
                "digest": self.plan["digest"],
                "confirm": True,
            },
        )

# Copyright (c) 2026
"""Keyboard and mouse dialogs that isolate drafts and passive evidence from actions."""

from __future__ import annotations

import shlex
from typing import TYPE_CHECKING, ClassVar

from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from .help_screen import HELP_BINDING, HelpScreen

if TYPE_CHECKING:
    from textual.app import ComposeResult

    from .resource_ui_view import Record

FILTERS = (
    "Separate key=value terms with spaces. Quote names with spaces. Empty clears. "
    'Example: task="run 3" producer=build min_size=1024 protected=false. '
    "Use exact path, directory, tag, group, group_id, creator, participant, session, "
    "purpose, type (.ext), operation, reason, state, confidence, dependency, resource_id, "
    "version_id, before or after (ISO UTC), min_size or max_size (bytes), "
    "protected or unknown_last_use (true or false). Return to change parent scope."
)

GUIDE = (
    "↑↓ move · Enter open · Esc back or cancel · N/P next/previous page · R refresh. "
    "B changes grouping, S changes sort, O reverses, / filters, I shows scope and totals. "
    "Space selects a whole completed group regardless of filters. X clears it. "
    "G reviews every selected version. D records a project decision only in full review. "
    "M observes the full selection. C in a plan opens a separate confirmation for all "
    "eligible names. Save the operation ID and use Y for status after interruption. "
    "H opens imported session evidence. A reported name alone cannot identify a version. "
    "From H, U finds registered session evidence. F inspects a current file. K inspects "
    "one directory level. I shows gaps. V from an observation checks the exact version ID "
    "for a visible registration. A replacement does not inherit the previous claims. "
    "J follows a visible dependency. Browsing never selects or removes files. "
    "V versions · A all claims and names · L active uses and dependencies · E events · "
    "T task · U session. Open a record for complete fields. "
    "A claim reports purpose. Only an attributed creation event supports creator. "
    "Use, editing and mentions do not prove creation. Unknown last use is not inactivity. "
    "Known logical bytes sum recorded lengths. Allocation may be shared. Neither proves "
    "recoverable space. Totals count versions once, groups and reasons may overlap. "
    "Query reads recorded evidence, which can be old. "
    "F asks for a path for a current observation. "
    "Check history coverage and attribution separately. "
    "R starts a new snapshot at page one. "
    "If access changes, reopen from an authorized launcher."
)


class Prompt(ModalScreen[str | None]):
    """Submit an explicit value only from this modal."""

    BINDINGS: ClassVar = [HELP_BINDING, Binding("escape", "back", "Back", priority=True)]
    CSS = """
    Prompt { background: $surface; }
    Prompt VerticalScroll { height: 1fr; padding: 0 1; }
    Prompt Static { height: auto; }
    Prompt Button { height: 1; border: none; width: 100%; }
    """

    def __init__(self, label: str, hint: str, initial: str = "") -> None:
        """Keep the local draft and its guidance together."""
        super().__init__()
        self.label, self.hint, self.initial = label, hint, initial

    def compose(self) -> ComposeResult:
        """Leave the input visible while long instructions scroll."""
        yield Static(f"{self.label} · F1 Help · Esc Cancel", markup=False)
        with VerticalScroll():
            yield Static(self.hint, markup=False)
        yield Input(value=self.initial, select_on_focus=False)
        yield Button("Submit · Enter", variant="primary")

    def on_mount(self) -> None:
        """Start editing without moving through explanatory text."""
        self.query_one(Input).focus()

    def action_back(self) -> None:
        """Discard the draft."""
        self.dismiss()

    def action_context_help(self) -> None:
        """Suspend input without touching the registry."""
        self.app.push_screen(HelpScreen(self.hint.replace("\n", " ")))

    def on_input_submitted(self) -> None:
        """Return this dialog's input to its single caller."""
        self.dismiss(self.query_one(Input).value)

    def on_button_pressed(self) -> None:
        """Submit with the mouse."""
        self.on_input_submitted()


class Evidence(ModalScreen[None]):
    """Scrollable literal text for a bounded observation."""

    BINDINGS: ClassVar = [HELP_BINDING, Binding("escape", "back", "Back", priority=True)]
    CSS = """
    Evidence { background: $surface; }
    Evidence VerticalScroll { height: 1fr; padding: 0 1; }
    Evidence Static { height: auto; }
    Evidence Button { height: 1; width: 100%; border: none; }
    """

    def __init__(self, body: str) -> None:
        """Keep captured fields separate from markup."""
        super().__init__()
        self.body = body

    def compose(self) -> ComposeResult:
        """Make Back reachable independently of scroll."""
        yield Button("Esc Back · F1 Help · ↑↓ Scroll")
        with VerticalScroll():
            yield Static(self.body, markup=False)

    def on_mount(self) -> None:
        """Enable immediate keyboard scrolling."""
        self.query_one(VerticalScroll).focus()

    def action_context_help(self) -> None:
        """Explain displayed observations offline."""
        self.app.push_screen(HelpScreen(GUIDE))

    def action_back(self) -> None:
        """Return without changing the current selection."""
        self.dismiss()

    def on_button_pressed(self) -> None:
        """Return with the mouse."""
        self.dismiss()


DECISIONS = {
    "keep": "Protect from removal.",
    "unkeep": "Release this project's Keep.",
    "candidate": "Mark for review. Does not authorize removal.",
    "withdraw": "Clear the candidate flag.",
    "review": "Set a review time, e.g. review 2030-01-01T00:00:00Z.",
    "annotate": 'Set purpose, e.g. annotate "temporary report".',
}


def decision(text: str, choices: list[str]) -> Record:
    """Require an offered decision and its exact argument count."""
    match shlex.split(text):
        case [name] if name in choices and name not in ("annotate", "review"):
            return {"decision": name}
        case ["annotate", purpose] if "annotate" in choices:
            return {"decision": "annotate", "purpose": purpose}
        case ["review", when] if "review" in choices:
            return {"decision": "review", "review_at": when}
        case _:
            message = "Enter one listed decision with its required value."
            raise ValueError(message)

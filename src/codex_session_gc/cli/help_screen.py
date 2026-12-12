# Copyright (c) 2026
"""Read-only, scrollable help for the current terminal view."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from codex_session_gc.cli.console_display import clean
from codex_session_gc.guidance import lookup

if TYPE_CHECKING:
    from textual.app import ComposeResult


HELP_BINDING = Binding("f1", "context_help", "Help")


def help_hint() -> Static:
    """Keep the shortcut visible even when a screen scrolls."""
    hint = Static("F1 Help · Esc Back", id="help-hint")
    hint.styles.dock = "bottom"
    return hint


class HelpScreen(ModalScreen[None]):
    """Keep the originating screen mounted and its shortcuts inactive."""

    BINDINGS: ClassVar = [Binding("escape,f1", "back", "Back", priority=True)]
    CSS = """
    HelpScreen { layout: vertical; background: $surface; }
    #help-controls { height: 1; background: $primary; color: $text; }
    #help-body { height: 1fr; padding: 0 1; }
    #help-text { height: auto; }
    """

    def __init__(self, context: str, *topics: str) -> None:
        """Snapshot only the current label and distinct local explanations."""
        super().__init__()
        self.answer = "\n\n".join(
            [clean(context), *(lookup(key).render() for key in dict.fromkeys(topics))]
        )

    def compose(self) -> ComposeResult:
        """Keep return keys visible while scrolling long explanations."""
        yield Static("Esc/F1 Back · ↑↓ Scroll · PgUp/PgDn", id="help-controls")
        with VerticalScroll(id="help-body"):
            yield Static(self.answer, id="help-text", markup=False)

    def action_back(self) -> None:
        """Resume the original screen with its existing focus and scroll offsets."""
        self.dismiss()

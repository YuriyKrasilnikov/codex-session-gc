# Copyright (c) 2026

"""Shared offline guidance and its matching release and live guide references."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Topic:
    """One local explanation selected by its exact public key."""

    key: str
    title: str
    explanation: str
    next_steps: tuple[str, ...]
    reference: str

    @property
    def guide(self) -> str:
        """Map the release document to the corresponding published section."""
        path, _, section = self.reference.partition("#")
        page = path.removeprefix("docs/").removesuffix(".md")
        return f"https://yuriykrasilnikov.github.io/codex-session-gc/guides/{page}/#{section}"

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-ready copy without any user or operation data."""
        return {
            "topic": self.key,
            "title": self.title,
            "explanation": self.explanation,
            "next_steps": list(self.next_steps),
            "guide": self.guide,
            "reference": self.reference,
        }

    def render(self) -> str:
        """Render the full answer without opening either reference."""
        return "\n".join(
            (
                f"{self.title} ({self.key})",
                self.explanation,
                *(f"- {step}" for step in self.next_steps),
                f"Release archive  {self.reference}",
                f"Live guide  {self.guide}",
            )
        )

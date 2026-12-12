# Copyright (c) 2026

"""Exact lookup of guidance shipped with the application."""

from __future__ import annotations

from codex_session_gc.guidance import compatibility, recovery, selection
from codex_session_gc.guidance.model import Topic

__all__ = ["Topic", "all_topics", "lookup"]

_TOPICS = recovery.TOPICS + selection.TOPICS + compatibility.TOPICS
_INDEX = {topic.key: topic for topic in _TOPICS}
if len(_INDEX) != len(_TOPICS):
    message = "Duplicate guidance topic."
    raise ValueError(message)


def all_topics() -> tuple[Topic, ...]:
    """List topics in guide order."""
    return _TOPICS


def lookup(key: str) -> Topic:
    """Accept only known keys without echoing untrusted input."""
    if isinstance(key, str) and key in _INDEX:
        return _INDEX[key]
    message = "Unknown topic. Run codex-session-gc explain to list topics."
    raise ValueError(message)

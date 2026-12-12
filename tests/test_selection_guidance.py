# Copyright (c) 2026
# ruff: noqa: S101

"""Offline explanations preserve selection boundaries and machine output."""

from __future__ import annotations

import json
from argparse import Namespace
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.cli.storage_display import run_storage, run_storage_diagnostics
from codex_session_gc.guidance.selection import TOPICS, retention_hints
from codex_session_gc.planning.closed_work import ClosedWorkReason

if TYPE_CHECKING:
    from pathlib import Path


def test_reason_coverage_and_first_seen_order() -> None:
    """Give one hint per observed reason without classifying arbitrary input."""
    reasons = [reason.value for reason in reversed(ClosedWorkReason)]
    expected = {topic.key: topic for topic in TOPICS}
    assert len(expected) == len(TOPICS)
    assert retention_hints(iter([*reasons, *reasons])) == [
        f"{expected[key].title} · codex-session-gc explain {key}" for key in reasons
    ]
    assert retention_hints([]) == []
    assert retention_hints(["storage", "keep ", "unknown_keep", "keep\napply", "KEEP"]) == []


@pytest.mark.parametrize(
    ("key", "terms"),
    [
        ("storage_size", ("conditional_reclaim_bytes", "shared_retained_bytes", "free disk")),
        ("incomplete_size", ("lower bound", "exact zero")),
        ("empty_selection", ("retained", "errors")),
        ("hidden_selection", ("missing IDs", "unavailable")),
        ("selection", ("case-sensitive", "minimum", "maximum")),
        ("rules", ("ordinary agents", "original cutoff", "authorization")),
        ("work_groups", ("spawn descendants", "Guardian", "attachments")),
        ("preview", ("witness", "cannot authorize")),
        ("project_summary", ("descending", "complete", "ascending paths")),
        ("storage", ("Logical", "Allocated", "SQL")),
        ("confirmation", ("consent", "without a second prompt")),
        ("storage_diagnostics", ("coverage", "provider links")),
        ("attached_thread_exists", ("separately", "receipt", "fresh source preview")),
        ("required_by_retained_consumer", ("witness", "provider rollout")),
        ("recent_or_unknown_last_activity", ("strictly", "UTC", "exact IDs")),
        ("loaded_or_active_work_member", ("idle", "whole work group")),
        ("unknown_guardian_association", ("historical parent", "spawn ownership")),
    ],
)
def test_distinctions(key: str, terms: tuple[str, ...]) -> None:
    """Keep consequential distinctions available without opening a guide."""
    topic = next(item for item in TOPICS if item.key == key)
    answer = " ".join((topic.explanation, *topic.next_steps))
    for term in terms:
        assert term in answer


@pytest.mark.parametrize("diagnostics", [False, True])
def test_storage_terminal_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, diagnostics: bool
) -> None:
    """Keep the help command out of both storage JSON formats."""
    args = Namespace(
        home=tmp_path,
        json=False,
        offset=0,
        limit=1,
        objects="all",
        providers=False,
        thread=None,
        rollout=None,
    )
    run = run_storage_diagnostics if diagnostics else run_storage
    key = "storage_diagnostics" if diagnostics else "storage"
    assert run(args) == 0
    assert capsys.readouterr().out.endswith(f"codex-session-gc explain {key}\n")
    args.json = True
    assert run(args) == 0
    output = capsys.readouterr().out
    assert "codex-session-gc explain" not in output
    assert ("page" if diagnostics else "objects") in json.loads(output)

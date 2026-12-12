# Copyright (c) 2026

"""Compatibility explanations use only the existing local observation or decision."""

from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

import pytest

from codex_session_gc import diagnostics
from codex_session_gc.cli.support import add_support_commands
from codex_session_gc.compatibility.catalog import LookupState
from codex_session_gc.diagnostics import STATUS_TOPICS, Observation, Status
from codex_session_gc.guidance import lookup
from codex_session_gc.guidance.compatibility import (
    LOOKUP_TOPICS,
    TOPICS,
    doctor_topics,
    support_topic,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_typed_coverage() -> None:
    """New local or catalog outcomes require an intentional route."""
    if set(STATUS_TOPICS) != set(Status) or set(LOOKUP_TOPICS) != set(LookupState):
        pytest.fail("Incomplete diagnostic or catalog guidance")
    keys = {topic.key for topic in TOPICS}
    if not keys.issuperset(STATUS_TOPICS.values()) or "unknown" in keys:
        pytest.fail("Diagnostic keys escaped their domain")
    for state in LookupState:
        if support_topic(state.value) != state.value or lookup(state.value) not in TOPICS:
            pytest.fail(f"Catalog outcome needs exact guidance for {state}")


@pytest.mark.parametrize(
    ("outcome", "key"),
    [
        ("channel_unavailable", "channel_unavailable"),
        ("first_client_upgrade_required", "first_client_upgrade_required"),
        ("unknown", "support_unknown"),
        ("unavailable", "support_unavailable"),
        ("superseded", "superseded"),
        ("supported_as_observed", "supported"),
        ("publication_pending", "channel_unavailable"),
        ("refused", "support_refused"),
        ("unknown: withdrawn", "compatibility"),
    ],
)
def test_support_outcome(outcome: str, key: str) -> None:
    """The CLI and screen can select support advice without parsing error text."""
    if support_topic(outcome) != key or lookup(key) not in TOPICS:
        pytest.fail(f"Unexpected advice for {outcome}")


def test_doctor_advice_is_a_projection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Multiple independent issues survive without a fresh inspection or report changes."""
    report = replace(
        diagnostics.inspect_compatibility(tmp_path, None),
        channel={"status": "withdrawn"},
        configured_channel={"status": "target_unassessed"},
        actions=(diagnostics.StatusAction("reconnect_mcp", "", enabled=True, reason=""),),
    )
    before = asdict(report)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", pytest.fail)
    text = diagnostics.terminal(report)
    for key in (
        "helper_unavailable",
        "missing_required",
        "withdrawn",
        "target_unassessed",
        "mcp_connection",
    ):
        if text.count(f"codex-session-gc explain {key})") != 1:
            pytest.fail(f"Missing or duplicated advice for {key}")
    if asdict(report) != before or "artifact_topics" in before:
        pytest.fail("Guidance changed the serialized observation")


def test_local_context(tmp_path: Path) -> None:
    """The same enum value names distinct helper, schema and incomplete checks."""
    report = diagnostics.inspect_compatibility(tmp_path, None)
    item = Observation("synthetic", None, Status.MISMATCH, "channel_unavailable")
    observed = replace(
        report,
        helper=item,
        databases=(item, item, replace(item, status=Status.UNKNOWN)),
    )
    keys = doctor_topics(observed)
    if keys[:3] != ("helper_mismatch", "doctor_mismatch", "doctor_unknown"):
        pytest.fail(f"Role-specific or deduplicated guidance lost in {keys}")
    if "channel_unavailable" in keys:
        pytest.fail("An error detail incorrectly selected a catalog action")


def test_support_help(capsys: pytest.CaptureFixture[str]) -> None:
    """Explain the consequences of check and update before either operation runs."""
    parser = argparse.ArgumentParser()
    add_support_commands(parser.add_subparsers(dest="support_action", required=True))
    for command, words in (
        ("check", "without changing the selection"),
        ("update", "change the saved selection"),
        ("status", "offline"),
        ("reset", "bundled assessment"),
    ):
        with pytest.raises(SystemExit, match=r"^0$"):
            parser.parse_args([command, "--help"])
        text = " ".join(capsys.readouterr().out.split())
        if words not in text or "codex-session-gc explain support_unknown" not in text:
            pytest.fail(f"Missing guidance for support {command}")

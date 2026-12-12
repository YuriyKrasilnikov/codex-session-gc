# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from codex_session_gc import sqlite_engine
from codex_session_gc.cli import main as cli
from codex_session_gc.cli.console_display import result_text
from codex_session_gc.guidance import all_topics, lookup

if TYPE_CHECKING:
    from typing import Never


def test_offline_topic_discovery_and_lookup(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected(*_args: object, **_kwargs: object) -> Never:
        pytest.fail("Help must not access the home or start an operation")

    monkeypatch.setattr(Path, "home", unexpected)
    monkeypatch.setattr(Path, "expanduser", unexpected)
    monkeypatch.setattr(cli, "_run_cleanup", unexpected)
    monkeypatch.setattr(sqlite_engine, "connect", unexpected)
    monkeypatch.setattr(asyncio, "run", unexpected)

    assert cli.main(["explain"]) == 0
    listing = capsys.readouterr().out
    assert "codex-session-gc explain TOPIC" in listing
    assert cli.main(["explain", "--json"]) == 0
    topics = json.loads(capsys.readouterr().out)["topics"]
    assert topics == [{"topic": t.key, "title": t.title} for t in all_topics()]
    assert len({t.key for t in all_topics()}) == len(topics)
    assert all(t.key in listing for t in all_topics())

    assert cli.main(["explain", "lost_response", "--json"]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply == lookup("lost_response").as_dict()
    assert reply["reference"] == "docs/recovery.md#cleanup"
    assert (
        reply["guide"]
        == "https://yuriykrasilnikov.github.io/codex-session-gc/guides/recovery/#cleanup"
    )
    assert cli.main(["explain", "lost_response"]) == 0
    text = capsys.readouterr().out
    assert text == lookup("lost_response").render() + "\n"
    for term in ("--receipt", "filename UUID", "operation_id", "cleanup_status", "do not retry"):
        assert term in text


@pytest.mark.parametrize("key", ["recon", "RANDOM\x1b[2J", "unknown ", "../receipt"])
def test_unknown_topics_are_never_echoed(key: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ValueError, match="Unknown topic") as error:
        lookup(key)
    assert key not in str(error.value)
    assert cli.main(["explain", key, "--json"]) == cli.INVALID_INPUT_EXIT
    captured = capsys.readouterr()
    assert not captured.out
    assert key not in captured.err
    assert "codex-session-gc explain" in captured.err


@pytest.mark.parametrize("outcome", ["unknown", "partial"])
@pytest.mark.parametrize(
    "action", ["reconcile", "inspect_receipt", "original_consumer_required", "none"]
)
def test_only_the_reported_action_guides_recovery(outcome: str, action: str) -> None:
    text = result_text({"outcome": outcome, "recommended_action": action})
    assert f"codex-session-gc explain {action}" in text
    assert lookup(action).next_steps[0] in text
    assert ("reconcile" in text) == (action == "reconcile")
    assert "do not retry" in text


@pytest.mark.parametrize("outcome", ["unknown", "partial"])
@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"recommended_action": None},
        {"recommended_action": "lost_response"},
        {"recommended_action": ["reconcile"]},
    ],
)
def test_missing_or_unrecognized_advice_cannot_select_an_action(
    outcome: str, fields: dict[str, object]
) -> None:
    text = result_text({"outcome": outcome, **fields})
    assert f"codex-session-gc explain {outcome}" in text
    assert "do not retry" in text
    assert "to reconcile" not in text


def test_json_cleanup_report_does_not_gain_guidance(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = {"outcome": "partial", "recommended_action": "inspect_receipt"}
    status = 4
    monkeypatch.setattr(cli, "_run_cleanup", lambda _: (report.copy(), status))
    assert cli.main(["reconcile", "--online", "--receipt", "example", "--json"]) == status
    assert capsys.readouterr().out == json.dumps(report, sort_keys=True) + "\n"


def test_recovery_topics_distinguish_observation_from_replay() -> None:
    text = lookup("reconcile").render()
    for term in (
        "append evidence",
        "never repeats deletion",
        "reconcile --online --receipt",
        "cleanup_status",
        "Only cleanup-enabled MCP",
        "reconcile_cleanup",
    ):
        assert term in text
    assert "still be running" in lookup("not_dispatched").render()
    assert "resolve the original attempt first" in lookup("stale_preview").render()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--example=private"],
        ["--json=private"],
        ["--private"],
        ["-h=private"],
        ["lost_response", "private"],
        ["lost_response", "--json", "private\x1b[2J"],
        ["--j"],
    ],
)
def test_invalid_explain_arguments_are_not_reflected(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["explain", *arguments]) == cli.INVALID_INPUT_EXIT
    captured = capsys.readouterr()
    assert not captured.out
    assert captured.err == "Usage: codex-session-gc explain [TOPIC] [--json]\n"

# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

import json
import sqlite3
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.cli import main as cli
from codex_session_gc.cli import timing_display
from codex_session_gc.cli.main import main
from codex_session_gc.execution import closed_work_facts
from codex_session_gc.execution.timing import Phase, interval
from tests.current_storage_fixture import _CHILD, _GRANDCHILD, _MAIN, _native_home, _source
from tests.test_preview import AGENT, ROOT, work_home

if TYPE_CHECKING:
    from pathlib import Path

_INVALID_INPUT_EXIT = 2
_UNAVAILABLE_EXIT = 3


def _arguments(home: Path) -> list[str]:
    return [
        "plan",
        "--online",
        "--home",
        str(home),
        "--cutoff",
        "2030-01-01T00:00:00Z",
        "--closed-work",
        _MAIN,
    ]


def test_explicit_closed_work_cli_is_read_only_and_subset_bounded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _native_home(tmp_path)
    before = _source(tmp_path)
    assert main([*_arguments(tmp_path), "--select-thread", _GRANDCHILD, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["kind"] == "closed_work_selection"
    assert report["roots"] == [_MAIN]
    assert report["selected"] == report["deletions"] == [_GRANDCHILD]
    assert not report["executable"]
    assert not report["closureCertified"]
    assert report["incomingReferencesComplete"]
    assert _source(tmp_path) == before


def test_closed_work_terminal_includes_exact_selection_and_native_boundary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _native_home(tmp_path)
    assert main(_arguments(tmp_path)) == 0
    output = capsys.readouterr().out
    assert _MAIN in output
    assert _CHILD in output
    assert _GRANDCHILD in output
    assert "CONDITIONAL PREVIEW" in output
    assert "Native ownership and fresh checks" in output


def test_selection_requires_root_and_valid_uuid(tmp_path: Path) -> None:
    for flags in (["--select-thread", _CHILD], ["--closed-work", "not-a-uuid"]):
        with pytest.raises(SystemExit) as failure:
            main(
                [
                    "plan",
                    "--online",
                    "--home",
                    str(tmp_path),
                    "--cutoff",
                    "2030-01-01T00:00:00Z",
                    *flags,
                ]
            )
        assert failure.value.code == _INVALID_INPUT_EXIT


def test_unknown_work_is_visible_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _native_home(tmp_path)
    arguments = _arguments(tmp_path)
    arguments[-1] = "11111111-1111-4111-8111-111111111111"
    assert main([*arguments, "--json"]) == _UNAVAILABLE_EXIT
    report = json.loads(capsys.readouterr().out)
    assert report["errors"]
    assert not report["executable"]


@pytest.mark.parametrize("source", ["cli", "mcp", "unknown"])
def test_public_root_origin_requires_positive_sql_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], source: str
) -> None:
    _native_home(tmp_path)
    with sqlite3.connect(tmp_path / "state_5.sqlite") as connection:
        connection.execute("UPDATE threads SET source=? WHERE id=?", (source, _MAIN))
    path = next(path for path in tmp_path.rglob("*.jsonl") if _MAIN in path.name)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["payload"]["source"] = source
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    for outside in tmp_path.rglob("*.jsonl"):
        lines = outside.read_text().splitlines()
        envelope = json.loads(lines[0])
        base = envelope["payload"].get("history_base")
        if isinstance(base, dict) and base.get("thread_id") == _MAIN:
            envelope["payload"].pop("history_base")
            lines[0] = json.dumps(envelope)
            outside.write_text("\n".join(lines) + "\n")
    before = _source(tmp_path)
    assert main([*_arguments(tmp_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (_MAIN in report["deletions"]) is (source == "cli")
    if source != "cli":
        assert {"id": _MAIN, "reason": "unknown_origin", "witness": None} in report["retained"]
    assert report["incomingReferencesComplete"]
    assert _source(tmp_path) == before


def test_plan_timing_is_presentation_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _native_home(tmp_path)
    before = _source(tmp_path)
    args = [*_arguments(tmp_path), "--select-thread", _GRANDCHILD, "--json"]
    assert main(args) == 0
    ordinary = json.loads(capsys.readouterr().out)
    assert main([*args, "--timings"]) == 0
    timed = json.loads(capsys.readouterr().out)
    timing = timed.pop("timings")
    assert timed == ordinary
    assert timing["scope"] == "preview"
    assert {phase["name"] for phase in timing["phases"]} >= {
        "sql_projection",
        "header_inventory",
        "selection_manifest",
    }
    assert _source(tmp_path) == before


def test_ineligible_plan_reports_unobserved_stages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _native_home(tmp_path)
    arguments = _arguments(tmp_path)
    arguments[-1] = "11111111-1111-4111-8111-111111111111"
    assert main([*arguments, "--json", "--timings"]) == _UNAVAILABLE_EXIT
    report = json.loads(capsys.readouterr().out)
    assert report["errors"]
    assert report["timings"]["counts_completion"] == "complete"
    assert "header_inventory" in report["timings"]["missing_phases"]


def test_keyboard_interruption_reports_only_partial_timings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Preserve the command interruption and expose completed timing evidence."""

    def interrupt(*_args: object) -> dict[str, object]:
        with interval(Phase.SQL_PROJECTION):
            raise KeyboardInterrupt

    records = []
    monkeypatch.setattr(cli, "preview_selection", interrupt)
    monkeypatch.setattr(timing_display, "interrupted", records.append)
    with pytest.raises(KeyboardInterrupt):
        main([*_arguments(tmp_path), "--json", "--timings"])
    assert not capsys.readouterr().out
    (record,) = records
    assert record["counts_completion"] == "interrupted"
    assert record["phases"][0]["name"] == "sql_projection"


def test_module_cli_requires_exact_ids_without_cutoff(tmp_path: Path) -> None:
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415

    _native_home(tmp_path)
    base = [
        sys.executable,
        "-m",
        "codex_session_gc",
        "plan",
        "--online",
        "--home",
        str(tmp_path),
        "--closed-work",
        _MAIN,
        "--json",
    ]
    refused = subprocess.run(base, capture_output=True, text=True, check=False)  # noqa: S603
    assert refused.returncode != 0
    assert "select-thread" in refused.stdout + refused.stderr
    result = subprocess.run(  # noqa: S603
        [*base, "--select-thread", _GRANDCHILD], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr + result.stdout
    report = json.loads(result.stdout)
    assert report["cutoff"] is None
    assert report["selected"] == report["deletions"] == [_GRANDCHILD]


def test_whole_root_and_explicit_selection_summarize_retained_histories(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    work_home(tmp_path)
    keep_dir = tmp_path / ".codex-session-gc"
    keep_dir.mkdir()
    with sqlite3.connect(keep_dir / "keep.sqlite3") as connection:
        connection.execute("CREATE TABLE kept_threads (thread_id TEXT PRIMARY KEY NOT NULL) STRICT")
        connection.execute("INSERT INTO kept_threads VALUES (?)", (str(AGENT.value),))
    calls = 0
    original = closed_work_facts.read_closed_work_facts

    def observe(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(closed_work_facts, "read_closed_work_facts", observe)
    base = _arguments(tmp_path)
    base[-1] = str(ROOT.value)
    explicit = ["--select-thread", str(ROOT.value), "--select-thread", str(AGENT.value)]
    reports = []
    for flags in ([], explicit):
        assert main([*base, *flags, "--json"]) == 0
        report = json.loads(capsys.readouterr().out)
        assert main([*base, *flags]) == 0
        output = capsys.readouterr().out
        summary = report["selection_summary"]
        assert f"Selected histories: 2; {summary['stored_bytes']} stored bytes" in output
        assert not report["executable"]
        assert not report["closureCertified"]
        assert any(item["id"] == str(AGENT.value) for item in report["retained"])
        reports.append(report)
    expected_cli_calls = 4
    assert calls == expected_cli_calls
    assert reports[0]["selection_summary"] == reports[1]["selection_summary"]
    for key in ("deletions", "retained", "conditional_reclaim_bytes", "errors"):
        assert reports[0][key] == reports[1][key]


def test_root_summary_preserves_unavailable_size_and_absent_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work_home(tmp_path)
    next((tmp_path / "sessions").glob(f"*-{AGENT.value}.jsonl")).unlink()
    known = next((tmp_path / "sessions").glob(f"*-{ROOT.value}.jsonl")).stat().st_size
    base = _arguments(tmp_path)
    base[-1] = str(ROOT.value)
    for flags in ([], ["--select-thread", str(ROOT.value), "--select-thread", str(AGENT.value)]):
        assert main([*base, *flags, "--json"]) == 0
        report = json.loads(capsys.readouterr().out)
        summary = report["selection_summary"]
        assert (summary["history_count"], summary["known_stored_bytes"]) == (2, known)
        assert (
            summary["stored_bytes"],
            summary["incomplete_history_count"],
            summary["missing"],
        ) == (None, 1, 0)
        assert any(item["reason"] == "owned_history_unavailable" for item in report["retained"])
        assert not report["errors"]
        assert not report["executable"]
        assert main([*base, *flags]) == 0
        assert f"at least {known} stored bytes; 1 histories incomplete" in capsys.readouterr().out
    absent = "11111111-1111-4111-8111-111111111111"
    assert main([*base, "--select-thread", absent, "--json"]) == _UNAVAILABLE_EXIT
    report = json.loads(capsys.readouterr().out)
    assert report["selection_summary"]["missing"] == 1
    assert "selected_thread_outside_closed_work" in report["errors"]
    assert not report["executable"]
    assert main([*base, "--select-thread", absent]) == _UNAVAILABLE_EXIT
    assert "selected_thread_outside_closed_work" in capsys.readouterr().out


@pytest.mark.parametrize("header", [b"", b"not a supported header\n"])
def test_root_preview_refuses_empty_or_malformed_header(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], header: bytes
) -> None:
    work_home(tmp_path)
    next((tmp_path / "sessions").glob(f"*-{ROOT.value}.jsonl")).write_bytes(header)
    base = _arguments(tmp_path)
    base[-1] = str(ROOT.value)
    assert main([*base, "--json"]) == _UNAVAILABLE_EXIT
    assert capsys.readouterr().out


@pytest.mark.parametrize(
    "cutoff", ["2030-01-01", "2030-01-01t01:00:00+03:00", "2030-01-01T00:00:00"]
)
def test_direct_cli_cutoff_requires_explicit_utc_timestamp(cutoff: str, tmp_path: Path) -> None:
    arguments = _arguments(tmp_path)
    arguments[arguments.index("--cutoff") + 1] = cutoff
    with pytest.raises(SystemExit) as failure:
        main(arguments)
    assert failure.value.code == _INVALID_INPUT_EXIT

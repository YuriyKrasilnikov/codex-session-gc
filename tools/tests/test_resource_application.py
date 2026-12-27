# Copyright (c) 2026
"""Check application observations against independently generated declarations."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest

from codex_session_gc.cli.resource_commands import ResourceClient
from tools.resource_workloads import application
from tools.resource_workloads.__main__ import Shape, generate
from tools.resource_workloads.application import (
    declarations,
    measure_first_page_series,
    run,
    verify_completion,
    verify_page,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_application_workload() -> None:
    """Multiple bounded groups and a second page match the oracle."""
    result = run(objects=260, size=518, lines=0)
    actual = (result["objects_registered"], result["unknown_declarations"], result["known_bytes"])
    if actual != (259, 1, 518):
        pytest.fail("incorrect workload aggregates")


def test_page_discrepancy() -> None:
    """A wrong observed size is rejected even when totals match."""
    response: dict[str, object] = {
        "items": [{"path": "p", "version_id": "a", "logical_bytes": 2}],
        "totals": {"count": 1, "logical_bytes": 1},
        "cursor": None,
    }
    with pytest.raises(ValueError, match="differs"):
        verify_page(response, [("p", "a", 1)], 0)


def test_completion_discrepancy() -> None:
    """A receipt cannot replace the observed completed state."""
    with pytest.raises(ValueError, match="differs"):
        verify_completion({"group_id": "g", "complete": True}, {"complete": False}, "g")


@pytest.mark.parametrize("change", ["missing", "substitute", "size", "unknown"])
def test_bad_declaration(tmp_path: Path, change: str) -> None:
    """Reject missing, substituted, wrong-size and false known declarations."""
    root = tmp_path / "fixture"
    generate(root, objects=3, events=0, seed=1, shape=Shape(2, "many", 0))
    path = root / "manifest.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    if change == "missing":
        rows.pop()
    elif change == "substitute":
        rows[1] = rows[0]
    elif change == "size":
        rows[0]["size"] = 7
    else:
        rows[2]["size"] = 0
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with pytest.raises(ValueError, match=r"differs|zip\(\) argument"):
        list(declarations(root, 3))


@pytest.mark.parametrize("samples", [19, 20, 21])
def test_first_page_series(samples: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the planned complete sample produces a diagnostic percentile."""
    client = create_autospec(ResourceClient, instance=True)
    response: dict[str, object] = {
        "items": [],
        "totals": {"count": 0, "logical_bytes": 0},
        "cursor": None,
        "snapshot": "revision",
        "membership_digest": "membership",
    }
    durations = iter(float(n) for n in range(1, samples + 1))
    monkeypatch.setattr(application, "_timed", lambda *_args: (response, next(durations)))
    report = measure_first_page_series(client, [], samples)
    if report["first_page_seconds"] != [float(n) for n in range(1, samples + 1)]:
        pytest.fail("individual measurements differ")
    accepted_sample_count = 20
    expected_p95 = 19.0 if samples == accepted_sample_count else None
    if report["diagnostic_p95_seconds"] != expected_p95:
        pytest.fail("incorrect diagnostic percentile")
    if report["acceptance"] != "not assessed":
        pytest.fail("diagnostic series must not claim acceptance")


def test_first_page_series_rejects_invalid_count() -> None:
    """Reject an empty series."""
    client = create_autospec(ResourceClient, instance=True)
    with pytest.raises(ValueError, match="positive"):
        measure_first_page_series(client, [], 0)


@pytest.mark.parametrize("failure", ["request", "oracle"])
def test_first_page_series_failure(failure: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Report a request refusal or oracle mismatch as an error."""
    client = create_autospec(ResourceClient, instance=True)
    calls = 0
    failed_attempt = 3

    def timed(*_args: object) -> tuple[dict[str, object], float]:
        nonlocal calls
        calls += 1
        if calls == failed_attempt and failure == "request":
            msg = "request refused"
            raise RuntimeError(msg)
        count = 1 if calls == failed_attempt and failure == "oracle" else 0
        return {
            "items": [],
            "totals": {"count": count, "logical_bytes": 0},
            "cursor": None,
            "snapshot": "revision",
            "membership_digest": "membership",
        }, 1.0

    monkeypatch.setattr(application, "_timed", timed)
    with pytest.raises(RuntimeError if failure == "request" else ValueError):
        measure_first_page_series(client, [], 20)
    if calls != failed_attempt:
        pytest.fail("series did not stop on failure")


@pytest.mark.parametrize("field", ["snapshot", "membership_digest"])
def test_first_page_series_changed_identity(field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject a changed selection even when the first page and totals are identical."""
    client = create_autospec(ResourceClient, instance=True)
    calls = 0

    def timed(*_args: object) -> tuple[dict[str, object], float]:
        nonlocal calls
        calls += 1
        response: dict[str, object] = {
            "items": [],
            "totals": {"count": 0, "logical_bytes": 0},
            "cursor": None,
            "snapshot": "revision",
            "membership_digest": "membership",
        }
        if calls > 1:
            response[field] = "changed"
        return response, 1.0

    monkeypatch.setattr(application, "_timed", timed)
    with pytest.raises(ValueError, match="differs"):
        measure_first_page_series(client, [], 20)


def test_actual_first_page_series() -> None:
    """Exercise 20 first pages through the real registry and resource client."""
    report = run(objects=4, size=6, lines=0, samples=20)
    expected_workload = (3, 1, 6, 0)
    workload = (
        report["objects_registered"],
        report["unknown_declarations"],
        report["known_bytes"],
        report["events_processed"],
    )
    if workload != expected_workload or not isinstance(report["registration_seconds"], float):
        pytest.fail("incorrect workload metadata")
    durations = report["first_page_seconds"]
    expected_samples = 20
    if not isinstance(durations, list) or len(durations) != expected_samples:
        pytest.fail("missing observations")
    if report["diagnostic_p95_seconds"] != sorted(durations)[18]:
        pytest.fail("incorrect nearest-rank percentile")
    if report["acceptance"] != "not assessed":
        pytest.fail("unexpected acceptance claim")

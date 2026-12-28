# Copyright (c) 2026
"""Check application observations against independently generated declarations."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, cast
from unittest.mock import create_autospec

import pytest

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.resources.access import AccessDeniedError
from codex_session_gc.sqlite_engine import OperationalError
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
    from collections.abc import Callable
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


def test_keep_probe_real() -> None:
    """Exercise both project scopes through actual resource clients and registry reopen."""
    result = run(objects=105, size=104, lines=0, keep=True)
    cases = result["cases"]
    expected_cases = 2
    if not isinstance(cases, list) or len(cases) != expected_cases:
        pytest.fail("missing probe cases")
    for case, expected_cursor in zip(cases, ("valid", "refused"), strict=True):
        if case["outcome"] != "confirmed" or case["cursor_after"] != expected_cursor:
            pytest.fail("incorrect Keep or cursor outcome")
        if case["usable_overlap"] and not (
            case["overlap_seconds"] > 0 and case["query_saw_initial_snapshot"]
        ):
            pytest.fail("unusable overlap reported as usable")
    if result["acceptance"] != "not assessed":
        pytest.fail("diagnostic probe claimed acceptance")


def test_keep_probe_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused concurrent Keep is reported separately and never counts as protected."""
    request = ResourceClient.request

    def refuse(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        if action == "decide" and data.get("request_key") == "overlap-same_project":
            raise AccessDeniedError
        return request(client, action, data, cancelled=cancelled)

    monkeypatch.setattr(ResourceClient, "request", refuse)
    result = run(objects=105, size=104, lines=0, keep=True)
    cases = result["cases"]
    if not isinstance(cases, list):
        pytest.fail("missing cases")
    case = cases[1]
    if (
        case["outcome"] != "access_refused"
        or case["usable_overlap"]
        or case["cursor_after"] != "valid"
    ):
        pytest.fail("refusal was treated as protection")


def test_keep_probe_input() -> None:
    """Reject an inadequate page set and mutually exclusive measurement modes."""
    with pytest.raises(ValueError, match="second page"):
        run(objects=2, size=1, lines=0, keep=True)
    with pytest.raises(ValueError, match="cannot be combined"):
        run(objects=105, size=104, lines=0, samples=20, keep=True)


def test_no_overlap_is_not_usable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A zero intersection of client-call intervals cannot qualify as overlap."""
    concurrent = application.concurrent_calls

    def separate(
        reader: ResourceClient,
        writer: ResourceClient,
        expected: list[application.Expected],
        operation: dict[str, object],
    ) -> tuple[float, float, float, float, dict[str, object] | None, dict[str, object] | None, str]:
        read_start, read_end, _write_start, _write_end, observed, receipt, outcome = concurrent(
            reader, writer, expected, operation
        )
        return read_start, read_end, read_end + 1, read_end + 2, observed, receipt, outcome

    monkeypatch.setattr(application, "concurrent_calls", separate)
    result = run(objects=105, size=104, lines=0, keep=True)
    cases = result["cases"]
    if not isinstance(cases, list) or any(case["usable_overlap"] for case in cases):
        pytest.fail("zero overlap was accepted")


@pytest.mark.parametrize("code", [5, 6, 261])
def test_sqlite_busy_is_distinct(monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    """SQLite busy and locked preserve an unconfirmed observation."""
    request = ResourceClient.request

    class BusyError(OperationalError):
        sqlite_errorcode: int

    def busy(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        if action == "decide" and data.get("request_key") == "overlap-same_project":
            error = BusyError("busy")
            error.sqlite_errorcode = code
            raise error
        return request(client, action, data, cancelled=cancelled)

    monkeypatch.setattr(ResourceClient, "request", busy)
    result = run(objects=105, size=104, lines=0, keep=True)
    cases = result["cases"]
    if not isinstance(cases, list):
        pytest.fail("missing cases")
    case = cases[1]
    if case["outcome"] != "sqlite_busy_or_locked" or case["usable_overlap"]:
        pytest.fail("busy was not distinguished from confirmation")


@pytest.mark.parametrize(
    "fault",
    ["receipt_key", "receipt_count", "path", "version_id", "blocked", "reasons", "revision"],
)
def test_false_keep_confirmation(monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    """Reject altered receipts or protected state before or after replay."""
    request = ResourceClient.request
    reads = 0

    def alter(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        nonlocal reads
        result = request(client, action, data, cancelled=cancelled)
        if action == "decide" and data.get("request_key") == "baseline-other_project":
            if fault == "receipt_key":
                return {**result, "request_key": "wrong"}
            if fault == "receipt_count":
                return {**result, "count": 0}
        if (
            action == "query"
            and "filters" in data
            and fault not in {"receipt_key", "receipt_count"}
        ):
            reads += 1
            rows = result["items"]
            if isinstance(rows, list) and len(rows) == 1 and (fault != "revision" or reads > 1):
                row = dict(rows[0])
                row[fault] = {
                    "path": "wrong",
                    "version_id": "wrong",
                    "blocked": False,
                    "reasons": [],
                    "revision": "wrong",
                }[fault]
                return {**result, "items": [row]}
        return result

    monkeypatch.setattr(ResourceClient, "request", alter)
    with pytest.raises(ValueError, match="differs"):
        run(objects=105, size=104, lines=0, keep=True)


def test_refusal_after_independent_commit_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    """A response lost after a foreign write cannot masquerade as a clean refusal."""
    request = ResourceClient.request

    def refuse_after_write(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        result = request(client, action, data, cancelled=cancelled)
        if action == "decide" and data.get("request_key") == "overlap-other_project":
            raise AccessDeniedError
        return result

    monkeypatch.setattr(ResourceClient, "request", refuse_after_write)
    with pytest.raises(ValueError, match="differs"):
        run(objects=105, size=104, lines=0, keep=True)


def test_unrelated_sqlite_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    """SQLite failures without a busy or locked code are not labelled contention."""
    request = ResourceClient.request

    def fail(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        if action == "decide" and data.get("request_key") == "overlap-same_project":
            msg = "unexpected failure"
            raise OperationalError(msg)
        return request(client, action, data, cancelled=cancelled)

    monkeypatch.setattr(ResourceClient, "request", fail)
    with pytest.raises(OperationalError, match="unexpected"):
        run(objects=105, size=104, lines=0, keep=True)


class BusyTestError(OperationalError):
    """SQLite contention with an explicit primary result code."""

    sqlite_errorcode = 5


def test_concurrent_read_busy_preserves_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy query retains the first case and the second write outcome."""
    request = ResourceClient.request
    queries = 0
    target_query = 2

    def query_busy(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        nonlocal queries
        if action == "query" and cancelled is not None:
            queries += 1
            if queries == target_query:
                msg = "busy"
                raise BusyTestError(msg)
        return request(client, action, data, cancelled=cancelled)

    monkeypatch.setattr(ResourceClient, "request", query_busy)
    cases = run(objects=105, size=104, lines=0, keep=True)["cases"]
    if not isinstance(cases, list):
        pytest.fail("missing cases")
    first, second = cases
    if first["verification"] != "complete" or second["outcome"] != "confirmed":
        pytest.fail("lost completed observations")
    if (
        second["query_outcome"] != "sqlite_busy_or_locked"
        or second["usable_overlap"]
        or second["sqlite_contention_phase"] != "concurrent_query"
    ):
        pytest.fail("busy query was not retained as incomplete")


def test_reopen_busy_retains_acknowledgement(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy reopen preserves the receipt and the completed independent case."""
    original = application.verify_replay

    def fail_reopen(
        writer: ResourceClient,
        dbpath: Path,
        operation: dict[str, object],
        receipt: dict[str, object],
        item: application.Expected,
    ) -> None:
        if operation["request_key"] == "overlap-same_project":
            msg = "busy"
            raise BusyTestError(msg)
        original(writer, dbpath, operation, receipt, item)

    monkeypatch.setattr(application, "verify_replay", fail_reopen)
    cases = run(objects=105, size=104, lines=0, keep=True)["cases"]
    if not isinstance(cases, list):
        pytest.fail("missing cases")
    first, second = cases
    if first["verification"] != "complete" or second["outcome"] != "acknowledged":
        pytest.fail("lost prior result or acknowledged receipt")
    if (
        second["sqlite_contention_phase"] != "target_reopen_and_replay"
        or second["verification"] != "pending"
        or second["usable_overlap"]
    ):
        pytest.fail("unverified acknowledgement was accepted")


def test_help_explains_probe(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Help identifies required inputs and the diagnostic boundary."""
    monkeypatch.setattr(sys, "argv", ["application", "--help"])
    with pytest.raises(SystemExit) as exc:
        application.main()
    if exc.value.code != 0:
        pytest.fail("help failed")
    text = capsys.readouterr().out
    if not all(word in text for word in ("--keep-probe", "101 objects", "--samples", "acceptance")):
        pytest.fail("probe help omitted its limits")


@pytest.mark.parametrize("request_key", ["baseline-other_project", "overlap-other_project"])
@pytest.mark.parametrize("bad_count", [None, True])
def test_invalid_keep_receipt(
    monkeypatch: pytest.MonkeyPatch, request_key: str, bad_count: object
) -> None:
    """A missing response or boolean count cannot acknowledge a Keep request."""
    request = ResourceClient.request

    def invalid(
        client: ResourceClient,
        action: str,
        data: dict[str, object],
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        if action == "decide" and data.get("request_key") == request_key:
            if bad_count is None:
                return cast("dict[str, object]", None)
            return {"request_key": request_key, "count": bad_count}
        return request(client, action, data, cancelled=cancelled)

    monkeypatch.setattr(ResourceClient, "request", invalid)
    with pytest.raises(ValueError, match="differs"):
        run(objects=105, size=104, lines=0, keep=True)

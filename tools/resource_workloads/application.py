# Copyright (c) 2026
"""Measure a bounded registration and query slice on disposable synthetic inputs."""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from pathlib import Path
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from tempfile import TemporaryDirectory
from threading import Event
from typing import TYPE_CHECKING, Never, cast

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.resources.access import AccessDeniedError, Grant, Right
from codex_session_gc.resources.registry import Registry
from codex_session_gc.resources.registry._manifest import MAX_ITEMS
from codex_session_gc.sqlite_engine import OperationalError
from tools.resource_workloads.__main__ import Shape, generate
from tools.resource_workloads.trial import _p95

if TYPE_CHECKING:
    from collections.abc import Iterator

type Record = dict[str, object]
type Expected = tuple[str, str, int]
PAGE_SIZE = 100
P95_SERIES_SIZE = 20


def _fail() -> Never:
    msg = "application observation differs from synthetic expectations"
    raise ValueError(msg)


def declarations(root: Path, objects: int) -> Iterator[tuple[Path | None, int | None]]:
    """Stream paired declarations and check their identity, paths and file sizes."""
    with (
        (root / "manifest.jsonl").open(encoding="utf-8") as manifest,
        (root / "oracle.jsonl").open(encoding="utf-8") as oracle,
    ):
        count = 0
        for index, (left, right) in enumerate(zip(manifest, oracle, strict=True)):
            actual = cast("Record", json.loads(left))
            expected = cast("Record", json.loads(right))
            identity = f"object-{index:09d}"
            if actual["id"] != identity or expected["id"] != identity:
                _fail()
            size = expected["size"]
            if size is None:
                if actual["size"] is not None or actual["path"] is not None:
                    _fail()
                yield None, None
            else:
                relative = f"files/{identity}"
                path = root / relative
                if (
                    type(size) is not int
                    or actual["path"] != relative
                    or actual["size"] != size
                    or path.stat().st_size != size
                ):
                    _fail()
                yield path, size
            count += 1
        if count != objects:
            _fail()


def _timed(client: ResourceClient, action: str, data: Record) -> tuple[Record, float]:
    start = time.perf_counter()
    result = client.request(action, data)
    return result, time.perf_counter() - start


def verify_batch(result: Record, paths: tuple[Path, ...], seen: set[str]) -> list[str]:
    """Verify every registration response against the submitted paths."""
    accepted = cast("list[Record]", result["accepted"])
    if result["rejected"] != [] or result["unchecked"] != 0 or result["complete"] is not False:
        _fail()
    if len(accepted) != len(paths):
        _fail()
    versions: list[str] = []
    for index, (row, path) in enumerate(zip(accepted, paths, strict=True)):
        version = row["version_id"]
        if row["index"] != index or row["path"] != str(path) or not isinstance(version, str):
            _fail()
        if not version or version in seen:
            _fail()
        seen.add(version)
        versions.append(version)
    return versions


def verify_completion(result: Record, observed: Record, group: str) -> None:
    """Check the completion receipt and the independently read group state."""
    if result.get("group_id") != group or result.get("complete") is not True:
        _fail()
    if observed.get("complete") is not True:
        _fail()


def register(
    client: ResourceClient, entries: list[tuple[Path, int]]
) -> tuple[list[Expected], float]:
    """Register independent bounded groups and retain verified version mappings."""
    expected: list[Expected] = []
    seen: set[str] = set()
    elapsed = 0.0
    for number, chunk in enumerate(batched(entries, MAX_ITEMS, strict=False)):
        paths = tuple(path for path, _ in chunk)
        data: Record = {
            "request_key": f"register-{number}",
            "group": "synthetic",
            "task": "synthetic",
            "producer": "synthetic",
            "purpose": "synthetic",
            "items": [{"path": str(path)} for path in paths],
            "chunked": True,
        }
        result, duration = _timed(client, "register", data)
        elapsed += duration
        versions = verify_batch(result, paths, seen)
        group = result["group_id"]
        if not isinstance(group, str) or not group:
            _fail()
        receipt, duration = _timed(
            client, "complete", {"group_id": group, "request_key": f"end-{number}"}
        )
        elapsed += duration
        state = client.request("lookup", {"group_id": group})
        verify_completion(receipt, state, group)
        expected.extend(
            (str(path), version, size)
            for (path, size), version in zip(chunk, versions, strict=True)
        )
    expected.sort()
    return expected, elapsed


def verify_page(response: Record, expected: list[Expected], offset: int) -> None:
    """Compare page order, membership and full-selection totals."""
    rows = cast("list[Record]", response["items"])
    actual = [(row["path"], row["version_id"], row["logical_bytes"]) for row in rows]
    totals = cast("Record", response["totals"])
    if (
        actual != expected[offset : offset + PAGE_SIZE]
        or totals["count"] != len(expected)
        or totals["logical_bytes"] != sum(size for _, _, size in expected)
        or bool(response["cursor"]) != (offset + PAGE_SIZE < len(expected))
    ):
        _fail()


def verified_first_page(client: ResourceClient, expected: list[Expected]) -> tuple[Record, float]:
    """Time one first-page request and verify it outside the timed interval."""
    response, seconds = _timed(client, "query", {"sort": "path", "limit": PAGE_SIZE})
    verify_page(response, expected, 0)
    return response, seconds


def validate_samples(samples: int) -> None:
    """Reject an empty measurement series."""
    if samples < 1:
        msg = "samples must be positive"
        raise ValueError(msg)


def measure_first_page_series(
    client: ResourceClient, expected: list[Expected], samples: int
) -> Record:
    """Measure verified repeats under uncontrolled local cache conditions."""
    validate_samples(samples)
    durations = []
    identity: tuple[str, str] | None = None
    for _ in range(samples):
        response, seconds = verified_first_page(client, expected)
        snapshot = response["snapshot"]
        membership = response["membership_digest"]
        if (
            not isinstance(snapshot, str)
            or not snapshot
            or not isinstance(membership, str)
            or not membership
        ):
            _fail()
        current = (snapshot, membership)
        if identity is None:
            identity = current
        elif current != identity:
            _fail()
        durations.append(seconds)
    return {
        "first_page_seconds": durations,
        "diagnostic_p95_seconds": _p95(durations) if samples == P95_SERIES_SIZE else None,
        "cache_conditions": "repeated requests with uncontrolled cache state",
        "acceptance": "not assessed",
    }


def measure_queries(client: ResourceClient, expected: list[Expected]) -> Record:
    """Time pages, a version filter and lookup in separate windows."""
    options: Record = {"sort": "path", "limit": PAGE_SIZE}
    first, first_seconds = verified_first_page(client, expected)
    _, repeat_seconds = verified_first_page(client, expected)
    second_seconds: float | None = None
    if first["cursor"]:
        second, second_seconds = _timed(client, "query", {**options, "cursor": first["cursor"]})
        verify_page(second, expected, PAGE_SIZE)
    selected_path, selected, selected_size = expected[0]
    filtered, filter_seconds = _timed(client, "query", {"filters": {"version_id": selected}})
    verify_page(filtered, [(selected_path, selected, selected_size)], 0)
    lookup, lookup_seconds = _timed(client, "lookup", {"version_id": selected})
    rows = cast("list[Record]", lookup["items"])
    if len(rows) != 1 or (rows[0]["path"], rows[0]["version_id"]) != (selected_path, selected):
        _fail()
    return {
        "first_page_seconds": first_seconds,
        "repeat_first_page_seconds": repeat_seconds,
        "second_page_seconds": second_seconds,
        "version_filter_seconds": filter_seconds,
        "lookup_seconds": lookup_seconds,
    }


def _sqlite_contention(error: OperationalError) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return type(code) is int and code & 0xFF in (SQLITE_BUSY, SQLITE_LOCKED)


def _validate_receipt(receipt: object, operation: Record) -> Record:
    if (
        not isinstance(receipt, dict)
        or set(receipt) != {"request_key", "count"}
        or receipt["request_key"] != operation["request_key"]
        or type(receipt["count"]) is not int
        or receipt["count"] != 1
    ):
        _fail()
    return cast("Record", receipt)


def concurrent_calls(
    reader: ResourceClient, writer: ResourceClient, expected: list[Expected], operation: Record
) -> tuple[float, float, float, float, Record | None, Record | None, str]:
    """Measure two calls and retain a refusal without hiding other failures."""
    started = Event()
    calls = 0

    def progress() -> bool:
        nonlocal calls
        calls += 1
        if calls > 1:
            started.set()
        return False

    def read() -> tuple[float, float, Record | None]:
        begin = time.perf_counter()
        try:
            response = reader.request(
                "query", {"sort": "path", "limit": PAGE_SIZE}, cancelled=progress
            )
            end = time.perf_counter()
        except OperationalError as error:
            if not _sqlite_contention(error):
                raise
            return begin, time.perf_counter(), None
        finally:
            started.set()
        verify_page(response, expected, 0)
        return begin, end, response

    def write() -> tuple[float, float, Record | None, str]:
        started.wait()
        begin = time.perf_counter()
        try:
            receipt = writer.request("decide", operation)
            end = time.perf_counter()
        except AccessDeniedError:
            return begin, time.perf_counter(), None, "access_refused"
        except OperationalError as error:
            if not _sqlite_contention(error):
                raise
            return begin, time.perf_counter(), None, "sqlite_busy_or_locked"
        return begin, end, _validate_receipt(receipt, operation), "acknowledged"

    with ThreadPoolExecutor(max_workers=2) as pool:
        reading = pool.submit(read)
        writing = pool.submit(write)
        read_start, read_end, observed = reading.result()
        write_start, write_end, receipt, outcome = writing.result()
    return read_start, read_end, write_start, write_end, observed, receipt, outcome


def _protected_row(writer: ResourceClient, item: Expected) -> Record:
    path, version, _ = item
    rows = cast(
        "list[Record]", writer.request("query", {"filters": {"version_id": version}})["items"]
    )
    if len(rows) != 1 or rows[0]["path"] != path or rows[0]["version_id"] != version:
        _fail()
    return rows[0]


def verify_replay(
    writer: ResourceClient, dbpath: Path, operation: Record, receipt: Record, item: Expected
) -> None:
    """Verify the protected target on reopen and after an idempotent replay."""
    _validate_receipt(receipt, operation)
    reopened = ResourceClient(Registry(dbpath), writer.context)
    before = _protected_row(reopened, item)
    if before["blocked"] is not True or "keep" not in cast("list[str]", before["reasons"]):
        _fail()
    replay = _validate_receipt(reopened.request("decide", operation), operation)
    if replay != receipt:
        _fail()
    after = _protected_row(reopened, item)
    if (
        after["revision"] != before["revision"]
        or after["blocked"] is not True
        or "keep" not in cast("list[str]", after["reasons"])
    ):
        _fail()


def _verify_cursor(
    reader: ResourceClient, expected: list[Expected], before: Record, *, changed: bool
) -> str:
    try:
        page = reader.request(
            "query", {"sort": "path", "limit": PAGE_SIZE, "cursor": before["cursor"]}
        )
    except AccessDeniedError:
        cursor = "refused"
    else:
        verify_page(page, expected, PAGE_SIZE)
        cursor = "valid"
    if cursor != ("refused" if changed else "valid"):
        _fail()
    return cursor


def _verify_unconfirmed(
    writer: ResourceClient, dbpath: Path, target: Expected, before: Record
) -> None:
    after = _protected_row(ResourceClient(Registry(dbpath), writer.context), target)
    if (
        after["revision"] != before["revision"]
        or after["blocked"] is not False
        or "keep" in cast("list[str]", after["reasons"])
    ):
        _fail()


def _keep_case(
    reader: ResourceClient,
    writer: ResourceClient,
    expected: list[Expected],
    dbpath: Path,
    case: tuple[str, Expected, Expected],
) -> Record:
    label = case[0]
    result: Record = {
        "case": label,
        "phase": "baseline_write",
        "verification": "pending",
        "usable_overlap": False,
    }
    try:
        _collect_keep_case(reader, writer, expected, (dbpath, case), result)
    except OperationalError as error:
        if not _sqlite_contention(error):
            raise
        result["sqlite_contention_phase"] = result["phase"]
    return result


def _collect_keep_case(
    reader: ResourceClient,
    writer: ResourceClient,
    expected: list[Expected],
    basis: tuple[Path, tuple[str, Expected, Expected]],
    result: Record,
) -> None:
    dbpath, case = basis
    label, target, baseline_target = case
    baseline: Record = {
        "decision": "keep",
        "request_key": "baseline-" + label,
        "version_id": baseline_target[1],
    }
    baseline_receipt, baseline_seconds = _timed(writer, "decide", baseline)
    _validate_receipt(baseline_receipt, baseline)
    result.update(
        {
            "baseline_keep_seconds": baseline_seconds,
            "baseline_outcome": "acknowledged",
            "phase": "baseline_reopen_and_replay",
        }
    )
    verify_replay(writer, dbpath, baseline, baseline_receipt, baseline_target)
    result.update({"baseline_outcome": "confirmed", "phase": "target_before"})
    unprotected = _protected_row(ResourceClient(Registry(dbpath), writer.context), target)
    if unprotected["blocked"] is not False or "keep" in cast("list[str]", unprotected["reasons"]):
        _fail()
    result["phase"] = "initial_query"
    before, _ = verified_first_page(reader, expected)
    if not before["cursor"]:
        _fail()
    operation: Record = {
        "decision": "keep",
        "request_key": "overlap-" + label,
        "version_id": target[1],
    }
    result["phase"] = "concurrent_calls"
    read_start, read_end, write_start, write_end, observed, receipt, outcome = concurrent_calls(
        reader, writer, expected, operation
    )
    overlap = max(0.0, min(read_end, write_end) - max(read_start, write_start))
    result.update(
        {
            "query_seconds": read_end - read_start,
            "keep_seconds": write_end - write_start,
            "overlap_seconds": overlap,
            "keep_start_after_query_start_seconds": write_start - read_start,
            "outcome": "acknowledged" if receipt is not None else outcome,
            "query_outcome": "sqlite_busy_or_locked" if observed is None else "observed",
        }
    )
    if observed is None:
        result["sqlite_contention_phase"] = "concurrent_query"
        same_snapshot = False
    else:
        if observed["membership_digest"] != before["membership_digest"]:
            _fail()
        same_snapshot = observed["snapshot"] == before["snapshot"]
        result["query_saw_initial_snapshot"] = same_snapshot
    if receipt is not None:
        result["phase"] = "target_reopen_and_replay"
        verify_replay(writer, dbpath, operation, receipt, target)
        result["outcome"] = "confirmed"
    else:
        result["phase"] = "target_after_unconfirmed"
        _verify_unconfirmed(writer, dbpath, target, unprotected)
    result["phase"] = "final_query"
    after, _ = verified_first_page(reader, expected)
    if after["membership_digest"] != before["membership_digest"]:
        _fail()
    changed = receipt is not None and label == "same_project"
    if (after["snapshot"] != before["snapshot"]) != changed:
        _fail()
    result["phase"] = "cursor_check"
    result["cursor_after"] = _verify_cursor(reader, expected, before, changed=changed)
    result["verification"] = "complete" if observed is not None else "incomplete"
    result["usable_overlap"] = receipt is not None and same_snapshot and overlap > 0
    result["phase"] = "complete" if observed is not None else "concurrent_query"


def keep_probe(
    reader: ResourceClient,
    writers: tuple[ResourceClient, ResourceClient],
    expected: list[Expected],
    foreign: list[Expected],
    dbpath: Path,
) -> Record:
    """Observe client-call overlap, not SQL transaction overlap or a performance guarantee."""
    if len(expected) <= PAGE_SIZE or len(foreign) < len(writers):
        msg = "keep probe requires a second page and two independent project files"
        raise ValueError(msg)
    participant, other = writers
    cases = [
        _keep_case(reader, other, expected, dbpath, ("other_project", foreign[0], foreign[1])),
        _keep_case(
            reader,
            participant,
            expected,
            dbpath,
            ("same_project", expected[-1], expected[-2]),
        ),
    ]
    return {
        "cases": cases,
        "acceptance": "not assessed",
        "overlap_scope": "client calls only; SQL transaction overlap is not established",
    }


def run(
    *, objects: int, size: int, lines: int, samples: int | None = None, keep: bool = False
) -> Record:
    """Generate fresh inputs and measure a registration and query slice."""
    if samples is not None:
        validate_samples(samples)
    if keep and (samples is not None or objects <= PAGE_SIZE + 1):
        msg = "keep probe requires a second page and cannot be combined with samples"
        raise ValueError(msg)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        fixture = root / "fixture"
        generate(fixture, objects=objects, events=0, seed=1, shape=Shape(size, "many", lines))
        entries: list[tuple[Path, int]] = []
        unknown = 0
        for path, length in declarations(fixture, objects):
            if path is None or length is None:
                unknown += 1
            else:
                entries.append((path, length))
        if unknown != 1 or sum(length for _, length in entries) != size:
            _fail()
        service = root / "service"
        service.mkdir()
        registry = Registry.create(service / "registry", ())
        context = registry.provision(Grant("owner", "project", "", frozenset(Right), (fixture,)))
        expected, seconds = register(ResourceClient(registry, context), entries)
        workload: Record = {
            "objects_registered": len(expected),
            "unknown_declarations": unknown,
            "known_bytes": sum(length for _, length in entries),
            "events_processed": 0,
            "registration_seconds": seconds,
        }
        client = ResourceClient(registry, context)
        if keep:
            participant = ResourceClient(
                registry,
                registry.provision(
                    Grant("participant", "project", "", frozenset(Right), (fixture,))
                ),
            )
            foreign_root = root / "foreign"
            foreign_root.mkdir()
            foreign_files = [foreign_root / "one", foreign_root / "two"]
            for path in foreign_files:
                path.write_bytes(b"x")
            other = ResourceClient(
                registry,
                registry.provision(
                    Grant("other", "independent", "", frozenset(Right), (foreign_root,))
                ),
            )
            foreign, _ = register(other, [(path, 1) for path in foreign_files])
            return {
                **workload,
                **keep_probe(client, (participant, other), expected, foreign, service / "registry"),
            }
        if samples is not None:
            return {**workload, **measure_first_page_series(client, expected, samples)}
        return {**workload, **measure_queries(client, expected)}


def main() -> None:
    """Emit aggregate measurements without synthetic identities or paths."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--objects", type=int, default=1000)
    parser.add_argument("--size", type=int, default=4096)
    parser.add_argument("--lines", type=int, default=0)
    parser.add_argument(
        "--samples", type=int, help="measure this many verified first-page requests"
    )
    parser.add_argument(
        "--keep-probe",
        action="store_true",
        help="diagnose query and Keep client-call overlap; requires over 101 objects, "
        "cannot combine with --samples; no transaction-overlap or acceptance claim",
    )
    args = parser.parse_args()
    report = run(
        objects=args.objects,
        size=args.size,
        lines=args.lines,
        samples=args.samples,
        keep=args.keep_probe,
    )
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()

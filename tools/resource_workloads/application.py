# Copyright (c) 2026
"""Measure a bounded registration and query slice on disposable synthetic inputs."""

from __future__ import annotations

import argparse
import json
import sys
import time
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Never, cast

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.resources.access import Grant, Right
from codex_session_gc.resources.registry import Registry
from codex_session_gc.resources.registry._manifest import MAX_ITEMS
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


def run(*, objects: int, size: int, lines: int, samples: int | None = None) -> Record:
    """Generate fresh inputs and measure a registration and query slice."""
    if samples is not None:
        validate_samples(samples)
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
    args = parser.parse_args()
    report = run(objects=args.objects, size=args.size, lines=args.lines, samples=args.samples)
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()

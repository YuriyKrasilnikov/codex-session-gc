# Copyright (c) 2026

"""Controlled local scan trial; this does not measure application performance."""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

from tools.resource_workloads.storage import storage_probe

if TYPE_CHECKING:
    from collections.abc import Iterator

WRITER_CAPACITY = 1048576


def _descriptors() -> int | None:
    try:
        return len(list(Path("/proc/self/fd").iterdir()))
    except OSError:
        return None


@dataclass(frozen=True)
class Scan:
    """One complete full rescan."""

    seconds: float
    first_file_seconds: float
    bytes_read: int
    writes: int
    descriptors: int | None


class _Writer:
    def __init__(self, scratch: Path) -> None:
        self.scratch = scratch
        self.done = threading.Event()
        self.ready = threading.Event()
        self.acknowledged: float | None = None
        self.created = threading.Event()
        self.errors: list[Exception] = []
        self.counter = 0
        self.peak = 0
        self.requested = 0.0
        self.stop_seconds = 0.0

    def write(self) -> None:
        try:
            with self.scratch.open("xb") as stream:
                self.created.set()
                while not self.done.is_set():
                    stream.write(b"x" * 4096)
                    stream.flush()
                    self.counter += 1
                    self.peak = max(self.peak, stream.tell())
                    self.ready.set()
                    if stream.tell() >= WRITER_CAPACITY:
                        stream.seek(0)
                self.acknowledged = time.perf_counter() - self.requested
        except OSError as error:
            self.errors.append(error)
        finally:
            self.ready.set()

    @contextmanager
    def active(self) -> Iterator[None]:
        thread = threading.Thread(target=self.write)
        thread.start()
        try:
            self.ready.wait()
            if self.errors:
                raise self.errors[0]
            yield
        finally:
            self.requested = time.perf_counter()
            self.done.set()
            thread.join()
            self.stop_seconds = time.perf_counter() - self.requested
            if self.created.is_set():
                self.scratch.unlink(missing_ok=True)
        if self.errors:
            raise self.errors[0]


def _scan(root: Path, writer: _Writer) -> Scan:
    started = time.perf_counter()
    before = writer.counter
    total = 0
    first = 0.0
    descriptors = None
    for index, path in enumerate(sorted((root / "files").iterdir())):
        with path.open("rb") as source:
            if index == 0:
                descriptors = _descriptors()
            while chunk := source.read(65536):
                total += len(chunk)
        if index == 0:
            first = time.perf_counter() - started
    writes = writer.counter - before
    return Scan(time.perf_counter() - started, first, total, writes, descriptors)


def _p95(samples: list[float]) -> float:
    return sorted(samples)[(95 * len(samples) + 99) // 100 - 1]


def _pair(root: Path, writer: _Writer) -> tuple[Scan, Scan]:
    # Request eviction of fixture payload only. Kernels may ignore this hint.
    for path in (root / "files").iterdir():
        with path.open("rb") as source:
            os.fsync(source.fileno())
            os.posix_fadvise(source.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return _scan(root, writer), _scan(root, writer)


class Trial(TypedDict):
    """Aggregate measurements from one paired experiment."""

    pairs: list[list[dict[str, Any]]]
    first_pass_p95_seconds: float
    warm_p95_seconds: float
    bytes_read: int
    peak_rss_native_units: int
    sampled_descriptor_peak: int | None
    unrelated_writes: int
    scan_seconds: float
    writer_only_writes: int
    writer_only_seconds: float
    cancel_ack_seconds: float | None
    stop_seconds: float
    disk_bytes: int
    scratch_peak_bytes: int
    disk_peak_bytes: int


def run(root: Path, *, samples: int = 5) -> Trial:
    """Pair first and repeat passes with a duration-matched writer-only control."""
    if samples < 1:
        msg = "samples must be positive"
        raise ValueError(msg)
    worker = _Writer(root / "unrelated-writer.tmp")
    with worker.active():
        pairs = [_pair(root, worker) for _ in range(samples)]
        scans = [scan for pair in pairs for scan in pair]
        duration = sum(scan.seconds for scan in scans)
        start = time.perf_counter()
        before = worker.counter
        time.sleep(duration)
        baseline = worker.counter - before
        baseline_seconds = time.perf_counter() - start
    disk = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    return {
        "pairs": [[asdict(scan) for scan in pair] for pair in pairs],
        "first_pass_p95_seconds": _p95([first.seconds for first, _ in pairs]),
        "warm_p95_seconds": _p95([warm.seconds for _, warm in pairs]),
        "bytes_read": sum(scan.bytes_read for scan in scans),
        "peak_rss_native_units": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "sampled_descriptor_peak": max(
            (scan.descriptors for scan in scans if scan.descriptors is not None), default=None
        ),
        "unrelated_writes": sum(scan.writes for scan in scans),
        "scan_seconds": duration,
        "writer_only_writes": baseline,
        "writer_only_seconds": baseline_seconds,
        "cancel_ack_seconds": worker.acknowledged,
        "stop_seconds": worker.stop_seconds,
        "disk_bytes": disk,
        "scratch_peak_bytes": worker.peak,
        "disk_peak_bytes": disk + worker.peak,
    }


def main() -> None:
    """Emit a JSON trial report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    report: dict[str, object] = {**run(args.root, samples=args.samples)}
    report["separate_storage_probe"] = storage_probe(args.root)
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()

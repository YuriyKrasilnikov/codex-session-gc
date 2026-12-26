# Copyright (c) 2026

"""Generate deterministic, disposable workload inputs and independent expectations."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import IO

MIN_OBJECTS = 3
UNKNOWN_INDEX = 2
MARKER = "PRIVATE-SYNTHETIC-MARKER-DO-NOT-STORE"


def _write(out: IO[str], value: object) -> None:
    out.write(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


@dataclass(frozen=True)
class Shape:
    """Independent file volume and layout parameters."""

    size: int = 4096
    layout: str = "large"
    lines: int = 0


def _length(index: int, objects: int, shape: Shape) -> int | None:
    if index == UNKNOWN_INDEX:
        return None
    if shape.layout == "large":
        return shape.size if index == 0 else 0
    rank = index if index < UNKNOWN_INDEX else index - 1
    return shape.size // (objects - 1) + (rank < shape.size % (objects - 1))


def _write_oracle(path: Path, count: int, shape: Shape) -> None:
    # Derive the reference directly from scenario rules, without reading the manifest or files.
    with path.open("w", encoding="utf-8") as target:
        for number in range(count):
            memberships = ["long-run"]
            if number == 0:
                memberships.append("week")
            if not number % 11:
                memberships.append("active-project")
            if number == UNKNOWN_INDEX:
                expected_size = None
            elif shape.layout == "large":
                expected_size = shape.size if not number else 0
            else:
                quotient, remainder = divmod(shape.size, count - 1)
                ordinal = number - int(number > UNKNOWN_INDEX)
                expected_size = quotient + int(ordinal < remainder)
            outcome = "unknown" if expected_size is None else "review"
            if expected_size is not None and not number % 17:
                outcome = "keep"
            _write(
                target,
                {
                    "id": f"object-{number:09d}",
                    "groups": memberships,
                    "size": expected_size,
                    "decision": outcome,
                    "coverage": "declared",
                },
            )


def _write_payload(path: Path, length: int, lines: int) -> None:
    with path.open("xb") as output:
        for byte, volume in ((b"x", length - lines), (b"\n", lines)):
            remaining = volume
            while remaining:
                count = min(65536, remaining)
                output.write(byte * count)
                remaining -= count


def generate(
    destination: Path,
    *,
    objects: int,
    events: int,
    seed: int,
    shape: Shape | None = None,
) -> None:
    """Write input streams and a separate oracle; refuse an existing destination."""
    shape = shape or Shape()
    size, layout, lines = shape.size, shape.layout, shape.lines
    if objects < MIN_OBJECTS or events < 0 or size < 0 or lines < 0 or lines > size:
        msg = "invalid workload dimensions"
        raise ValueError(msg)
    if layout not in {"large", "many"}:
        msg = "layout must be large or many"
        raise ValueError(msg)
    destination.mkdir(parents=True, exist_ok=False)
    files = destination / "files"
    files.mkdir()
    file_count = objects - 1 if layout == "many" else 1
    with (destination / "manifest.jsonl").open("w", encoding="utf-8") as manifest:
        for index in range(objects):
            identity = f"object-{index:09d}"
            groups = ["long-run", "week"] if index == 0 else ["long-run"]
            if index % 11 == 0:
                groups.append("active-project")
            # The first object is shared; the third has unknown size.
            length = _length(index, objects, shape)
            decision = "unknown" if length is None else ("keep" if index % 17 == 0 else "review")
            relative = None
            if length is not None and (index == 0 or layout == "many"):
                relative = f"files/{identity}"
                rank = index - int(index > UNKNOWN_INDEX)
                line_count = lines // file_count + int(rank < lines % file_count)
                _write_payload(destination / relative, length, line_count)
            _write(
                manifest,
                {
                    "id": identity,
                    "path": relative,
                    "groups": groups,
                    "size": length,
                    "decision": decision,
                },
            )
    _write_oracle(destination / "oracle.jsonl", objects, shape)
    with (destination / "events.jsonl").open("w", encoding="utf-8") as stream:
        for index in range(events):
            _write(
                stream,
                {
                    "sequence": index,
                    "object": f"object-{(index + seed) % objects:09d}",
                    "day": index % 7,
                    "project": "active-project" if index % 11 == 0 else "long-run",
                    "excluded_text": MARKER,
                },
            )
    with (destination / "append.jsonl").open("w", encoding="utf-8") as stream:
        for offset in range(min(events, 3)):
            _write(
                stream,
                {
                    "sequence": events + offset,
                    "object": f"object-{offset:09d}",
                    "day": offset,
                    "project": "long-run",
                    "excluded_text": MARKER,
                },
            )
    # A truncated trailing record represents an interrupted producer, not a valid event.
    (destination / "interrupted.jsonl").write_text('{"sequence":', encoding="utf-8")
    (destination / "scenario.json").write_text(
        json.dumps(
            {
                "seed": seed,
                "objects": objects,
                "events": events,
                "known_bytes": size,
                "layout": layout,
                "files": file_count,
                "lines": lines,
                "unknown_sizes": 1,
                "known_bytes_lower_bound": size,
                "privacy_marker": MARKER,
                "coverage": "declarations only; no file observations",
            },
            sort_keys=True,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def digest(path: Path) -> str:
    """Return a streaming SHA-256 digest for a generated stream."""
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def main() -> None:
    """Generate a workload directory from explicit dimensions."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--objects", type=int, default=100)
    parser.add_argument("--events", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--size", type=int, default=4096)
    parser.add_argument("--layout", choices=("large", "many"), default="large")
    parser.add_argument("--lines", type=int, default=0)
    args = parser.parse_args()
    generate(
        args.destination,
        objects=args.objects,
        events=args.events,
        seed=args.seed,
        shape=Shape(size=args.size, layout=args.layout, lines=args.lines),
    )


if __name__ == "__main__":
    main()

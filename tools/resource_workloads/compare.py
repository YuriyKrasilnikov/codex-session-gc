# Copyright (c) 2026

"""Compare observed synthetic records with independent expected declarations."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from tools.resource_workloads.__main__ import MARKER

if TYPE_CHECKING:
    from pathlib import Path


def compare(oracle: Path, observed: Path) -> list[str]:
    """Return discrepancies, including duplicates and leaked excluded text."""

    def read(path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
        rows: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        with path.open(encoding="utf-8") as source:
            for line in source:
                record: dict[str, Any] = json.loads(line)
                if MARKER in json.dumps(record):
                    errors.append("privacy marker present")
                identity = str(record["id"])
                if identity in rows:
                    errors.append(f"duplicate identity: {identity}")
                rows[identity] = record
        return rows, errors

    expected, errors = read(oracle)
    actual, actual_errors = read(observed)
    errors.extend(actual_errors)
    for identity in sorted(expected.keys() | actual.keys()):
        if identity not in expected or identity not in actual:
            errors.append(f"membership differs: {identity}")
        elif expected[identity] != actual[identity]:
            errors.append(f"record differs: {identity}")
    return errors


def totals(path: Path, groups: frozenset[str]) -> dict[str, int]:
    """Sum each identity once over the selected union, including exact replays."""
    seen: dict[str, dict[str, Any]] = {}
    counts = {
        "known_bytes": 0,
        "objects": 0,
        "keep": 0,
        "review": 0,
        "unknown": 0,
        "unknown_sizes": 0,
    }
    with path.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            identity = row["id"]
            if identity in seen:
                if seen[identity] != row:
                    msg = f"conflicting declarations for {identity}"
                    raise ValueError(msg)
                continue
            seen[identity] = row
            if groups.isdisjoint(row["groups"]):
                continue
            counts["objects"] += 1
            counts[row["decision"]] += 1
            if row["size"] is None:
                counts["unknown_sizes"] += 1
            else:
                counts["known_bytes"] += row["size"]
    return counts

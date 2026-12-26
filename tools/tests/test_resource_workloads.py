# Copyright (c) 2026

"""Tests for independent synthetic workloads."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from tools.resource_workloads.__main__ import MARKER, Shape, digest, generate
from tools.resource_workloads.compare import compare, totals
from tools.resource_workloads.storage import storage_probe
from tools.resource_workloads.trial import run


def check(*, condition: bool) -> None:
    """Raise on a failed expectation."""
    if not condition:
        msg = "workload expectation failed"
        raise AssertionError(msg)


class TestResourceWorkloads:
    """Verify deterministic declarations and expected results."""

    def test_reproducible_and_independent_expectations(self) -> None:
        """The generated declarations and expected membership are reproducible."""
        with tempfile.TemporaryDirectory() as temporary:
            first, second = Path(temporary) / "first", Path(temporary) / "second"
            count, size = 30, 4096
            for root in (first, second):
                generate(root, objects=count, events=100, seed=7, shape=Shape(size=size))
            for name in ("manifest.jsonl", "events.jsonl", "oracle.jsonl", "scenario.json"):
                check(condition=digest(first / name) == digest(second / name))
            records = [
                json.loads(line)
                for line in (first / "oracle.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            check(condition=len({row["id"] for row in records}) == count)
            check(condition=sum(row["size"] or 0 for row in records) == size)
            check(condition=sum(row["size"] is None for row in records) == 1)
            check(condition=records[0]["groups"] == ["long-run", "week", "active-project"])
            manifest = [
                json.loads(line)
                for line in (first / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            for row in manifest:
                del row["path"]
                row["coverage"] = "declared"
            check(condition=manifest == records)
            check(condition=MARKER in (first / "events.jsonl").read_text(encoding="utf-8"))

    def test_equal_volume_comparison(self) -> None:
        """Catch missing, duplicate, unknown-size and private-content errors."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            large, many = root / "large", root / "many"
            size = 901
            lines = 427
            for target, layout in ((large, "large"), (many, "many")):
                generate(
                    target,
                    objects=10,
                    events=14,
                    seed=4,
                    shape=Shape(size=size, layout=layout, lines=lines),
                )
            for target, expected in ((large, 1), (many, 9)):
                payloads = list((target / "files").iterdir())
                check(condition=len(payloads) == expected)
                check(condition=sum(p.read_bytes().count(b"\n") for p in payloads) == lines)
                check(condition=sum(p.stat().st_size for p in (target / "files").iterdir()) == size)
            oracle = large / "oracle.jsonl"
            rows = oracle.read_text(encoding="utf-8").splitlines()
            observed = root / "observed.jsonl"
            observed.write_text("\n".join(rows) + "\n", encoding="utf-8")
            check(condition=not compare(oracle, observed))
            observed.write_text("\n".join(rows[1:]) + "\n", encoding="utf-8")
            check(condition=bool(compare(oracle, observed)))
            observed.write_text("\n".join([*rows, rows[0]]) + "\n", encoding="utf-8")
            check(condition=bool(compare(oracle, observed)))
            changed_group = json.loads(rows[0])
            changed_group["groups"].remove("week")
            observed.write_text(
                "\n".join([json.dumps(changed_group), *rows[1:]]) + "\n", encoding="utf-8"
            )
            check(condition=bool(compare(oracle, observed)))
            changed = json.loads(rows[2])
            changed["size"] = 0
            observed.write_text(
                "\n".join([*rows[:2], json.dumps(changed), *rows[3:]]) + "\n", encoding="utf-8"
            )
            check(condition=bool(compare(oracle, observed)))
            changed["privacy"] = MARKER
            observed.write_text(json.dumps(changed) + "\n", encoding="utf-8")
            check(condition="privacy marker present" in compare(oracle, observed))
            escaped = json.dumps(changed).replace("PRIVATE", r"\u0050RIVATE")
            observed.write_text(escaped + "\n", encoding="utf-8")
            check(condition="privacy marker present" in compare(oracle, observed))

    def test_week_append_and_interruption(self) -> None:
        """Exercise no-change replay and a small continuation of the event stream."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "case"
            event_count = 14
            generate(root, objects=10, events=event_count, seed=7)
            original = (root / "events.jsonl").read_text(encoding="utf-8")
            first = [json.loads(line) for line in original.splitlines()]
            replay = [json.loads(line) for line in original.splitlines()]
            check(condition=first == replay)
            check(condition={row["day"] for row in first} == set(range(7)))
            continuation = [
                json.loads(line)
                for line in (root / "append.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            check(
                condition=[row["sequence"] for row in continuation]
                == list(range(event_count, event_count + 3))
            )
            try:
                json.loads((root / "interrupted.jsonl").read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
            else:
                msg = "truncated record unexpectedly parsed"
                raise AssertionError(msg)

    def test_trial_preserves_existing_scratch(self) -> None:
        """An existing file is neither overwritten nor removed by the trial."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "case"
            generate(root, objects=3, events=0, seed=0)
            scratch = root / "unrelated-writer.tmp"
            scratch.write_bytes(b"existing")
            try:
                run(root, samples=1)
            except FileExistsError:
                pass
            else:
                msg = "existing scratch unexpectedly accepted"
                raise AssertionError(msg)
            check(condition=scratch.read_bytes() == b"existing")

    def test_invalid_dimensions(self, tmp_path: Path) -> None:
        """Refuse impossible newline counts before creating files."""
        for layout in ("large", "many"):
            destination = tmp_path / layout
            with pytest.raises(ValueError, match="invalid workload"):
                generate(destination, objects=4, events=0, seed=1, shape=Shape(3, layout, 4))
            check(condition=not destination.exists())

    def test_group_union(self, tmp_path: Path) -> None:
        """Include the shared object once, an empty object and one unknown."""
        root = tmp_path / "case"
        generate(root, objects=3, events=0, seed=1)
        manifest = root / "manifest.jsonl"
        replay = root / "replay.jsonl"
        replay.write_bytes(manifest.read_bytes() * 2)
        shared = {
            "known_bytes": 4096,
            "objects": 1,
            "keep": 1,
            "review": 0,
            "unknown": 0,
            "unknown_sizes": 0,
        }
        union = {**shared, "objects": 3, "review": 1, "unknown": 1, "unknown_sizes": 1}
        for path in (root / "oracle.jsonl", manifest, replay):
            for group in ("active-project", "week"):
                check(condition=totals(path, frozenset({group})) == shared)
            check(
                condition=totals(path, frozenset({"long-run", "active-project", "week"})) == union
            )

        conflict = json.loads(manifest.read_text(encoding="utf-8").splitlines()[0])
        conflict["size"] = 0
        with replay.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(conflict) + "\n")
        with pytest.raises(ValueError, match="conflicting declarations"):
            totals(replay, frozenset({"week"}))

    def test_storage_pressure(self, tmp_path: Path) -> None:
        """An exhausted write rolls back and resumes once the ceiling is lifted."""
        result = storage_probe(tmp_path)
        check(condition=result["rows_after_full"] == 0)
        check(condition=result["rows_after_resume"] == 1)
        check(condition=result["database_growth_bytes"] > 0)
        check(condition=result["wal_bytes_before_checkpoint"] > 0)
        check(condition=result["wal_bytes_after_checkpoint"] == 0)
        check(condition=not any(tmp_path.iterdir()))

    def test_measurements(self, tmp_path: Path) -> None:
        """Account for paired passes, concurrent progress and cleanup separately."""
        root = tmp_path / "case"
        size = 1024 * 1024
        generate(root, objects=101, events=0, seed=1, shape=Shape(size, "many"))
        disk = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
        trial = run(root, samples=2)
        check(condition=trial["bytes_read"] == size * 4)
        ack = trial["cancel_ack_seconds"]
        check(condition=ack is not None and trial["stop_seconds"] >= ack >= 0)
        scans = [scan for pair in trial["pairs"] for scan in pair]
        check(condition=trial["unrelated_writes"] == sum(scan["writes"] for scan in scans))
        check(condition=trial["unrelated_writes"] > 0 and trial["writer_only_writes"] > 0)
        check(
            condition=trial["warm_p95_seconds"]
            == max(pair[1]["seconds"] for pair in trial["pairs"])
        )
        check(condition=trial["sampled_descriptor_peak"] is not None)
        check(condition=trial["disk_peak_bytes"] == disk + trial["scratch_peak_bytes"] > disk)
        check(condition=trial["disk_bytes"] == disk)
        check(condition=not (root / "unrelated-writer.tmp").exists())

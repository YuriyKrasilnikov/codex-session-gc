# Copyright (c) 2026
"""Check application observations against independently generated declarations."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from tools.resource_workloads.__main__ import Shape, generate
from tools.resource_workloads.application import declarations, run, verify_completion, verify_page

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

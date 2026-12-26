# Copyright (c) 2026
"""End-to-end review, explicit approval and receipt recovery on isolated outputs."""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING, cast

import pytest
from textual.widgets import Input

from codex_session_gc.cli.resource_commands import ResourceClient
from codex_session_gc.cli.resource_ui import Resources
from codex_session_gc.cli.resource_ui_dialogs import Prompt
from codex_session_gc.cli.resource_ui_plan import Review
from codex_session_gc.resources.access import Grant, Right
from codex_session_gc.resources.registry import Registry, version_id
from tests.test_clients_resources import Clients

if TYPE_CHECKING:
    from pathlib import Path

type Record = dict[str, object]


def _equal(actual: object, expected: object) -> None:
    if actual != expected:
        pytest.fail(f"Expected {expected!r}, got {actual!r}")


def _register(client: ResourceClient, paths: list[Path]) -> None:
    group: Record = {}
    for start in range(0, len(paths), 250):
        result = client.request(
            "register",
            {
                **group,
                "request_key": str(start),
                "group": "compile",
                "task": "job",
                "producer": "builder",
                "purpose": "scratch",
                "items": [{"path": str(path)} for path in paths[start : start + 250]],
                "chunked": True,
            },
        )
        _equal(result["rejected"], [])
        group = {"group_id": result["group_id"]}
    client.request("complete", {**group, "request_key": "finish"})


def _hold(client: ResourceClient, version: str, decision: str) -> None:
    data: Record = {"request_key": version, "version_id": version, "decision": decision}
    if decision == "use":
        data["task"] = "consumer"
    client.request("decide", data)


def _fixture(tmp_path: Path) -> tuple[ResourceClient, list[Path], list[str]]:
    root = tmp_path / "job"
    root.mkdir(mode=0o700)
    service = tmp_path / "service"
    service.mkdir()
    registry = Registry.create(service / "registry", ())
    context = registry.provision(Grant("owner", "build", "", frozenset(Right), (root,)))
    client = ResourceClient(registry, context)
    paths = [root / f"{i:04d}.out" for i in range(1000)]
    for path in paths:
        path.write_text(path.name)
    versions = [version_id(path.stat()) for path in paths]
    _register(client, paths)
    for version in versions[:18]:
        _hold(client, version, "keep")
    for version in versions[18:25]:
        _hold(client, version, "use")
    for path in paths[25:30]:
        path.write_text("replacement")
    for path in paths[30:40]:
        path.unlink()
    return client, paths, versions


def _receipt(client: ResourceClient, operation: str) -> list[tuple[object, object]]:
    reader = Clients(client.registry.path, client.registry.path.parent.parent / "job")
    rows: list[tuple[object, object]] = []
    offset: object = 0
    while offset is not None:
        result = reader.cli(
            "status", actor="owner", data={"operation_id": operation, "offset": offset}
        )
        _equal(result["operation_id"], operation)
        _equal(result["result"], "partial")
        rows.extend(
            (row["version_id"], row["state"]) for row in cast("list[Record]", result["items"])
        )
        offset = result["next_offset"]
    return rows


@pytest.mark.skipif(sys.platform != "linux", reason="Closed outputs require Linux")
def test_terminal_lifecycle(tmp_path: Path) -> None:
    """Confirm all 960 candidates and retain a newly used version across clients."""
    client, paths, versions = _fixture(tmp_path)
    app = Resources(client)

    async def trial() -> str:
        async with app.run_test(size=(64, 16)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("space")
            await app.workers.wait_for_complete()
            await pilot.press("m")
            await app.workers.wait_for_complete()
            review = app.screen
            if not isinstance(review, Review):
                pytest.fail("Missing live plan")
            _equal(review.plan["total"], 1000)
            _equal(review.plan["eligible"], 960)
            await pilot.press("n")
            await app.workers.wait_for_complete()
            _equal(review.start_at, 25)
            await pilot.press("f1", "c", "escape", "c", "escape")
            _equal(review.operation, "")
            _equal(paths[40].exists(), expected=True)
            await pilot.press("c")
            if not isinstance(app.screen, Prompt):
                pytest.fail("Missing confirmation")
            draft = app.screen.query_one(Input)
            draft.value = "REMOVE 960"
            await pilot.press("f1", "enter", "escape")
            _equal(review.operation, "")
            _hold(client, versions[41], "use")
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            await app.workers.wait_for_complete()
            _equal(review.ready, expected=True)
            _equal(review.start_at, 0)
            operation = review.operation
            await pilot.press("escape")
            await app.workers.wait_for_complete()
            _equal(app.browser.operation, operation)
            await pilot.press("y", "enter")
            await app.workers.wait_for_complete()
            _equal(cast("Review", app.screen).operation, operation)
            return operation

    operation = asyncio.run(trial())
    expected = [
        (version, "refused" if version == versions[41] else "confirmed")
        for version in versions[40:]
    ]
    _equal(_receipt(client, operation), expected)
    _equal(sorted(paths[0].parent.iterdir()), [*paths[:30], paths[41]])
    for path in paths[25:30]:
        _equal(path.read_text(), "replacement")
    for index in [*range(25), 41]:
        _equal(version_id(paths[index].stat()), versions[index])

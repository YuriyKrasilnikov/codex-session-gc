# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import asyncio
import copy
import json
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from tests.test_compatibility_catalog import _fixture
from tools.compatibility.publication_history import (
    PublisherHistoryError,
    SuccessfulPublication,
    latest_success,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class _Transport:
    def __init__(self, *, invalid_job: bool = False, empty: bool = False) -> None:
        self.invalid_job = invalid_job
        self.empty = empty
        self.catalog = _fixture()[0]

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        assert deadline > 0
        value: dict[str, object]
        if "/actions/workflows/" in url:
            event = "workflow_dispatch" if "event=workflow_dispatch" in url else "push"
            number = 2 if event == "workflow_dispatch" else 1
            entry = {
                "id": number,
                "run_attempt": 1,
                "head_sha": str(number) * 40,
                "repository": {"id": 1432041493, "owner": {"id": 30294585}},
                "path": ".github/workflows/compatibility.yml@main",
                "head_branch": "main",
                "event": event,
                "status": "completed",
                "conclusion": "success",
            }
            value = {"workflow_runs": [] if self.empty else [entry]}
        elif "/jobs?" in url:
            number = int(url.split("/actions/runs/")[1].split("/", maxsplit=1)[0])
            job = {
                "id": number + 10,
                "run_id": number,
                "head_sha": str(number) * 40,
                "name": "Publish compatibility",
                "completed_at": "2026-12-10T01:00:00Z",
                "status": "completed",
                "conclusion": "skipped" if self.invalid_job else "success",
            }
            value = {"jobs": [job], "total_count": 1}
        else:
            value = copy.deepcopy(self.catalog)
            value["revision"] = 2 if "/" + "2" * 40 + "/" in url else 1
        raw = json.dumps(value).encode()
        assert len(raw) <= limit
        sink(raw)


async def _observe(transport: _Transport) -> SuccessfulPublication | None:
    return await latest_success(transport, CatalogLimits(asyncio.get_running_loop().time() + 10))


def test_latest_success_compares_both_event_sources() -> None:
    result = asyncio.run(_observe(_Transport()))
    assert result is not None
    expected = 2
    assert result.run_id == expected
    assert result.catalog.revision == expected


def test_empty_history_is_not_a_genesis_claim() -> None:
    assert asyncio.run(_observe(_Transport(empty=True))) is None


def test_skipped_job_is_not_a_successful_publication() -> None:
    with pytest.raises(PublisherHistoryError):
        asyncio.run(_observe(_Transport(invalid_job=True)))

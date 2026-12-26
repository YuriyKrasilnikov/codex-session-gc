# Copyright (c) 2026

"""Control the delay and identity of artifacts returned by Actions."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from tools.compatibility import publication, publication_visibility
from tools.compatibility.publication_visibility import (
    ArtifactEvidenceError,
    ArtifactPendingError,
    ArtifactRequest,
    await_artifact,
)

if TYPE_CHECKING:
    from pathlib import Path


def listing(name: str, *, age: int = 0, identifier: int = 14) -> bytes:
    """Supply a bounded artifact with separate expiration and creation fields."""
    now = datetime.now(UTC)
    data = {
        "id": identifier,
        "name": name,
        "expired": False,
        "created_at": (now - timedelta(days=age)).isoformat(),
        "expires_at": (now + timedelta(hours=2)).isoformat(),
        "workflow_run": {"id": 123, "head_sha": "a" * 40, "head_branch": "main"},
    }
    return json.dumps({"artifacts": [data], "total_count": 1}).encode()


@pytest.mark.parametrize("scenario", ["visible", "expired", "mismatch", "absent"])
def test_pages_visibility(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    """The real command waits for a unique matching upload or refuses deployment."""
    name = "github-pages-123-1"
    calls = []

    async def fake(command: list[str], **_kwargs: object) -> bytes:
        calls.append(command)
        if command[-1].split("?name=")[-1] != name:
            pytest.fail("Unexpected Pages artifact name")
        if scenario == "absent" or (scenario == "visible" and len(calls) == 1):
            return b'{"total_count":0,"artifacts":[]}'
        return listing(
            name,
            age=3 if scenario == "expired" else 0,
            identifier=15 if scenario == "mismatch" else 14,
        )

    async def immediate(_delay: float) -> None:
        return None

    monkeypatch.setattr(publication_visibility, "run_owned", fake)
    monkeypatch.setattr(asyncio, "sleep", immediate)
    monkeypatch.setattr(
        publication,
        "_environment",
        lambda: (tmp_path, "a" * 40, 123, 1, "push", tmp_path / "gh", "fixture"),
    )
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["publication", "await-pages", "--pages-artifact-id", "14"])
    if scenario == "absent":

        async def missing() -> None:
            await await_artifact(
                ArtifactRequest(123, name, "a" * 40, 14),
                tmp_path / "gh",
                tmp_path,
                {},
                CatalogLimits(asyncio.get_running_loop().time() - 1),
            )

        with pytest.raises(ArtifactPendingError, match=name):
            asyncio.run(missing())
    elif scenario == "visible":
        publication.main()
        if len(calls) != len(("absent", "visible")):
            pytest.fail("The delayed lookup was not retried")
    else:
        with pytest.raises(ArtifactEvidenceError):
            publication.main()
        if len(calls) != 1:
            pytest.fail("Contradictory evidence was retried")

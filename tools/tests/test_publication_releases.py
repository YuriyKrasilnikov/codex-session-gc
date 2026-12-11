# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation.download import DownloadError, HttpNotFoundError
from tools.compatibility import publication_releases

if TYPE_CHECKING:
    from collections.abc import Callable

    from codex_session_gc.installation.discovery import Release


class _Transport:
    def __init__(self, status: str) -> None:
        self.status = status

    async def get(
        self, url: str, *, limit: int, deadline: float, sink: Callable[[bytes], None]
    ) -> None:
        assert "/releases/tags/v0.9.0" in url
        assert deadline > 0
        assert limit > 0
        if self.status == "not_found":
            raise HttpNotFoundError
        if self.status == "failure":
            raise DownloadError
        sink(b"{}")


async def _resolve(status: str) -> Release | None:
    return await publication_releases.resolve_released_version(
        _Transport(status), "0.9.0", CatalogLimits(asyncio.get_running_loop().time() + 10)
    )


def test_only_fixed_release_404_means_unreleased() -> None:
    assert asyncio.run(_resolve("not_found")) is None
    with pytest.raises(DownloadError):
        asyncio.run(_resolve("failure"))


def test_later_metadata_failure_is_not_an_unreleased_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failed_discovery(*_args: object, **_kwargs: object) -> None:
        raise HttpNotFoundError

    monkeypatch.setattr(publication_releases, "discover_release", failed_discovery)
    with pytest.raises(HttpNotFoundError):
        asyncio.run(_resolve("present"))

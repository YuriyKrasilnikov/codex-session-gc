# Copyright (c) 2026
"""Cancellation joins the descriptor-consuming worker."""

from __future__ import annotations

import asyncio
import threading

from codex_session_gc.compatibility.intake import _joined_worker


def test_cancel_joins_worker() -> None:
    """Cancellation cannot return while a worker still owns its input."""
    started = threading.Event()
    finish = threading.Event()

    def work() -> None:
        started.set()
        if not finish.wait(5):
            raise TimeoutError

    async def run() -> None:
        task = asyncio.create_task(_joined_worker(work))
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        await asyncio.sleep(0.01)
        if task.done():
            msg = "Cancellation abandoned the worker"
            raise AssertionError(msg)
        finish.set()
        try:
            await task
        except asyncio.CancelledError:
            return
        msg = "Cancellation was lost"
        raise AssertionError(msg)

    asyncio.run(run())

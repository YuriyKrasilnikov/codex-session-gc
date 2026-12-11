# Copyright (c) 2026
# ruff: noqa: D100, D103, S101

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING
from uuid import uuid4

from codex_session_gc import diagnostics
from codex_session_gc.compatibility.observation import BundledSupport
from codex_session_gc.installation.activation import SupportContext
from codex_session_gc.installation.model import InstallBinding, InstallLayout

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _context(tmp_path: Path) -> SupportContext:
    layout = InstallLayout(tmp_path / "managed release")
    return SupportContext(
        layout, uuid4(), InstallBinding("a" * 64, "b" * 64, 1), layout.releases / "0.9.0", "0.9.0"
    )


def _actions(**kwargs: object) -> dict[str, diagnostics.StatusAction]:
    return {item.kind: item for item in diagnostics.status_actions(None, **kwargs)}


def test_actions_require_selected_context_and_exact_release(tmp_path: Path) -> None:
    missing = _actions()
    assert not missing["reset_support"].enabled
    assert missing["reset_support"].required_inputs == ("installation_context",)
    assert not missing["install_release"].enabled
    assert missing["install_release"].required_inputs == ("release",)
    assert not missing["reconnect_mcp"].enabled
    assert "comparison is unavailable" in missing["reconnect_mcp"].reason
    context = _context(tmp_path)
    actions = _actions(support_context=context, selected_release="v0.9.0")
    assert actions["reset_support"].enabled
    assert actions["reset_support"].argv == (
        "codex-session-gc",
        "support",
        "reset",
        "--install-dir",
        str(context.layout.base),
        "--installation-id",
        str(context.installation_id),
    )
    assert actions["install_release"].argv == (
        "codex-session-gc",
        "update",
        "--release",
        "v0.9.0",
        "--action",
        "stage",
        "--install-dir",
        str(context.layout.base),
    )
    assert not _actions(selected_release="v0.9.0;echo")["install_release"].enabled


def test_reconnect_uses_only_actual_response_and_selected_version(tmp_path: Path) -> None:
    context = _context(tmp_path)
    assert not _actions(support_context=context)["reconnect_mcp"].enabled
    assert not _actions(support_context=context, mcp_response={"gc_version": "0.9.0"})[
        "reconnect_mcp"
    ].enabled
    assert _actions(support_context=context, mcp_response={"gc_version": "0.8.0"})[
        "reconnect_mcp"
    ].enabled
    assert "matches" not in _actions(support_context=context)["reconnect_mcp"].reason
    assert (
        "reports the selected"
        in _actions(support_context=context, mcp_response={"gc_version": "0.9.0"})[
            "reconnect_mcp"
        ].reason
    )
    assert (
        "different version"
        in _actions(support_context=context, mcp_response={"gc_version": "0.8.0"})[
            "reconnect_mcp"
        ].reason
    )
    assert (
        "comparison is unavailable"
        in _actions(mcp_response={"gc_version": "0.8.0"})["reconnect_mcp"].reason
    )


def test_unknown_native_version_retains_safely_rendered_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run_owned(*_args: object, **_kwargs: object) -> bytes:
        return b"future-build\x1b[31m\nignored\n"

    codex = tmp_path / "codex"
    codex.write_text("#!/bin/sh\n")
    codex.chmod(0o755)
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)
    monkeypatch.setattr(diagnostics, "run_owned", run_owned)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(tmp_path, None, None, codex=codex),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    assert result.runtime is not None
    producer = result.runtime["producer"]
    assert isinstance(producer, dict)
    version = producer["version"]
    assert version.state == "unknown"
    assert version.value == {"raw": "future-build?[31m", "parsed": None}


def test_runtime_enables_reset_only_for_resolved_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = _context(tmp_path)
    monkeypatch.setattr(
        diagnostics.support_store,
        "resolve_support_selection",
        lambda *_args: SimpleNamespace(status="bundled", selection=BundledSupport()),
    )
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    for state, expected in (("resolved", True), ("unavailable", False)):
        result = asyncio.run(
            diagnostics.observe_runtime_status(
                diagnostics.StatusRequest(
                    tmp_path,
                    None,
                    None,
                    support_context=context,
                    context_state=state,
                    resolve_codex_from_path=False,
                ),
                diagnostics.RuntimeContext("cli"),
                lambda: False,
            )
        )
        reset = next(action for action in result.actions if action.kind == "reset_support")
        assert reset.enabled is expected
        assert result.runtime is not None
        installation = result.runtime["installation"]
        assert installation.state == ("observed" if expected else "unknown")

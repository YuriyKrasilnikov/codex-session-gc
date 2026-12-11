# Copyright (c) 2026

"""Read-only channel status remains separate from selected historical claims."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from codex_session_gc import diagnostics
from codex_session_gc.compatibility import store
from codex_session_gc.compatibility.observation import (
    BundledSupport,
    ImportedSupport,
    observe_bundled_support,
)
from codex_session_gc.installation.activation import resolve_support_context
from codex_session_gc.installation.helper_observation import observe_helper
from codex_session_gc.installation.model import InstallLayout
from codex_session_gc.installation.read_budget import ReadBudget
from tests.test_support_intake import _fixture as support_fixture
from tests.test_support_saved_selection import (
    _catalog_record_fixture as catalog_record_fixture,
)
from tests.test_support_saved_selection import (
    _promote_fixture as promote_fixture,
)
from tests.test_support_saved_selection import (
    _verified_catalog as verified_catalog,
)


def _require(condition: object, detail: str) -> None:
    if not condition:
        pytest.fail(detail)


def test_bundled_view_keeps_configured_withdrawal_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A one-call bundled view cannot hide an independently observed pinned withdrawal."""
    imported = ImportedSupport(InstallLayout(tmp_path), uuid4(), "a" * 64, "b" * 64)
    context = SimpleNamespace(
        consumer_version="0.9.0", installation_id=uuid4(), binding=diagnostics.DiagnosticOptions()
    )
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    report = diagnostics.DoctorReport(observation, observation, (), None, None)

    @dataclass(frozen=True)
    class Disposition:
        status: str
        detail: str

    def resolve(_context: object, override: object, _budget: object) -> object:
        return SimpleNamespace(
            status="configured" if override is None else "override",
            selection=imported if override is None else override,
        )

    def disposition(_context: object, selection: object, _budget: object) -> Disposition:
        return Disposition(
            "withdrawn" if selection == imported else "supported_as_observed", "cached catalog"
        )

    monkeypatch.setattr(store, "resolve_support_selection", resolve)
    monkeypatch.setattr(store, "resolve_channel_disposition", disposition, raising=False)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(
                tmp_path,
                None,
                BundledSupport(),
                codex=Path("/no/such/codex"),
                support_context=context,
            ),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    _require(result.channel is not None, "Effective channel was not reported.")
    _require(result.configured_channel is not None, "Configured channel was not reported.")
    _require(result.channel["status"] == "supported_as_observed", "Bundled view changed.")
    _require(result.configured_channel["status"] == "withdrawn", "Withdrawal was hidden.")


def test_unresolved_managed_context_does_not_fall_back_to_bundled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bundled view cannot invent selected-installation bytes when its context is unknown."""
    observation = diagnostics.Observation("profile", None, diagnostics.Status.LOADED, "loaded")
    source = observe_bundled_support(profile_raw=None, helper_sha256=None, producer=None)
    report = diagnostics.DoctorReport(observation, observation, (), source, None)
    monkeypatch.setattr(diagnostics, "inspect_selected_compatibility", lambda *_a, **_kw: report)
    result = asyncio.run(
        diagnostics.observe_runtime_status(
            diagnostics.StatusRequest(
                tmp_path,
                None,
                BundledSupport(),
                codex=Path("/no/such/codex"),
                context_state="unavailable",
            ),
            diagnostics.RuntimeContext("cli"),
            lambda: False,
        )
    )
    _require(result.source_support.availability == "unknown", "Bundled fallback was reported.")
    _require(result.source_support.record is None, "A selected record was fabricated.")
    _require(
        result.channel is not None and result.channel["status"] == "unavailable",
        "Channel uncertainty was lost.",
    )


def test_real_mcp_bundled_override_keeps_cached_pin_withdrawal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live read-only MCP response retains a configured pin's offline withdrawal."""
    layout, identifier, *_ = support_fixture(tmp_path)
    budget = ReadBudget(512 * 1024 * 1024, time.monotonic() + 120)
    context = resolve_support_context((layout, identifier), budget).context
    _require(context is not None, "Fixture installation was unavailable.")
    if context is None:
        return
    document, raw = catalog_record_fixture(context)
    _first, admitted, choice = promote_fixture(context, budget, document, raw)
    before = store.read_selection(context, budget)
    _require(before.token is not None, "Initial pin was unavailable.")
    if before.token is None:
        return
    monkeypatch.setattr(store, "_check_execution_agreement", lambda *_args: None)
    with observe_helper(context.release / "codex-session-gc-native", budget) as helper:
        guard = store.CatalogSelectionGuard(admitted.observation.token, helper, budget)
        _require(
            store.save_selection(context, choice, before.token, catalog_guard=guard) == "selected",
            "Fixture pin could not be saved.",
        )
    document["revision"] = 3
    document["consumers"][0]["decisions"][0].update(
        state="withdrawn", reason="Qualification withdrawn."
    )
    advanced = store.observe_catalog(
        context, verified_catalog(document), admitted.observation.token
    )
    _require(advanced.outcome == "observed", "Fixture withdrawal was not cached.")
    home = tmp_path / "home"
    home.mkdir()

    async def observe() -> None:
        environment = dict(os.environ)
        environment.update(
            HOME=str(tmp_path), XDG_STATE_HOME=str(tmp_path / "state"), PATH="/nonexistent"
        )
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "codex_session_gc",
                "mcp",
                "--home",
                str(home),
                "--read-only",
                "--support-install-dir",
                str(layout.base),
                "--support-installation-id",
                str(identifier),
            ],
            env=environment,
        )
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            response = await session.call_tool("compatibility_status", {"source": "bundled"})
            _require(not response.is_error, "MCP status failed.")
            item = response.content[0]
            _require(isinstance(item, TextContent), "MCP status was not JSON text.")
            if not isinstance(item, TextContent):
                return
            result = json.loads(item.text)
            _require(
                result["configured_channel"]["status"] == "withdrawn", "Withdrawal was hidden."
            )
            _require(
                result["source_support"]["authorizes_operation"] is False, "Authority was invented."
            )
            document["revision"] = 4
            document["consumers"][0]["decisions"][0].update(state="supported", reason=None)
            later = await asyncio.to_thread(
                store.observe_catalog,
                context,
                verified_catalog(document),
                advanced.observation.token,
            )
            _require(later.outcome == "observed", "Fixture catalog did not advance.")
            later_response = await session.call_tool("compatibility_status", {"source": "bundled"})
            _require(not later_response.is_error, "MCP reread failed.")
            later_item = later_response.content[0]
            _require(isinstance(later_item, TextContent), "MCP reread was not JSON text.")
            if not isinstance(later_item, TextContent):
                return
            later_result = json.loads(later_item.text)
            _require(
                later_result["configured_channel"]["status"] == "supported_as_observed",
                "The running server did not reread the configured catalog head.",
            )
            names = {item.name for item in (await session.list_tools()).tools}
            _require("apply_cleanup" not in names, "Read-only MCP gained a mutation tool.")
        _require(not (tmp_path / "state").exists(), "Read-only status created state.")

    asyncio.run(asyncio.wait_for(observe(), timeout=120))

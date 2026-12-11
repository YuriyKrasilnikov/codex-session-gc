# Copyright (c) 2026
"""The explicit support commands accept only bounded exact selectors."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from codex_session_gc.cli import support
from codex_session_gc.cli.support import add_support_commands, run_support
from codex_session_gc.compatibility.catalog import LookupState
from codex_session_gc.compatibility.observation import BundledSupport
from codex_session_gc.compatibility.store import (
    SupportConflictError,
    read_selection,
    reset_selection,
    save_selection,
)
from codex_session_gc.installation.activation import resolve_support_context
from tests.test_support_intake import _fixture


def test_support_command_parsing() -> None:
    """Selectors cannot silently resolve moving or invalid versions."""
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="support_action", required=True)
    add_support_commands(commands)
    args = parser.parse_args(["check", "--codex-version", "0.173.0", "--gh", "/usr/bin/gh"])
    default_timeout = 120
    if args.network_seconds != default_timeout or args.gh != Path("/usr/bin/gh"):
        pytest.fail("Catalog check bounds or verifier selection changed")
    for argv in (
        ["check", "--codex-version", "0.173.0", "--release", "v0.8.0"],
        ["check", "--codex-version", "0.173.0", "--max-releases", "1"],
        ["check", "--codex-version", "0.173.0", "--network-seconds", "nan"],
        ["update", "--codex-version", "0.173.x"],
    ):
        with pytest.raises(SystemExit) as error:
            parser.parse_args(argv)
        argument_error = 2
        if error.value.code != argument_error:
            pytest.fail("Invalid selector did not produce an argument error")


def test_reset_command_emits_one_json_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reset produces an explicit bundled pin with one machine-readable result."""
    layout, identifier, *_ = _fixture(tmp_path)
    parser = argparse.ArgumentParser()
    add_support_commands(parser.add_subparsers(dest="support_action", required=True))
    arguments = parser.parse_args(
        ["reset", "--install-dir", str(layout.base), "--installation-id", str(identifier), "--json"]
    )
    if run_support(arguments) != 0:
        pytest.fail("Reset command failed")
    result = json.loads(capsys.readouterr().out)
    if result["outcome"] != "bundled" or result["selection"] != {"kind": "bundled"}:
        pytest.fail("Reset command output did not report its saved selection")


def test_status_shows_current_helper_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A different current helper remains visible when the selection is bundled."""
    layout, identifier, *_ = _fixture(tmp_path)
    _add_bundled_record(layout, identifier)
    receipt = json.loads((layout.receipts / f"{identifier}.json").read_bytes())
    helper = Path(receipt["release"]) / "codex-session-gc-native"
    parser = argparse.ArgumentParser()
    add_support_commands(parser.add_subparsers(dest="support_action", required=True))
    arguments = parser.parse_args(
        [
            "status",
            "--install-dir",
            str(layout.base),
            "--installation-id",
            str(identifier),
            "--helper",
            str(helper),
            "--json",
        ]
    )
    if run_support(arguments) != 0:
        pytest.fail("Status command failed")
    result = json.loads(capsys.readouterr().out)
    if {"helper_agreement": "mismatch"} not in result["details"]:
        pytest.fail("Current helper mismatch was hidden")


def _add_bundled_record(layout: object, identifier: object) -> bytes:
    receipt_path = layout.receipts / f"{identifier}.json"
    receipt = json.loads(receipt_path.read_bytes())
    release = Path(receipt["release"])
    wheel = next(release.glob("*.whl"))
    record = json.loads(Path("src/codex_session_gc/compatibility/support.json").read_bytes())
    record["conditions"][0]["description"] = "Selected installation condition"
    raw = json.dumps(record).encode()
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("codex_session_gc/compatibility/support.json", raw)
    manifest_path = release / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["payload"][wheel.name] = {
        "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "bytes": wheel.stat().st_size,
    }
    manifest_raw = json.dumps(manifest).encode()
    manifest_path.write_bytes(manifest_raw)
    receipt["binding"]["manifest_sha256"] = hashlib.sha256(manifest_raw).hexdigest()
    receipt_path.write_text(json.dumps(receipt))
    return raw


def test_status_uses_selected_wheel_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An explicit installation reports its own wheel claim, not the running package's."""
    layout, identifier, *_ = _fixture(tmp_path)
    raw = _add_bundled_record(layout, identifier)
    parser = argparse.ArgumentParser()
    add_support_commands(parser.add_subparsers(dest="support_action", required=True))
    args = parser.parse_args(
        [
            "status",
            "--install-dir",
            str(layout.base),
            "--installation-id",
            str(identifier),
            "--json",
        ]
    )
    if run_support(args) != 0:
        pytest.fail("Status failed")
    record = json.loads(capsys.readouterr().out)["record"]
    if record["sha256"] != hashlib.sha256(raw).hexdigest():
        pytest.fail("Wrong record digest")
    if "Selected installation condition" not in record["conditions"]:
        pytest.fail("Wrong installed conditions")


def test_saved_selection_rejects_stale_token(tmp_path: Path) -> None:
    """A pin changed after observation cannot produce a false unchanged result."""
    layout, identifier, *_ = _fixture(tmp_path)
    context = resolve_support_context((layout, identifier), vars(support)["_budget"]()).context
    if context is None:
        pytest.fail("Fixture context unavailable")
    observed = read_selection(context, vars(support)["_budget"]())
    if observed.token is None:
        pytest.fail("Fixture selection unavailable")
    reset_selection(context, observed.token)
    with pytest.raises(SupportConflictError):
        save_selection(context, BundledSupport(), observed.token)


@dataclass(frozen=True)
class _TestPublication:
    run_id: int = 1
    run_attempt: int = 1
    job_id: int = 1


def _catalog_check(token: object) -> object:
    record = SimpleNamespace(
        status=SimpleNamespace(value="supported"),
        conditions=(),
        execution=SimpleNamespace(helper_sha256="a" * 64),
    )
    decision = SimpleNamespace(record_sha256="b" * 64)
    return SimpleNamespace(
        verified=SimpleNamespace(
            catalog=SimpleNamespace(sha256="c" * 64, revision=1), publication=_TestPublication()
        ),
        lookup=SimpleNamespace(state=LookupState.SUPPORTED, decision=None),
        channel=SimpleNamespace(
            status="observed",
            last_checked_at="now",
            detail="cached",
            catalog=SimpleNamespace(sha256="c" * 64, revision=1),
        ),
        selection=SimpleNamespace(status="configured", selection=BundledSupport(), token=token),
        assessment=SimpleNamespace(decision=decision, record=record),
        outcome="supported",
    )


@pytest.mark.parametrize(
    ("agreement", "helper", "expected"),
    [
        ("match", "a" * 64, "selected"),
        ("match", "d" * 64, "refused"),
        ("mismatch", None, "refused"),
    ],
)
def test_catalog_update_keeps_exact_check_and_gates_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    agreement: str,
    helper: str | None,
    expected: str,
) -> None:
    """A frozen catalog result is saved only with matched execution and current helper."""
    token = object()
    check = _catalog_check(token)
    calls: list[object] = []

    async def check_catalog(*_args: object) -> object:
        return check

    async def update_catalog(
        _context: object, frozen: object, *_args: object, **_kwargs: object
    ) -> str:
        calls.append(frozen)
        return "selected"

    monkeypatch.setattr(support.catalog_intake, "check_catalog", check_catalog, raising=False)
    monkeypatch.setattr(support.catalog_intake, "update_catalog", update_catalog, raising=False)
    monkeypatch.setattr(support, "_tool", lambda *_args: tmp_path / "gh")
    monkeypatch.setattr(
        support, "_current_helper", lambda _args: (tmp_path / "helper", helper, "observed")
    )
    monkeypatch.setattr(support, "read_installed_support_resources", lambda *_args: object())
    monkeypatch.setattr(
        support, "compare_installed_execution", lambda *_args: SimpleNamespace(value=agreement)
    )
    monkeypatch.setattr(
        support, "read_selection", lambda *_args: SimpleNamespace(selection=BundledSupport())
    )
    arguments = argparse.Namespace(
        gh=None, codex_version="0.177.1", network_seconds=10, support_action="update"
    )
    result: dict[str, object] = {}
    asyncio.run(vars(support)["_catalog_operation"](arguments, object(), result))
    if result["outcome"] != expected:
        pytest.fail("Catalog update outcome did not reflect observed execution")
    if calls != ([check] if expected == "selected" else []):
        pytest.fail("Catalog update did not preserve the exact checked result")


def test_catalog_check_never_selects_a_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit check can cache catalog metadata without changing the pin."""
    check = _catalog_check(object())

    async def check_catalog(*_args: object) -> object:
        return check

    async def forbidden(*_args: object, **_kwargs: object) -> str:
        pytest.fail("A catalog check attempted to select a record")

    monkeypatch.setattr(support.catalog_intake, "check_catalog", check_catalog, raising=False)
    monkeypatch.setattr(support.catalog_intake, "update_catalog", forbidden, raising=False)
    monkeypatch.setattr(support, "_tool", lambda *_args: tmp_path / "gh")
    monkeypatch.setattr(support, "_current_helper", lambda _args: (None, None, "unavailable"))
    arguments = argparse.Namespace(
        gh=None, codex_version="0.177.1", network_seconds=10, support_action="check"
    )
    result: dict[str, object] = {}
    code = asyncio.run(vars(support)["_catalog_operation"](arguments, object(), result))
    if code != 0 or result["outcome"] != "supported":
        pytest.fail("Catalog check did not preserve its exact outcome")


def test_uncertain_channel_write_is_not_reported_as_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A verified catalog does not turn an uncertain local head write into success."""
    check = _catalog_check(object())
    check.outcome = "unknown"
    check.assessment = None
    check.channel.catalog = None

    async def check_catalog(*_args: object) -> object:
        return check

    async def forbidden(*_args: object, **_kwargs: object) -> str:
        pytest.fail("An uncertain channel head attempted to select a record")

    monkeypatch.setattr(support.catalog_intake, "check_catalog", check_catalog)
    monkeypatch.setattr(support.catalog_intake, "update_catalog", forbidden)
    monkeypatch.setattr(support, "_tool", lambda *_args: tmp_path / "gh")
    arguments = argparse.Namespace(
        gh=None, codex_version="0.177.1", network_seconds=10, support_action="update"
    )
    result: dict[str, object] = {}
    code = asyncio.run(vars(support)["_catalog_operation"](arguments, object(), result))
    unknown_exit = 3
    if code != unknown_exit or result["outcome"] != "unknown":
        pytest.fail("The uncertain channel outcome was promoted to success")
    if "unknown" not in str(result["details"]):
        pytest.fail("The uncertainty was not shown to the caller")
    channel = result["channel"]
    if not isinstance(channel, dict) or channel["catalog_sha256"] is not None:
        pytest.fail("An unconfirmed head was reported as the cached catalog")


def test_failed_check_keeps_offline_withdrawal_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed refresh reports the last local withdrawal without selecting a record."""

    @dataclass(frozen=True)
    class Binding:
        manifest_sha256: str = "a" * 64

    @dataclass(frozen=True)
    class Disposition:
        status: str = "withdrawn"
        catalog_sha256: str = "c" * 64
        revision: int = 4
        last_checked_at: str = "previous observation"

    context = SimpleNamespace(
        installation_id=uuid4(), release=tmp_path, consumer_version="0.9.0", binding=Binding()
    )
    selection = SimpleNamespace(status="bundled", selection=BundledSupport(), token=object())

    async def unavailable(*_args: object) -> object:
        reason, detail = "unavailable", "offline"
        raise support.catalog_discovery.PublicationUnavailableError(reason, detail)

    monkeypatch.setattr(
        support, "resolve_support_context", lambda *_args: SimpleNamespace(context=context)
    )
    monkeypatch.setattr(support, "read_selection", lambda *_args: selection)
    monkeypatch.setattr(support, "resolve_support_selection", lambda *_args: selection)
    monkeypatch.setattr(support, "resolve_channel_disposition", lambda *_args: Disposition())
    monkeypatch.setattr(support, "_tool", lambda *_args: tmp_path / "gh")
    monkeypatch.setattr(support.catalog_intake, "check_catalog", unavailable)
    parser = argparse.ArgumentParser()
    add_support_commands(parser.add_subparsers(dest="support_action", required=True))
    arguments = parser.parse_args(["check", "--codex-version", "0.177.1", "--json"])
    code = run_support(arguments)
    result = json.loads(capsys.readouterr().out)
    unavailable_exit = 3
    if code != unavailable_exit or result["outcome"] != "channel_unavailable":
        pytest.fail("Failed refresh was not reported as unavailable")
    if result["selected_channel"]["status"] != "withdrawn":
        pytest.fail("Failed refresh hid the prior offline withdrawal")
    if result["observed_selection"] != {"kind": "bundled"}:
        pytest.fail("Failed refresh did not preserve the observed selection")


def test_first_client_upgrade_required_does_not_select(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A supported catalog row without client capability does not authorize a pin."""
    check = _catalog_check(object())
    check.outcome = "first_client_upgrade_required"

    async def check_catalog(*_args: object) -> object:
        return check

    async def forbidden(*_args: object, **_kwargs: object) -> str:
        pytest.fail("A consumer without catalog capability attempted to select a record")

    monkeypatch.setattr(support.catalog_intake, "check_catalog", check_catalog)
    monkeypatch.setattr(support.catalog_intake, "update_catalog", forbidden)
    monkeypatch.setattr(support, "_tool", lambda *_args: tmp_path / "gh")
    monkeypatch.setattr(support, "_current_helper", lambda _args: (None, None, "unavailable"))
    arguments = argparse.Namespace(
        gh=None, codex_version="0.177.1", network_seconds=10, support_action="update"
    )
    result: dict[str, object] = {}
    code = asyncio.run(vars(support)["_catalog_operation"](arguments, object(), result))
    if code != 1 or result["outcome"] != "first_client_upgrade_required":
        pytest.fail("Missing catalog capability was not kept distinct")
    if "first_client_upgrade_required" not in str(result["details"]):
        pytest.fail("The disabled selection reason was not shown")


def test_corrupt_installed_wheel_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed installed wheel is reported without a crash or record selection."""

    @dataclass(frozen=True)
    class Binding:
        manifest_sha256: str = "a" * 64

    @dataclass(frozen=True)
    class Disposition:
        status: str = "channel_not_observed"

    check = _catalog_check(object())
    context = SimpleNamespace(
        installation_id=uuid4(), release=tmp_path, consumer_version="0.9.0", binding=Binding()
    )
    selection = SimpleNamespace(status="bundled", selection=BundledSupport(), token=object())

    async def check_catalog(*_args: object) -> object:
        return check

    def bad_wheel(*_args: object) -> object:
        message = "Malformed wheel."
        raise zipfile.BadZipFile(message)

    monkeypatch.setattr(
        support, "resolve_support_context", lambda *_args: SimpleNamespace(context=context)
    )
    monkeypatch.setattr(support, "read_selection", lambda *_args: selection)
    monkeypatch.setattr(support, "resolve_support_selection", lambda *_args: selection)
    monkeypatch.setattr(support, "resolve_channel_disposition", lambda *_args: Disposition())
    monkeypatch.setattr(support, "_tool", lambda *_args: tmp_path / "gh")
    monkeypatch.setattr(
        support, "_current_helper", lambda _args: (tmp_path / "helper", "a" * 64, "observed")
    )
    monkeypatch.setattr(support, "read_installed_support_resources", bad_wheel)
    monkeypatch.setattr(support.catalog_intake, "check_catalog", check_catalog)
    parser = argparse.ArgumentParser()
    add_support_commands(parser.add_subparsers(dest="support_action", required=True))
    arguments = parser.parse_args(["update", "--codex-version", "0.177.1", "--json"])
    code = run_support(arguments)
    result = json.loads(capsys.readouterr().out)
    unavailable_exit = 3
    if code != unavailable_exit or result["outcome"] != "unavailable":
        pytest.fail("Malformed wheel was not reported as unavailable")
    if result["observed_selection"] != {"kind": "bundled"}:
        pytest.fail("Malformed wheel obscured the actual saved selection")

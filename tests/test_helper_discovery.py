# Copyright (c) 2026

"""Installed helper discovery observes the running release and refuses damage."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from codex_session_gc.cli import helper_discovery as discovery
from codex_session_gc.cli import mcp_server

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from codex_session_gc.installation.helper_observation import HelperObservation
    from codex_session_gc.installation.read_budget import ReadBudget


@pytest.fixture
def managed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, SimpleNamespace]:
    """Create a synthetic managed release for resolver observations."""
    root = tmp_path / "custom" / "releases" / "1.2.3"
    (root / "venv").mkdir(parents=True)
    (root.parent.parent / "installations").mkdir()
    (root / "manifest.json").write_bytes(b"manifest")
    helper = root / "codex-session-gc-native"
    helper.write_bytes(b"qualified helper")
    helper.chmod(0o755)
    digest = hashlib.sha256(helper.read_bytes()).digest()
    contract = SimpleNamespace(
        binary_sha256=digest, source_identity="source", evidence=SimpleNamespace(data=b"contract")
    )
    entry = SimpleNamespace(sha256=digest.hex(), size=helper.stat().st_size)
    manifest = SimpleNamespace(
        version="1.2.3",
        files={helper.name: entry},
        raw={
            "wire_version": discovery.WIRE_VERSION,
            "native_source_identity": "source",
            "wheel_contract_sha256": hashlib.sha256(b"contract").hexdigest(),
        },
    )
    monkeypatch.setattr(discovery.sys, "prefix", str(root / "venv"))
    monkeypatch.setattr(discovery, "load_closed_work_contract", lambda: contract)
    monkeypatch.setattr(discovery, "parse_manifest", lambda _: manifest)
    monkeypatch.setattr(discovery, "version", lambda _: "1.2.3")
    monkeypatch.setenv("PATH", "")
    return root, helper, manifest


def test_managed_helper_is_selected(managed: tuple[Path, Path, SimpleNamespace]) -> None:
    """Select the matching managed executable."""
    _, helper, _ = managed
    result = discovery.discover_helper()
    if result.path != helper:
        pytest.fail("Unexpected helper discovery result.")
    if result.reason is not None:
        pytest.fail("Unexpected helper discovery result.")


@pytest.mark.parametrize(
    "damage",
    [
        "manifest_missing",
        "manifest_conflict",
        "helper_missing",
        "helper_changed",
        "helper_symlink",
        "package_missing",
    ],
)
def test_managed_damage_refuses_path_fallback(
    managed: tuple[Path, Path, SimpleNamespace],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    damage: str,
) -> None:
    """Report damaged releases even when PATH has matching bytes."""
    root, helper, manifest = managed
    alternative = tmp_path / "codex-session-gc-native"
    alternative.write_bytes(helper.read_bytes())
    alternative.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    if damage == "manifest_missing":
        (root / "manifest.json").unlink()
    elif damage == "package_missing":

        def missing_version(_name: str) -> str:
            name = "codex-session-gc"
            raise discovery.PackageNotFoundError(name)

        monkeypatch.setattr(discovery, "version", missing_version)
    elif damage == "manifest_conflict":
        manifest.version = "2.0.0"
    elif damage == "helper_missing":
        helper.unlink()
    elif damage == "helper_changed":
        helper.write_bytes(b"different")
    else:
        helper.unlink()
        helper.symlink_to(alternative)
    result = discovery.discover_helper()
    if result.path is not None:
        pytest.fail("Unexpected helper discovery result.")
    if "Installed release helper unavailable" not in result.reason:
        pytest.fail("Unexpected helper discovery result.")
    if "reinstall" not in result.reason:
        pytest.fail("Unexpected helper discovery result.")


@pytest.mark.parametrize(
    "damage", ["contract_hash", "exec_denied", "deep_manifest", "deep_contract"]
)
def test_managed_contract_and_parser_damage(
    managed: tuple[Path, Path, SimpleNamespace], monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    """Contract mismatch, execution refusal and parser recursion fail closed."""
    _, _, manifest = managed
    if damage == "contract_hash":
        manifest.raw["wheel_contract_sha256"] = "0" * 64
    elif damage == "exec_denied":
        monkeypatch.setattr(discovery.os, "access", lambda *_args, **_kwargs: False)
    else:

        def nested_failure(*_args: object) -> None:
            message = "Nested metadata exceeds parser recursion limit."
            raise RecursionError(message)

        target = "parse_manifest" if damage == "deep_manifest" else "load_closed_work_contract"
        monkeypatch.setattr(discovery, target, nested_failure)
    result = discovery.discover_helper()
    if result.path is not None or result.reason is None:
        pytest.fail("Damaged managed release should be unavailable.")
    if "Installed release helper unavailable" not in result.reason:
        pytest.fail("Managed release failure should be explained.")


def test_replacement_during_observation_is_refused(
    managed: tuple[Path, Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refuse a path replacement while the descriptor is held."""
    root, _, _ = managed
    if not root.is_dir():
        pytest.fail("Managed release fixture is absent.")
    original = discovery.observe_helper

    @contextmanager
    def replace_after_hash(path: Path, budget: ReadBudget) -> Iterator[HelperObservation]:
        with original(path, budget) as observation:
            path.unlink()
            path.write_bytes(b"replacement")
            path.chmod(0o755)
            yield observation

    monkeypatch.setattr(discovery, "observe_helper", replace_after_hash)
    result = discovery.discover_helper()
    if result.path is not None:
        pytest.fail("Unexpected helper discovery result.")
    if "changed" not in result.reason:
        pytest.fail("Unexpected helper discovery result.")


def test_mcp_implicit_and_explicit_helper_routes(
    managed: tuple[Path, Path, SimpleNamespace],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Implicit startup resolves a helper; explicit startup preserves its path."""
    _, helper, _ = managed
    calls: list[object] = []

    class Server:
        def run(self, transport: str) -> None:
            if transport != "stdio":
                pytest.fail("Unexpected helper discovery result.")

    def create(_home: Path, selected: object, _receipts: object, **_kwargs: object) -> Server:
        calls.append(selected)
        return Server()

    monkeypatch.setattr(mcp_server, "create_server", create)
    mcp_server.run(tmp_path)
    if calls[-1] != discovery.HelperDiscovery(helper, None):
        pytest.fail("Unexpected helper discovery result.")
    helper.unlink()
    mcp_server.run(tmp_path)
    if not (isinstance(calls[-1], discovery.HelperDiscovery)):
        pytest.fail("Unexpected helper discovery result.")
    if calls[-1].path is not None:
        pytest.fail("Unexpected helper discovery result.")
    if "Installed release helper unavailable" not in calls[-1].reason:
        pytest.fail("Unexpected helper discovery result.")
    explicit = tmp_path / "explicit"
    mcp_server.run(tmp_path, explicit)
    if calls[-1] != explicit:
        pytest.fail("Unexpected helper discovery result.")

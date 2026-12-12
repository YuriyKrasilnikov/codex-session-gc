# Copyright (c) 2026
# ruff: noqa: S101, S603, PLR2004

"""Release assembly preserves artifact identities and refuses mismatched inputs."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from hatchling.builders.sdist import SdistBuilder
from hatchling.builders.wheel import WheelBuilder

from codex_session_gc._version import __version__

_PROJECT = Path(__file__).resolve().parents[1]
_DOCUMENTS = (
    "README.md",
    "docs/index.md",
    "docs/install.md",
    "docs/getting-started.md",
    "docs/cleanup.md",
    "docs/mcp.md",
    "docs/maintaining-compatibility.md",
    "docs/contract.md",
    "docs/recovery.md",
    "docs/architecture.md",
    "docs/compatibility.md",
    "native/README.md",
    "native/build-inputs/provenance.json",
)
_LICENSE_FILES = (
    "LICENSE",
    "NOTICE",
    "third_party/NATIVE_NOTICES.txt",
    "third_party/RUST_LIBRARY_NOTICES.html",
    "third_party/NOTICE_SOURCES.json",
)


def _inputs(root: Path) -> tuple[Path, Path, Path, dict[str, str]]:
    """Build a tiny Python wheel and a lock-export fixture without native execution."""
    (root / "tools").mkdir()
    (root / "tools/__init__.py").write_bytes((_PROJECT / "tools/__init__.py").read_bytes())
    (root / ".gitignore").write_text("__pycache__/\n")
    tool = root / "tools/build_release.py"
    tool.write_bytes((_PROJECT / "tools/build_release.py").read_bytes())
    (root / "tools/source_map.py").write_bytes((_PROJECT / "tools/source_map.py").read_bytes())
    for name in _DOCUMENTS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "fixture documentation\n" if path.suffix != ".json" else '{"commit":"test"}\n'
        )
    for name in _LICENSE_FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture license attribution\n" if path.suffix != ".json" else "{}\n")
    helper = root / "helper"
    helper.write_bytes(b"synthetic qualified helper bytes")
    wheel = root / "codex_session_gc-1.2.3-py3-none-any.whl"
    contract = {
        "binary_sha256": list(hashlib.sha256(helper.read_bytes()).digest()),
        "source_identity": "synthetic-source",
        "wire_version": 6,
    }
    source_contract = root / "src/codex_session_gc/execution/closed_work_contract.json"
    source_contract.parent.mkdir(parents=True)
    source_contract.write_text(json.dumps(contract))
    package = root / "src/codex_session_gc"
    (package / "__init__.py").write_text('"""Synthetic release fixture."""\n')
    artifacts = package / "artifacts"
    artifacts.mkdir()
    for name in ("__init__.py", "bundle.py"):
        (artifacts / name).write_bytes(
            (_PROJECT / "src/codex_session_gc/artifacts" / name).read_bytes()
        )
    (package / "_version.py").write_text('__version__ = "1.2.3"\n')
    (package / "api.py").write_text("SELECTED = 'original'\n")
    (package / "resources").mkdir()
    (package / "resources/settings.json").write_text('{"fixture":true}\n')
    included = [
        "src/codex_session_gc",
        "tools/build_release.py",
        "tools/source_map.py",
        "pyproject.toml",
        "uv.lock",
        *_DOCUMENTS,
        *_LICENSE_FILES,
    ]
    (root / "pyproject.toml").write_text(
        '[project]\nname="codex-session-gc"\ndynamic=["version"]\n'
        'requires-python=">=3.14"\ndependencies=["fixture-dependency==1.0", "pysqlite3==0.6.2"]\n'
        'license="Apache-2.0"\n' + "license-files=" + json.dumps(list(_LICENSE_FILES)) + "\n"
        '[tool.hatch.version]\npath="src/codex_session_gc/_version.py"\n'
        '[build-system]\nrequires=["hatchling==1.32.4"]\nbuild-backend="hatchling.build"\n'
        '[tool.hatch.build.targets.wheel]\npackages=["src/codex_session_gc"]\n'
        "[tool.hatch.build.targets.sdist]\nonly-include=" + json.dumps(included) + "\n"
    )
    (root / "uv.lock").write_text("synthetic lock\n")
    built = Path(next(WheelBuilder(str(root)).build(directory=str(root))))
    assert built == wheel
    binary = root / "bin"
    binary.mkdir()
    uv = binary / "uv"
    locked = "fixture-dependency==1.0 --hash=sha256:" + "a" * 64 + "\n"
    locked += (
        "pysqlite3==0.6.2 --hash=sha256:"
        "4766d49c3a6ae9a94ac73fdd020deacd92ab7b28dbaa74345dd8670479ca0ec5\n"
    )
    uv.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({locked!r})\n")
    uv.chmod(0o755)
    environment = os.environ.copy()
    environment["PATH"] = str(binary) + os.pathsep + os.defpath
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONPATH"] = str(root / "src") + os.pathsep + environment.get("PYTHONPATH", "")
    return tool, wheel, helper, environment


def _write_wheel(path: Path, payload: dict[str, bytes]) -> None:
    """Generate correct RECORD hashes for independent tiny-wheel mutation cases."""
    metadata = next(name for name in payload if name.endswith(".dist-info/METADATA"))
    record = metadata.removesuffix("METADATA") + "RECORD"
    payload = {name: value for name, value in payload.items() if name != record}
    records = io.StringIO(newline="")
    writer = csv.writer(records)
    for name, value in payload.items():
        encoded = base64.urlsafe_b64encode(hashlib.sha256(value).digest()).decode().rstrip("=")
        writer.writerow([name, f"sha256={encoded}", len(value)])
    writer.writerow([record, "", ""])
    with zipfile.ZipFile(path, "w") as archive:
        for name, value in payload.items():
            archive.writestr(name, value)
        archive.writestr(record, records.getvalue())


def _run(
    tool: Path, wheel: Path, helper: Path, output: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.build_release",
            "--wheel",
            str(wheel),
            "--helper",
            str(helper),
            "--output",
            str(output),
        ],
        env=env,
        cwd=tool.parent.parent,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_sdist_contains_only_the_public_guides(tmp_path: Path) -> None:
    """Ship the same guides and examples as the matched bundle, with exact source bytes."""
    root = tmp_path / "project"
    for name in (
        "pyproject.toml",
        "src/codex_session_gc/_version.py",
        *_LICENSE_FILES,
        *_DOCUMENTS,
    ):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((_PROJECT / name).read_bytes())
    (root / "docs/draft.md").write_text("Unlisted draft")
    built = next(SdistBuilder(str(root)).build(directory=str(tmp_path)))
    with tarfile.open(built, "r:gz") as archive:
        members = {
            member.name.split("/", 1)[1]: member
            for member in archive.getmembers()
            if member.isfile()
        }
        assert {name for name in members if name.startswith("docs/")} == {
            name for name in _DOCUMENTS if name.startswith("docs/")
        }
        for name in _DOCUMENTS:
            stream = archive.extractfile(members[name])
            assert stream is not None
            with stream:
                assert stream.read() == (_PROJECT / name).read_bytes()


def test_missing_installation_guide_refuses_bundle(tmp_path: Path) -> None:
    """A checkout missing the linked installation procedure cannot produce a bundle."""
    tool, wheel, helper, env = _inputs(tmp_path)
    (tmp_path / "docs/install.md").unlink()
    output = tmp_path / "release"
    result = _run(tool, wheel, helper, output, env)
    assert result.returncode == 2
    assert "docs/install.md" in result.stderr
    assert not output.exists()


def test_bundle_binds_payload_and_local_wheel_requirement(tmp_path: Path) -> None:
    """Artifact version, hashes, permissions and deterministic manifests survive assembly."""
    tool, wheel, helper, env = _inputs(tmp_path)
    (tmp_path / "docs/draft.md").write_text("Unlisted draft")
    first, second = tmp_path / "first", tmp_path / "second"
    for output in (first, second):
        result = _run(tool, wheel, helper, output, env)
        assert result.returncode == 0, result.stderr
    assert (first / "manifest.json").read_bytes() == (second / "manifest.json").read_bytes()
    manifest = json.loads((first / "manifest.json").read_bytes())
    assert manifest["package_version"] == "1.2.3"
    assert manifest["requires_python"] == ">=3.14"
    assert manifest["native_source_identity"] == "synthetic-source"
    expected = {
        *_DOCUMENTS,
        *_LICENSE_FILES,
        wheel.name,
        "codex-session-gc-native",
        "requirements-runtime.txt",
        "install-requirements.txt",
    }
    assert set(manifest["payload"]) == expected
    for name, identity in manifest["payload"].items():
        raw = (first / name).read_bytes()
        assert identity == {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    assert (first / "install-requirements.txt").read_text() == (
        "-r requirements-runtime.txt\n"
        f"./{wheel.name} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}\n"
    )
    assert (first / "codex-session-gc-native").stat().st_mode & 0o777 == 0o755


def test_wrong_helper_refuses_without_output(tmp_path: Path) -> None:
    """An otherwise valid wheel cannot authorize different native bytes."""
    tool, wheel, helper, env = _inputs(tmp_path)
    helper.write_bytes(b"different helper")
    output = tmp_path / "release"
    result = _run(tool, wheel, helper, output, env)
    assert result.returncode == 2
    assert not output.exists()


@pytest.mark.parametrize(
    "mismatch",
    [
        "version",
        "python",
        "dependencies",
        "raw-profile",
        "stale-pair",
        "license-expression",
        "license-file",
        "notice-bytes",
        "source-notice-change",
    ],
)
def test_wheel_must_match_the_selected_source_before_assembly(
    tmp_path: Path, mismatch: str
) -> None:
    """Matching historical artifacts cannot be bundled with a different current source."""
    tool, wheel, helper, env = _inputs(tmp_path)
    contract_name = "codex_session_gc/execution/closed_work_contract.json"
    with zipfile.ZipFile(wheel) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    metadata_name = next(name for name in entries if name.endswith("/METADATA"))
    metadata = entries[metadata_name].decode()
    if mismatch == "version":
        metadata = metadata.replace("Version: 1.2.3", "Version: 0.9.0")
        wheel = tmp_path / "codex_session_gc-0.9.0-py3-none-any.whl"
    elif mismatch == "python":
        metadata = metadata.replace(">=3.14", ">=3.13")
    elif mismatch == "dependencies":
        metadata = metadata.replace("fixture-dependency==1.0", "fixture-dependency==2.0")
    elif mismatch == "raw-profile":
        entries[contract_name] = json.dumps(json.loads(entries[contract_name]), indent=2).encode()
    elif mismatch == "stale-pair":
        helper.write_bytes(b"historical matching helper")
        contract = json.loads(entries[contract_name])
        contract["binary_sha256"] = list(hashlib.sha256(helper.read_bytes()).digest())
        entries[contract_name] = json.dumps(contract).encode()
    elif mismatch == "license-expression":
        metadata = metadata.replace("License-Expression: Apache-2.0", "License-Expression: MIT")
    elif mismatch == "license-file":
        metadata = metadata.replace("License-File: NOTICE\n", "")
    elif mismatch == "notice-bytes":
        entries["codex_session_gc-1.2.3.dist-info/licenses/NOTICE"] = b"different attribution"
    else:
        (tmp_path / "NOTICE").write_bytes(b"new source attribution")
    entries[metadata_name] = metadata.encode()
    _write_wheel(wheel, entries)
    output = tmp_path / "release"
    result = _run(tool, wheel, helper, output, env)
    assert result.returncode == 2
    assert not output.exists()


@pytest.mark.parametrize("problem", ["unhashed-export", "existing-output"])
def test_invalid_inputs_leave_existing_data_untouched(tmp_path: Path, problem: str) -> None:
    """No unpinned runtime dependencies or replacement of a prior release is allowed."""
    tool, wheel, helper, env = _inputs(tmp_path)
    output = tmp_path / "release"
    if problem == "unhashed-export":
        (tmp_path / "bin/uv").write_text(f"#!{sys.executable}\nprint('dependency==1.0')\n")
    else:
        output.mkdir()
        (output / "keep").write_bytes(b"existing release")
    result = _run(tool, wheel, helper, output, env)
    assert result.returncode == 2
    if output.exists():
        assert {path.name: path.read_bytes() for path in output.iterdir()} == {
            "keep": b"existing release"
        }
    else:
        assert problem == "unhashed-export"


def test_dynamic_version_comes_from_selected_source(tmp_path: Path) -> None:
    """The selected source version, not the imported package, binds the wheel."""
    tool, wheel, helper, env = _inputs(tmp_path)
    (tmp_path / "src/codex_session_gc/_version.py").write_text('__version__ = "1.2.4"\n')
    output = tmp_path / "release"
    result = _run(tool, wheel, helper, output, env)
    assert result.returncode == 2
    assert not output.exists()


@pytest.mark.parametrize(
    "provider", ['path="other.py"', 'path="src/codex_session_gc/_version.py"\nsource="custom"']
)
def test_source_mapping_refuses_unqualified_version_providers(
    tmp_path: Path, provider: str
) -> None:
    """Only the selected built-in provider can supply dynamic metadata."""
    tool, wheel, helper, env = _inputs(tmp_path)
    project = tmp_path / "pyproject.toml"
    project.write_text(
        project.read_text().replace('path="src/codex_session_gc/_version.py"', provider)
    )
    result = _run(tool, wheel, helper, tmp_path / "release", env)
    assert result.returncode == 2


@pytest.mark.parametrize("stale", [False, True])
def test_source_version_ignores_distribution_metadata(tmp_path: Path, *, stale: bool) -> None:
    """Source imports are independent of distribution metadata."""
    source = Path(__file__).resolve().parents[1] / "src"
    if stale:
        metadata = tmp_path / "codex_session_gc-0.7.1.dist-info"
        metadata.mkdir()
        (metadata / "METADATA").write_text("Name: codex-session-gc\nVersion: 0.7.1\n")
    script = (
        "import importlib.metadata as m; import codex_session_gc._version as p; "
        "print(p.__version__); "
        "print(next((d.version for d in m.distributions() "
        "if d.metadata.get('Name') == 'codex-session-gc'), 'absent'))"
    )
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(source), str(tmp_path))))
    result = subprocess.run(
        [sys.executable, "-S", "-c", script], env=env, check=True, capture_output=True, text=True
    )
    assert result.stdout.splitlines() == [__version__, "0.7.1" if stale else "absent"]


def test_cli_version_needs_no_home(tmp_path: Path) -> None:
    """A version request does not require application state."""
    env = dict(os.environ, HOME=str(tmp_path / "missing"))
    result = subprocess.run(
        [sys.executable, "-c", "from codex_session_gc.cli.main import main; main(['--version'])"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == __version__
    assert not (tmp_path / "missing").exists()

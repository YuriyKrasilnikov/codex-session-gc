# Copyright (c) 2026

"""Exercise the acquisition shell with local transport substitutes."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/artifacts.yml"


def _acquisition_script() -> str:
    text = _WORKFLOW.read_text()
    section = text.split("      - name: Read and verify the declared native component\n", 1)[1]
    body = section.split("        run: |\n", 1)[1].split(
        "      - name: Transfer the verified component", 1
    )[0]
    return textwrap.dedent(body)


@pytest.mark.parametrize(
    ("event", "mode", "has_transport", "expected", "download", "identity"),
    [
        ("push", "", False, 0, False, "matching"),
        ("workflow_dispatch", "support", False, 0, False, "matching"),
        ("workflow_dispatch", "candidate", False, 1, False, "matching"),
        ("push", "", True, 0, True, "matching"),
        ("pull_request", "", True, 0, True, "matching"),
        ("workflow_dispatch", "support", True, 0, False, "matching"),
        ("workflow_dispatch", "candidate", True, 0, True, "matching"),
        ("workflow_dispatch", "candidate", True, 1, False, "wrong_digest"),
        ("workflow_dispatch", "candidate", True, 1, False, "wrong_size"),
        ("workflow_dispatch", "candidate", True, 1, False, "missing"),
        ("workflow_dispatch", "candidate", True, 1, False, "oversize"),
        ("workflow_dispatch", "candidate", True, 0, True, "fixture_valid"),
        ("workflow_dispatch", "candidate", True, 1, False, "fixture_partial"),
        ("workflow_dispatch", "candidate", True, 1, False, "fixture_mismatch"),
        ("workflow_dispatch", "candidate", True, 1, False, "fixture_oversize"),
    ],
)
def test_acquisition_routes(  # noqa: PLR0913, PLR0917
    tmp_path: Path,
    event: str,
    mode: str,
    has_transport: bool,  # noqa: FBT001
    expected: int,
    download: bool,  # noqa: FBT001
    identity: str,
) -> None:
    """Absent candidate transport fails and the older routes preserve their behavior."""
    root = tmp_path / "root"
    root.mkdir()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    component = b"fixture component"
    candidate: dict[str, object] = {"summary_sha256": "a" * 64}
    if has_transport:
        candidate["transport"] = {
            "asset_id": 123,
            "sha256": hashlib.sha256(component).hexdigest(),
            "bytes": len(component),
        }
    (tmp_path / "provenance").write_text(
        json.dumps(
            {
                "build_qualification": {
                    "native_candidate": candidate,
                    "fixture_helper_sha256": "c" * 64,
                }
            }
        )
    )
    (tmp_path / "component").write_bytes(component)
    curl = fake_bin / "curl"
    curl.write_text("""#!/usr/bin/python3
import os, pathlib, sys
args = sys.argv[1:]
if args == ['--version']:
    print('curl 8.4.0 test')
    raise SystemExit
with open(os.environ['FAKE_LOG'], 'a') as log:
    log.write(' '.join(args) + '\\n')
if '--header' in args and '@-' in args:
    sys.stdin.read()
if '--head' not in args:
    output = pathlib.Path(args[args.index('--output') + 1])
    source = 'provenance' if 'contents/native/' in args[-1] else 'component'
    output.write_bytes((pathlib.Path(os.environ['FAKE_ROOT']) / source).read_bytes())
""")
    curl.chmod(0o755)
    token = "private-fixture-token"  # noqa: S105
    env = dict(
        os.environ,
        PATH=f"{fake_bin}:/usr/bin:/bin",
        GC_ACQUIRE_ROOT=str(root),
        GC_ACQUIRE_TOKEN=token,
        GC_CANDIDATE_SHA="b" * 40,
        GC_DISPATCH_MODE=mode,
        GC_EXPECTED_ARCHIVE_SHA256=(
            ""
            if identity == "missing"
            else "0" * 64
            if identity == "wrong_digest"
            else hashlib.sha256(component).hexdigest()
        ),
        GC_EXPECTED_ARCHIVE_BYTES=(
            "536870913"
            if identity == "oversize"
            else "1"
            if identity == "wrong_size"
            else str(len(component))
        ),
        GC_FIXTURE_ASSET_ID="123" if identity.startswith("fixture_") else "",
        GC_GUARD_FIXTURE_SHA256=(
            ""
            if identity == "fixture_partial"
            else "d" * 64
            if identity == "fixture_mismatch"
            else "c" * 64
            if identity.startswith("fixture_")
            else ""
        ),
        GC_GUARD_FIXTURE_BYTES=(
            "536870913"
            if identity == "fixture_oversize"
            else "100661016"
            if identity.startswith("fixture_")
            else ""
        ),
        GITHUB_SHA="a" * 40,
        GITHUB_EVENT_NAME=event,
        GITHUB_OUTPUT=str(tmp_path / "out"),
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
        FAKE_LOG=str(tmp_path / "log"),
        FAKE_ROOT=str(tmp_path),
    )
    result = subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", _acquisition_script()], env=env, capture_output=True, check=False
    )
    if result.returncode != expected:
        pytest.fail(f"unexpected exit: {result.returncode}: {result.stderr!r}")
    log = (tmp_path / "log").read_text()
    if token in log or token.encode() in result.stdout + result.stderr:
        pytest.fail("acquisition token leaked")
    selected = "b" * 40 if mode == "candidate" and event == "workflow_dispatch" else "a" * 40
    if f"?ref={selected}" not in log:
        pytest.fail("source ref differs")
    if expected != 0 and "releases/assets/" in log:
        pytest.fail("asset fetched before candidate identity matched")
    if (root / "native-component.tar.gz").exists() != download:
        pytest.fail("component transfer differs")


def test_candidate_checkout_is_uncredentialed_and_no_candidate_release_upload() -> None:
    """Candidate checkout and retained outputs preserve the intended boundary."""
    text = _WORKFLOW.read_text()
    section = text.split("  matched-artifacts:\n", 1)[1].split("  stock-lifecycle:\n", 1)[0]
    if 'test "$(git rev-parse HEAD)" = "$GC_CANDIDATE_SHA"' not in section:
        pytest.fail("candidate checkout is not verified")
    if "persist-credentials: false" not in section or "contents: read" not in section:
        pytest.fail("candidate credentials boundary differs")
    release_upload = section.split("      - name: Retain verified artifacts and receipts\n", 1)[1]
    if (
        "if: github.event_name != 'workflow_dispatch'"
        not in release_upload.split("        uses:", 1)[0]
    ):
        pytest.fail("candidate release upload is enabled")


@pytest.mark.parametrize("candidate", ["", "a" * 39, "A" * 40, "a" * 40 + "; echo injected"])
def test_candidate_dispatch_rejects_invalid_identity(candidate: str) -> None:
    """Only a complete lowercase SHA reaches candidate acquisition."""
    text = _WORKFLOW.read_text()
    section = text.split("  validate-candidate-dispatch:\n", 1)[1].split("  acquire-native:\n", 1)[
        0
    ]
    script = textwrap.dedent(section.split("        run: |\n", 1)[1])
    env = dict(os.environ, GITHUB_REF="refs/heads/main", GC_CANDIDATE_SHA=candidate)
    result = subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", script], env=env, capture_output=True, check=False
    )
    if result.returncode == 0 or b"injected" in result.stdout:
        pytest.fail("invalid candidate identity was accepted")


def test_stock_fixture_is_acquired_without_candidate_code_and_is_optional() -> None:
    """The pinned fixture crosses jobs only through the verified acquisition."""
    text = _WORKFLOW.read_text()
    acquire = text.split("  acquire-native:\n", 1)[1].split("  acquire-native-readonly:\n", 1)[0]
    fixture = acquire.split("      - name: Acquire the pinned guard fixture", 1)[1]
    if "inputs.fixture_asset_id != ''" not in fixture:
        pytest.fail("fixture acquisition is no longer optional")
    if "GC_GUARD_FIXTURE_BYTES" not in fixture or "GC_GUARD_FIXTURE_SHA256" not in fixture:
        pytest.fail("fixture identity verification is absent")
    if "qualification.get('fixture_helper_sha256')" not in acquire:
        pytest.fail("fixture is not bound to candidate qualification")
    if "actions/checkout@" in acquire or "guard-fixture-${{ github.run_id }}" not in acquire:
        pytest.fail("candidate code or fixture transfer boundary differs")
    stock = text.split("  stock-lifecycle:\n", 1)[1].split("  staged-source:\n", 1)[0]
    if "inputs.fixture_asset_id != ''" not in stock or "GC_ACQUIRE_TOKEN" in stock:
        pytest.fail("stock job permission or skip boundary differs")
    if "for gc_case in v1-legacy v2-legacy v2-paginated" not in stock:
        pytest.fail("stock cases differ")

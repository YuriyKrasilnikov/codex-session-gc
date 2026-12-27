# Copyright (c) 2026

"""Exercise the acquisition shell with local transport substitutes."""

from __future__ import annotations

import compression.zstd
import hashlib
import json
import os
import subprocess
import sys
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
        ("workflow_dispatch", "support", False, 1, False, "matching"),
        ("workflow_dispatch", "candidate", False, 1, False, "matching"),
        ("push", "", True, 0, True, "matching"),
        ("push", "", True, 1, True, "corrupt"),
        ("workflow_dispatch", "candidate", True, 1, True, "truncated"),
        ("push", "", True, 22, False, "unavailable"),
        ("workflow_dispatch", "support", True, 22, False, "unavailable"),
        ("workflow_dispatch", "candidate", True, 22, False, "unavailable"),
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
    """Only a staged push can proceed without a locator in the acquisition job."""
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
    delivered = {"corrupt": component[::-1], "truncated": component[:-1]}.get(identity, component)
    (tmp_path / "component").write_bytes(delivered)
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
if os.environ['FAKE_IDENTITY'] == 'unavailable' and 'releases/assets/' in args[-1]:
    raise SystemExit(22)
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
        FAKE_IDENTITY=identity,
    )
    result = subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", _acquisition_script()], env=env, capture_output=True, check=False
    )
    if result.returncode != expected:
        pytest.fail(f"unexpected exit: {result.returncode}: {result.stderr!r}")
    archive_errors = {
        "wrong_digest": b"candidate archive differs from dispatch identity",
        "wrong_size": b"candidate archive differs from dispatch identity",
        "missing": b"candidate archive digest is invalid",
        "oversize": b"candidate archive exceeds the 512 MiB acquisition limit",
    }
    if identity in archive_errors and archive_errors[identity] not in result.stderr:
        pytest.fail("candidate archive validation was masked")
    log = (tmp_path / "log").read_text()
    if token in log or token.encode() in result.stdout + result.stderr:
        pytest.fail("acquisition token leaked")
    selected = "b" * 40 if mode == "candidate" and event == "workflow_dispatch" else "a" * 40
    if f"?ref={selected}" not in log:
        pytest.fail("source ref differs")
    if (root / "native-component.tar.gz").exists() != download:
        pytest.fail("component transfer differs")
    _check_transfer(root, identity, component, log, expected)


def _check_transfer(root: Path, identity: str, component: bytes, log: str, expected: int) -> None:
    if (
        identity == "truncated"
        and (root / "native-component.tar.gz").read_bytes() != component[:-1]
    ):
        pytest.fail("Expected a download one byte shorter than the declared size")
    if identity in {"corrupt", "truncated", "unavailable"}:
        if "releases/assets/" not in log:
            pytest.fail("Acquisition did not reach the declared asset")
    elif expected != 0 and "releases/assets/" in log:
        pytest.fail("asset fetched before candidate identity matched")


def test_pull_request_runs_only_staged_source_checks() -> None:
    """Keep asset acquisition and qualification out of the pull request path."""
    text = _WORKFLOW.read_text()
    jobs = text.split("jobs:\n", 1)[1]
    before, staged = jobs.split("  staged-source:\n", 1)
    staged, after = staged.split("  attest-artifacts:\n", 1)
    if "pull_request" in before + after:
        pytest.fail("Unexpected pull request route outside the source job")
    if "github.event_name == 'pull_request' ||" not in staged or "always()" not in staged:
        pytest.fail("A skipped acquisition must still allow the pull request source job")
    if "contents: read" not in staged or "persist-credentials: false" not in staged:
        pytest.fail("Source checkout must remain read-only")
    if "python3 -m tools.ci_native --route" not in staged:
        pytest.fail("Source checks must validate a declared locator")
    if any(step in staged for step in ("curl ", "GC_ACQUIRE_TOKEN", "upload-artifact", "attest@")):
        pytest.fail("Staged source checks must not acquire or publish assets")


def test_candidate_validation_dependencies() -> None:
    """Inspect declared gates separately from hosted execution of the job graph."""
    text = _WORKFLOW.read_text()
    acquire, rest = text.split("  acquire-native:\n", 1)[1].split("  matched-artifacts:\n", 1)
    matched, rest = rest.split("  stock-lifecycle:\n", 1)
    stock = rest.split("  staged-source:\n", 1)[0]
    if (
        "needs: validate-candidate-dispatch" not in acquire
        or "!cancelled()" not in acquire
        or "github.event_name == 'push' ||" not in acquire
        or "inputs.mode == 'support' ||" not in acquire
        or "inputs.mode == 'candidate' && needs.validate-candidate-dispatch.result == 'success'"
        not in acquire
    ):
        pytest.fail("Acquisition must require dispatch validation only for candidates")
    dependencies = "needs: [validate-candidate-dispatch, acquire-native]"
    if dependencies not in matched or dependencies not in stock:
        pytest.fail("A candidate job lost the dispatch validation dependency")
    guard = "github.event_name == 'workflow_dispatch' && needs.validate-candidate-dispatch.result"
    if f"{guard} != 'success'" not in matched or "always()" not in matched:
        pytest.fail("Qualification must reject an unvalidated candidate without blocking a push")
    if "needs.validate-candidate-dispatch.result == 'success'" not in stock:
        pytest.fail("Stock checks must require validated dispatch")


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


def _run_workflow(
    script: str, env: dict[str, str], cwd: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        ["/bin/bash", "-c", script], env=env, cwd=cwd, capture_output=True, check=False
    )


@pytest.mark.parametrize(
    ("candidate", "workflow", "accepted"),
    [
        ("", "b" * 40, False),
        ("a" * 39, "b" * 40, False),
        ("A" * 40, "b" * 40, False),
        ("a" * 40 + "; echo injected", "b" * 40, False),
        ("a" * 40, "c" * 40, False),
        ("a" * 40, "b" * 40, True),
    ],
)
def test_candidate_dispatch_identity(candidate: str, workflow: str, *, accepted: bool) -> None:
    """Only a complete lowercase SHA reaches candidate acquisition."""
    text = _WORKFLOW.read_text()
    section = text.split("  validate-candidate-dispatch:\n", 1)[1].split("  acquire-native:\n", 1)[
        0
    ]
    script = textwrap.dedent(section.split("        run: |\n", 1)[1])
    env = dict(
        os.environ,
        GITHUB_REF="refs/heads/main",
        GC_CANDIDATE_SHA=candidate,
        GITHUB_WORKFLOW_SHA=workflow,
        GITHUB_SHA="b" * 40,
        GITHUB_RUN_ID="8",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_STEP_SUMMARY=os.devnull,
    )
    result = _run_workflow(script, env)
    if (result.returncode == 0) != accepted or b"injected" in result.stdout:
        pytest.fail("workflow and candidate identity validation differs")


def test_stock_fixture_is_acquired_without_candidate_code_and_is_optional() -> None:
    """The pinned fixture crosses jobs only through the verified acquisition."""
    text = _WORKFLOW.read_text()
    acquire = text.split("  acquire-native:\n", 1)[1].split("  matched-artifacts:\n", 1)[0]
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


def _stock_script(step: str) -> str:
    section = _WORKFLOW.read_text().split(f"      - name: {step}\n", 1)[1]
    return textwrap.dedent(section.split("        run: |\n", 1)[1].split("      - name:", 1)[0])


@pytest.mark.parametrize("problem", ["none", "failed", "missing", "wrong", "wrong_helper"])
def test_stock_receipts(tmp_path: Path, problem: str) -> None:
    """A single missing or invalid observation fails the job without skipping later cases."""
    probe = tmp_path / "native/helper/tests/stock_spawn_lifecycle.py"
    probe.parent.mkdir(parents=True)
    probe.write_text("""import json, os, sys
def arg(name):
    return sys.argv[sys.argv.index('--' + name) + 1]
mode = arg('mode')
history = arg('history-mode')
problem = os.environ['PROBLEM'] if mode == 'v1' else 'none'
if problem == 'failed':
    raise SystemExit(1)
if problem == 'missing':
    raise SystemExit(0)
print(json.dumps(dict(status='observed', mode=mode, history_mode=history,
    stock_version='0.180.0' if problem == 'wrong' else arg('stock-version'),
    child_history_mode='paginated' if mode == 'v1' else history,
    stock_sha256=arg('stock-sha256'), fixture_sha256=arg('fixture-sha256'),
    native_sha256='bad' if problem == 'wrong_helper' else arg('native-sha256'))))
""")
    (tmp_path / "native-reuse.json").write_text(
        json.dumps({"qualification": {"helper_sha256": "c" * 64}})
    )
    env = dict(
        os.environ,
        GC_CI_ROOT=str(tmp_path),
        GC_STOCK_VERSION="0.178.0",
        GC_STOCK_SHA256="a" * 64,
        GC_GUARD_FIXTURE_SHA256="b" * 64,
        PROBLEM=problem,
        UV_PROJECT_ENVIRONMENT=sys.prefix,
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
    )
    result = _run_workflow(_stock_script("Observe the three stock lifecycle paths"), env, tmp_path)
    if (result.returncode == 0) != (problem == "none"):
        pytest.fail(f"incorrect lifecycle result: {result.stderr!r}")
    for case in ("v1-legacy", "v2-legacy", "v2-paginated"):
        receipt = json.loads((tmp_path / f"stock-{case}.json").read_text())
        expected = "failed" if case == "v1-legacy" and problem != "none" else "observed"
        if receipt["status"] != expected:
            pytest.fail(f"unexpected lifecycle receipt for {case}")


@pytest.mark.parametrize("problem", ["none", "size", "archive", "executable"])
def test_stock_archive_pins(tmp_path: Path, problem: str) -> None:
    """Verify the compressed identity before extraction and the executable before launch."""
    binary = b"stock executable"
    archive = compression.zstd.compress(binary)
    (tmp_path / "input").write_bytes(archive)
    (tmp_path / "fixture").touch()
    env = dict(
        os.environ,
        GC_CI_ROOT=str(tmp_path),
        GC_STOCK_VERSION="0.180.0",
        GC_STOCK_ARCHIVE_BYTES=str(len(archive) + int(problem == "size")),
        GC_STOCK_ARCHIVE_SHA256="a" * 64
        if problem == "archive"
        else hashlib.sha256(archive).hexdigest(),
        GC_STOCK_SHA256="b" * 64 if problem == "executable" else hashlib.sha256(binary).hexdigest(),
        UV_PROJECT_ENVIRONMENT=sys.prefix,
    )
    script = 'curl() { cp "$GC_CI_ROOT/input" "$GC_CI_ROOT/stock.zst"; }\n' + _stock_script(
        "Obtain the exact stock producer"
    )
    result = _run_workflow(script, env, tmp_path)
    if (result.returncode == 0) != (problem == "none"):
        pytest.fail(f"stock verification differs: {result.stderr!r}")
    executable = tmp_path / "stock"
    if executable.exists() != (problem in {"executable", "none"}):
        pytest.fail("stock archive was extracted before validation")
    if os.access(executable, os.X_OK) != (problem == "none"):
        pytest.fail("executable was enabled without matching its identity")

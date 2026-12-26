# Copyright (c) 2026

"""Check the compatibility workflow's publication boundaries."""

import asyncio
import textwrap
from pathlib import Path

import pytest

from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation.process import OwnedProcessError, ProcessLimits, run_owned
from tools.compatibility import publication_visibility
from tools.compatibility.publication_visibility import ArtifactRequest, await_artifact
from tools.tests.test_publication_visibility import listing

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/compatibility.yml"


def _require(text: str, fragments: tuple[str, ...]) -> None:
    for fragment in fragments:
        if fragment not in text:
            pytest.fail(f"Missing workflow requirement: {fragment}")


def _before(text: str, first: str, second: str) -> None:
    if first not in text or second not in text or text.index(first) >= text.index(second):
        pytest.fail(f"Workflow must place {first} before {second}")


def test_publication_workflow_binds_stage_before_signing_and_deploying() -> None:
    """Require the prepared identity through signing, deployment and readback."""
    text = _WORKFLOW.read_text()
    prepare = text.split("  prepare:\n", 1)[1].split("  attest:\n", 1)[0]
    attest = text.split("  attest:\n", 1)[1].split("  publish:\n", 1)[0]
    publish = text.split("  publish:\n", 1)[1]
    _require(prepare, ("stage_sha256: ${{ steps.prepare.outputs.stage_sha256 }}",))
    _before(prepare, "uv sync --locked", "publication prepare")
    _require(prepare, ("--only-group pages --no-build", '"$RUNNER_TEMP/guide-env/bin/python"'))
    if "setup-uv" in attest + publish or "guide-env" in attest + publish:
        pytest.fail("The renderer belongs only in read-only preparation")
    if "id-token: write" in prepare or "attestations: write" in prepare:
        pytest.fail("Preparation must not have attestation permissions")
    _before(attest, "publication verify-stage", "uses: actions/attest@")
    _require(attest, ("subject-path: ${{ runner.temp }}/compat-stage/catalog.json",))
    _before(attest, "publication finalize", "name: compatibility-site")
    _before(publish, "name: compatibility-site", "publication predeploy")
    upload = "uses: actions/upload-pages-artifact@"
    if text.count(upload) != 1:
        pytest.fail("Only the checked directory may populate the Pages artifact")
    _before(publish, "publication predeploy", upload)
    _before(publish, upload, "publication await-pages")
    after_upload = publish.split("publication await-pages")[1]
    _before(after_upload, "publication predeploy", "uses: actions/deploy-pages@")
    _require(
        publish,
        (
            "steps.pages.outputs.artifact_id",
            "artifact_name: github-pages-${{ github.run_id }}-${{ github.run_attempt }}",
        ),
    )
    _require(attest, ("needs: prepare",))
    _require(publish, ("needs: [prepare, attest]",))
    _require(
        publish.split(upload)[1].split("      - id: deploy")[0],
        ("path: ${{ runner.temp }}/compat-site",),
    )
    _before(publish, "uses: actions/deploy-pages@", "publication readback")
    for job in (attest, publish):
        _require(
            job,
            (
                "STAGE_SHA256: ${{ needs.prepare.outputs.stage_sha256 }}",
                '--stage-sha256 "$STAGE_SHA256"',
            ),
        )
    _require(publish, ("name: Publish compatibility", "name: github-pages"))


def test_publication_workflow_uses_main_and_serializes_release_refresh() -> None:
    """Require main-only publication and a serialized release refresh."""
    _require(
        _WORKFLOW.read_text(),
        (
            "branches: [main]",
            "types: [published, edited]",
            "group: compatibility-publication\n  cancel-in-progress: false",
            "gh workflow run compatibility.yml --repo YuriyKrasilnikov/codex-session-gc --ref main",
            "github.ref == 'refs/heads/main'",
            "compatibility/**",
            "docs/*.md",
            "native/README.md",
            "- README.md",
            "tools/compatibility/publication*.py",
        ),
    )


def _visibility_steps() -> list[str]:
    text = _WORKFLOW.read_text()
    actions = text.split("publication await-pages", 1)[1].split(
        "      - name: Recheck the publication", 1
    )[0]
    expected = "pattern: github-pages-${{ github.run_id }}-${{ github.run_attempt }}"
    count = 3
    for fragment in (
        "uses: actions/download-artifact@",
        expected,
        "digest-mismatch: error",
        "timeout-minutes: 1",
    ):
        if actions.count(fragment) != count:
            pytest.fail("Expected three bounded same-run searches with digest verification")
    if (
        "github-token:" in actions
        or "continue-on-error:" in actions
        or text.count("uses: actions/deploy-pages@") != 1
    ):
        pytest.fail("The workflow must use the same-run client and a single deployment")
    _require(
        actions,
        (
            "if: steps.visibility_1.outputs.absent == 'true'",
            "if: steps.visibility_2.outputs.absent == 'true'",
            "run: sleep 10",
            "run: sleep 20",
        ),
    )
    return [
        textwrap.dedent(part.split("\n      -", 1)[0])
        for part in actions.split("        run: |\n")[1:]
    ]


@pytest.mark.parametrize("appearance", ["delayed", "empty", "changed"])
def test_workflow_checks_archive_after_rest_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, appearance: str
) -> None:
    """Execute the workflow's exact presence and byte checks with independent listing delays."""
    environment = {
        "PATH": "/usr/bin:/bin",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    check_one, check_two, compare = _visibility_steps()
    archive = b"original archive"
    (tmp_path / "artifact.tar").write_bytes(archive)
    lookup = tmp_path / "pages-lookup"
    lookup.mkdir()

    async def rest(*_args: object, **_kwargs: object) -> bytes:
        return listing("github-pages-123-1")

    monkeypatch.setattr(publication_visibility, "run_owned", rest)

    async def execute(script: str) -> None:
        await run_owned(
            ["/bin/bash", "-eu", "-c", script],
            cwd=tmp_path,
            environment=environment,
            limits=ProcessLimits(10, 1024),
        )

    async def simulate() -> None:
        await await_artifact(
            ArtifactRequest(123, "github-pages-123-1", "a" * 40, 14, 1),
            tmp_path / "gh",
            tmp_path,
            environment,
            CatalogLimits(asyncio.get_running_loop().time() + 30),
        )

    asyncio.run(simulate())
    for step, script in enumerate((check_one, check_two), 1):
        output = tmp_path / f"output-{step}"
        environment["GITHUB_OUTPUT"] = str(output)
        asyncio.run(execute(script))
        if output.read_text().strip() != "absent=true":
            pytest.fail("An empty same-run listing must request another observation")
    if appearance != "empty":
        (lookup / "artifact.tar").write_bytes(archive if appearance == "delayed" else b"other")
    if appearance == "delayed":
        asyncio.run(execute(compare))
    else:
        with pytest.raises(OwnedProcessError):
            asyncio.run(execute(compare))

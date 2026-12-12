# Copyright (c) 2026

"""Check the compatibility workflow's publication boundaries."""

from pathlib import Path

import pytest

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
    _before(publish, upload, "uses: actions/deploy-pages@")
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

# Copyright (c) 2026
# ruff: noqa: D100, D103, S101, SLF001, PLC0415, ARG001, PLR0913, PLR0917, ASYNC240

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import tarfile
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from codex_session_gc.artifacts import ArtifactIdentity, SourceIdentity
from codex_session_gc.compatibility.catalog import Catalog, parse_catalog
from codex_session_gc.compatibility.discovery import CatalogLimits
from codex_session_gc.installation import provenance
from codex_session_gc.installation.discovery import Release
from tests.test_compatibility_catalog import _fixture
from tests.test_installation_payload import VERSION, _bundle
from tools.compatibility.publication_admission import (
    PublicationAdmissionError,
    validate_consumer_assemblies,
)
from tools.compatibility.publication_files import write_generation
from tools.compatibility.publication_readback import BASE, ReadbackError, readback_generation
from tools.compatibility.publication_views import (
    ProvenAssembly,
    ReleasedAssembly,
    prove_assembly,
    render_views,
)

if TYPE_CHECKING:
    from codex_session_gc.installation.provenance import VerifiedArtifact


async def _candidate_async(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native: str = "c"
) -> tuple[ReleasedAssembly, str, dict[str, str]]:
    source_raw = _bundle()
    output = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(source_raw), mode="r:gz") as source_tar,
        tarfile.open(fileobj=output, mode="w:gz") as target_tar,
    ):
        for member in source_tar:
            stream = source_tar.extractfile(member) if member.isfile() else None
            data = stream.read() if stream is not None else b""
            if member.name.endswith("/manifest.json"):
                value = json.loads(data)
                value["source_provenance"]["current_delivery_inputs"] = {
                    "manifest_sha256": native * 64
                }
                data = json.dumps(value).encode()
                member.size = len(data)
                manifest = hashlib.sha256(data).hexdigest()
                execution = {
                    "helper_sha256": value["payload"]["codex-session-gc-native"]["sha256"],
                    "profile_sha256": value["wheel_contract_sha256"],
                    "native_inputs_sha256": native * 64,
                }
            target_tar.addfile(member, io.BytesIO(data) if member.isfile() else None)
    raw = output.getvalue()
    path = tmp_path / "synthetic-assembly.tar.gz"
    path.write_bytes(raw)
    identity = ArtifactIdentity(hashlib.sha256(raw).hexdigest(), len(raw))
    source = SourceIdentity("a" * 40, "refs/heads/main")
    release_url = (
        "https://github.com/YuriyKrasilnikov/codex-session-gc/releases/download/"
        f"v{VERSION}/codex-session-gc-{VERSION}-linux-x86_64.tar.gz"
    )
    release = Release("v" + VERSION, VERSION, release_url, identity, source)

    async def fake_verifier(*_args: object, **_kwargs: object) -> bytes:
        return json.dumps(
            [
                {
                    "verificationResult": {
                        "statement": {
                            "predicateType": provenance.PREDICATE_TYPE,
                            "subject": [{"digest": {"sha256": identity.sha256}}],
                        }
                    }
                }
            ]
        ).encode()

    monkeypatch.setattr(provenance, "_run_verifier", fake_verifier)
    lease = await provenance.verify_artifact(path, identity, source, trusted_gh=Path("/bin/true"))
    return ReleasedAssembly(release, lease), manifest, execution


def _candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native: str = "c"
) -> tuple[ReleasedAssembly, str, dict[str, str]]:
    return asyncio.run(_candidate_async(tmp_path, monkeypatch, native))


def _catalog_fixture(manifest: str, execution: dict[str, str]) -> tuple[dict[str, Any], bytes]:
    document, raw = _fixture()
    record = json.loads(raw)
    record["execution"] = execution
    raw = json.dumps(record, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    document["records"] = [{"sha256": digest, "size": len(raw)}]
    document["consumers"][0]["decisions"][0]["record_sha256"] = digest
    document["consumers"][0]["execution"] = execution
    document["consumers"][0]["manifest_sha256"] = manifest
    document["consumers"][0]["version"] = VERSION
    return document, raw


def test_released_exact_consumer_produces_one_paired_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, raw = _catalog_fixture(manifest, execution)
    catalog = parse_catalog(json.dumps(document).encode())
    with assembly.lease:
        proof = prove_assembly(assembly)
        validate_consumer_assemblies(catalog, None, (proof,))
        badge, page, home = render_views(
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            (proof,),
            assembly,
            "b" * 40,
        )
    assert json.loads(badge) == {
        "schemaVersion": 1,
        "label": "Codex",
        "message": "0.177.1",
        "color": "blue",
    }
    assert b"refs/tags/rust-v0.177.1" in page
    assert b"Selected consumer." in page
    assert b"Highest supported Codex 0.177.1" in home
    assert f"/releases/tag/v{VERSION}".encode() in home
    assert b"Selected consumer." not in home


def test_same_version_without_matching_manifest_is_unassessed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, _ = _candidate(tmp_path, monkeypatch)
    document, raw = _fixture()
    document["consumers"][0]["version"] = VERSION
    catalog = parse_catalog(json.dumps(document).encode())
    with assembly.lease:
        badge, page, home = render_views(
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            (prove_assembly(assembly),),
            assembly,
            "b" * 40,
        )
    assert json.loads(badge) == {
        "schemaVersion": 1,
        "label": "Codex",
        "message": "—",
        "color": "lightgrey",
    }
    assert b"No assessment for this release." in page
    assert f"<code>{manifest}</code>".encode() in page
    assert b"Multiple builds share this version" in page
    assert document["consumers"][0]["manifest_sha256"].encode() not in page
    assert b"refs/tags/rust-v0.177.1" not in page
    assert b"No supported stable Codex version" in home
    assert b"0.177.1" not in home


def test_generation_binds_exact_static_objects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, raw = _catalog_fixture(manifest, execution)
    catalog = parse_catalog(json.dumps(document).encode())
    bundle = b'{"mediaType":"synthetic"}'
    site = tmp_path / "site"
    with assembly.lease:
        locator = write_generation(
            site,
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            bundle,
            123,
            2,
            "b" * 40,
            (prove_assembly(assembly),),
            assembly,
            root=Path(__file__).resolve().parents[2],
        )
    assert json.loads((site / "compatibility/current.json").read_bytes()) == locator
    home = (site / "index.html").read_text()
    matrix = (site / "compatibility/index.html").read_text()
    assert "<title>Review Codex session storage" in home
    assert "<title>Codex compatibility" in matrix
    assert 'href="/codex-session-gc/" aria-current="page"' in home
    assert 'href="/codex-session-gc/compatibility/" aria-current="page"' in matrix
    assert 'href="/codex-session-gc/"' in matrix
    assert 'href="/codex-session-gc/compatibility/"' in home
    assert 'href="/codex-session-gc/compatibility/#latest"' in home
    assert 'id="latest"' in matrix
    assert "<script" not in home
    assert "Synthetic example" in home
    assert "codex-session-gc storage --home /demo/codex" in home
    assert "Logical 2,400,000 bytes" in home
    assert "Ubuntu 26.04 LTS" in home
    assert "/guides/install/" in home
    assert "/guides/getting-started/" in home
    assert "/guides/recovery/#cleanup" in home
    assert "/guides/compatibility/#read-only-compatibility-observations" in matrix
    assert (site / "guides/index.html").is_file()
    assert '/blob/main/SUPPORT.md">Get help</a>' in home
    assert '/blob/main/CONTRIBUTING.md">Contribute</a>' in home
    assert (
        site / "compatibility/snapshots" / catalog.sha256 / "catalog.json"
    ).read_bytes() == catalog.raw
    assert (site / "compatibility/publications/123/2/catalog.sigstore.json").read_bytes() == bundle
    assert json.loads((site / "compatibility/badge.json").read_bytes()) == {
        "schemaVersion": 1,
        "label": "Codex",
        "message": "0.177.1",
        "color": "blue",
    }


def test_readback_rejects_mixed_generations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, raw = _catalog_fixture(manifest, execution)
    catalog = parse_catalog(json.dumps(document).encode())
    site = tmp_path / "site"
    with assembly.lease:
        write_generation(
            site,
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            b'{"mediaType":"synthetic"}',
            123,
            2,
            "b" * 40,
            (prove_assembly(assembly),),
            assembly,
            root=Path(__file__).resolve().parents[2],
        )

    class Transport:
        def __init__(self, *, changed: bool) -> None:
            self.changed = changed
            self.head_reads = 0

        async def get(self, url: str, *, limit: int, deadline: float, sink: object) -> None:
            assert deadline > 0
            assert url.startswith(BASE)
            relative = url.removeprefix(BASE)
            if relative == "current.json":
                self.head_reads += 1
            data = (site / "compatibility" / relative).read_bytes()
            if self.changed and relative == "current.json" and self.head_reads > 1:
                data = b"{}"
            assert len(data) <= limit
            sink(data)  # type: ignore[operator]

    async def check(*, changed: bool) -> None:
        loop = asyncio.get_running_loop()
        await readback_generation(
            Transport(changed=changed),
            site,
            catalog_sha256=catalog.sha256,
            run_id=123,
            run_attempt=2,
            deadline=loop.time() + 5,
        )

    asyncio.run(check(changed=False))
    with pytest.raises(ReadbackError):
        asyncio.run(check(changed=True))


def test_new_consumer_requires_matching_live_assembly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, _ = _catalog_fixture(manifest, execution)
    catalog = parse_catalog(json.dumps(document).encode())
    with pytest.raises(PublicationAdmissionError):
        validate_consumer_assemblies(catalog, None, ())
    with assembly.lease:
        proof = prove_assembly(assembly)
        validate_consumer_assemblies(catalog, None, (proof,))
    with pytest.raises(provenance.ProvenanceRefusalError):
        validate_consumer_assemblies(catalog, None, (proof,))
    validate_consumer_assemblies(catalog, catalog, ())


def test_prepare_finalize_predeploy_rechecks_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from shutil import copyfile

    from tools.compatibility import publication
    from tools.compatibility.publication_documents import guide_paths

    checkout = Path(__file__).resolve().parents[2]
    for source in ("README.md", "pyproject.toml", *guide_paths(checkout)):
        target = tmp_path / source
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(checkout / source, target)
    runner = tmp_path / "runner"
    runner.mkdir()
    monkeypatch.setenv("RUNNER_TEMP", str(runner))
    monkeypatch.setattr(
        publication,
        "_environment",
        lambda: (tmp_path, "b" * 40, 123, 2, "workflow_dispatch", Path("/bin/true"), "test-token"),
    )

    observations: dict[str, object] = {}

    async def fake_prepare(
        root: Path,
        commit: str,
        event: str,
        gh: Path,
        token: str,
        scratch: Path,
        run_id: int | None,
        run_attempt: int | None,
        publication_run_id: int,
        publication_run_attempt: int,
    ) -> tuple[
        Catalog,
        dict[str, bytes],
        tuple[ProvenAssembly, ...],
        ReleasedAssembly,
        list[ProvenAssembly],
        dict[str, object],
    ]:
        work = scratch / "synthetic"
        work.mkdir()
        assembly, manifest, execution = await _candidate_async(work, monkeypatch)
        document, raw = _catalog_fixture(manifest, execution)
        catalog = parse_catalog(json.dumps(document).encode())
        proof = prove_assembly(assembly)
        observations.update(
            format="codex-session-gc-publication-observations-v1",
            publisher_source="b" * 40,
            catalog_sha256=catalog.sha256,
            catalog_revision=catalog.revision,
            publication_run_id=publication_run_id,
            publication_run_attempt=publication_run_attempt,
            genesis=False,
            previous=None,
            overlap=[],
        )
        source_dir = root / "compatibility"
        source_dir.mkdir(exist_ok=True)
        (source_dir / "catalog.json").write_bytes(catalog.raw)
        return (
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            (proof,),
            assembly,
            [proof],
            observations,
        )

    async def fake_catalog_verify(
        path: Path,
        bundle_path: Path,
        verification: object,
        *,
        trusted_gh: Path,
        seconds: float,
    ) -> VerifiedArtifact:
        assert bundle_path.read_bytes() == b'{"mediaType":"synthetic"}'
        assert seconds > 0
        expected = verification.artifact  # type: ignore[attr-defined]
        source = verification.source  # type: ignore[attr-defined]

        async def fake_verifier(*_args: object, **_kwargs: object) -> bytes:
            return json.dumps(
                [
                    {
                        "verificationResult": {
                            "statement": {
                                "predicateType": provenance.PREDICATE_TYPE,
                                "subject": [{"digest": {"sha256": expected.sha256}}],
                            }
                        }
                    }
                ]
            ).encode()

        monkeypatch.setattr(provenance, "_run_verifier", fake_verifier)
        return await provenance.verify_artifact(path, expected, source, trusted_gh=trusted_gh)

    async def fake_check(*_args: object) -> None:
        return None

    async def fake_observe(
        *_args: object, **_kwargs: object
    ) -> tuple[None, None, None, None, dict[str, object], CatalogLimits, None, None]:
        return (
            None,
            None,
            None,
            None,
            observations,
            CatalogLimits(asyncio.get_running_loop().time() + 30),
            None,
            None,
        )

    monkeypatch.setattr(publication, "_prepare", fake_prepare)
    monkeypatch.setattr(publication, "_check_checkout", fake_check)
    monkeypatch.setattr(publication, "_observe", fake_observe)
    monkeypatch.setattr(publication, "_current_source", fake_check)
    monkeypatch.setattr(publication, "verify_catalog_artifact", fake_catalog_verify)
    stage = tmp_path / "stage"
    site = tmp_path / "site"
    bundle = tmp_path / "bundle"
    bundle.write_bytes(b'{"mediaType":"synthetic"}')
    stage_hash = ""

    def args(command: str) -> Namespace:
        return Namespace(
            command=command,
            stage=stage,
            site=site,
            bundle=bundle,
            assembly_run_id=None,
            assembly_run_attempt=None,
            stage_sha256=stage_hash,
        )

    asyncio.run(publication._run(args("prepare")))
    stage_hash = json.loads(capsys.readouterr().out)["stage_sha256"]
    asyncio.run(publication._run(args("verify-stage")))
    asyncio.run(publication._run(args("finalize")))
    asyncio.run(publication._run(args("predeploy")))
    _check_guide_substitutions(args("predeploy"))
    _check_page_substitutions(args("predeploy"))


def _check_guide_substitutions(args: Namespace) -> None:
    from tools.compatibility import publication

    site = args.site
    guide = site / "guides/index.html"
    original = guide.read_bytes()
    guide.write_bytes((site / "guides/install/index.html").read_bytes())
    with pytest.raises(publication.PublicationError, match="differs from the prepared stage"):
        asyncio.run(publication._run(args))
    guide.write_bytes(original)
    extra = site / "guides/stale.js"
    extra.write_text("unexpected")
    with pytest.raises(publication.PublicationError, match="missing or unexpected"):
        asyncio.run(publication._run(args))
    extra.unlink()
    asyncio.run(publication._run(args))


def _check_page_substitutions(args: Namespace) -> None:
    from tools.compatibility import publication

    site, stage = args.site, args.stage
    root_page = site / "index.html"
    matrix_page = site / "compatibility/index.html"
    home = (stage / "home.html").read_bytes()
    matrix = (stage / "index.html").read_bytes()
    assert root_page.read_bytes() == home
    assert matrix_page.read_bytes() == matrix
    stale = home.replace(b"b" * 40, b"a" * 40)
    wrong_base = home.replace(b"/codex-session-gc/compatibility/", b"/compatibility/")
    for replacement in (matrix, stale, wrong_base):
        assert replacement != home
        root_page.write_bytes(replacement)
        with pytest.raises(publication.PublicationError, match="differs from the prepared stage"):
            asyncio.run(publication._run(args))
    root_page.unlink()
    with pytest.raises(publication.PublicationError, match="missing or unexpected"):
        asyncio.run(publication._run(args))
    root_page.write_bytes(home)
    matrix_page.write_bytes(home)
    with pytest.raises(publication.PublicationError, match="differs from the prepared stage"):
        asyncio.run(publication._run(args))
    matrix_page.write_bytes(matrix)
    asyncio.run(publication._run(args))
    (site / "compatibility" / "unexpected.txt").write_text("not reviewed")
    with pytest.raises(publication.PublicationError, match="missing or unexpected"):
        asyncio.run(publication._run(args))


def test_only_latest_manifest_can_supply_badge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    old, previous, execution = _candidate(old_dir, monkeypatch)
    latest, current, _ = _candidate(tmp_path, monkeypatch, "d")
    document, raw = _catalog_fixture(previous, execution)
    catalog = parse_catalog(json.dumps(document).encode())
    with old.lease, latest.lease:
        badge, page, home = render_views(
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            (prove_assembly(old), prove_assembly(latest)),
            latest,
            "b" * 40,
        )
    assert json.loads(badge)["message"] == "—"
    first, second = page.decode().split(f'<section class="build" id="{previous}">')
    assert first.index(current) < first.index("Unassessed build")
    assert "Codex 0.177.1" not in first
    assert second.index(previous) < second.index("Codex 0.177.1")
    assert "Supported within scope" in second
    assert "support check" not in second
    assert b"No supported stable Codex version" in home
    assert b"0.177.1" not in home
    assert current.encode() in home
    assert previous.encode() not in home


def _add_target(
    document: dict[str, Any],
    raw: bytes,
    records: dict[str, bytes],
    version: str,
    *,
    repository: str = "openai/codex",
    reason: str | None = None,
) -> None:
    decisions = document["consumers"][0]["decisions"]
    decision = deepcopy(decisions[0])
    target = decision["target"]
    target["repository"] = repository
    target["source"] = {"commit": "e" * 40, "ref": f"refs/tags/rust-v{version}"}
    record = json.loads(raw)
    record["target"].update(target)
    content = json.dumps(record).encode()
    digest = hashlib.sha256(content).hexdigest()
    records[digest] = content
    decision["record_sha256"] = digest
    if reason:
        decision.update(state="withdrawn", reason=reason)
    document["records"].append({"sha256": digest, "size": len(content)})
    decisions.append(decision)


def test_exact_targets_and_escaped_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, raw = _catalog_fixture(manifest, execution)
    records = {hashlib.sha256(raw).hexdigest(): raw}
    scope = "x" * 1024 + "<script>"
    document["consumers"][0]["decisions"][0]["qualification"]["scope"] = scope
    _add_target(document, raw, records, "0.177.9")
    _add_target(document, raw, records, "0.177.10")
    _add_target(document, raw, records, "0.177.11", reason='Invalid <target> & "ref"')
    _add_target(document, raw, records, "0.177.12", repository="example/project")
    _add_target(document, raw, records, "0.177.13-rc.1")
    catalog = parse_catalog(json.dumps(document).encode())
    publisher = "b" * 40
    with assembly.lease:
        badge, page, home = render_views(
            catalog, records, (prove_assembly(assembly),), assembly, publisher
        )
    assert json.loads(badge)["message"] == "0.177.10"
    assert b"Highest supported Codex 0.177.10" in home
    assert b"0.177.11" not in home
    view = page.decode()
    assert view.index("Codex 0.177.10") < view.index("Codex 0.177.9") < view.index("Codex 0.177.11")
    assert "support check --codex-version 0.177.10" in view
    assert "Codex 0.177.12" not in view
    assert "https://github.com/example/project" not in view
    assert "Unlisted targets are unassessed" in view
    assert "Codex 0.177.2" not in view
    assert "x" * 1024 + "&lt;script&gt;" in view
    assert "Invalid &lt;target&gt; &amp; &quot;ref&quot;" in view
    assert "<script" not in view
    assert "Related operations must be closed." in view
    for digest in records:
        assert f"/blob/{publisher}/compatibility/records/{digest}.json" in view


@pytest.mark.parametrize("withdrawn", [False, True])
def test_same_ref_distinguishes_source_before_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, withdrawn: bool
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, raw = _catalog_fixture(manifest, execution)
    if withdrawn:
        document["consumers"][0]["decisions"][0].update(state="withdrawn", reason="Old build")
    records = {hashlib.sha256(raw).hexdigest(): raw}
    _add_target(document, raw, records, "0.177.1", reason="Other build")
    catalog = parse_catalog(json.dumps(document).encode())
    with assembly.lease:
        badge, page, home = render_views(
            catalog, records, (prove_assembly(assembly),), assembly, "b" * 40
        )
    assert json.loads(badge)["message"] == ("—" if withdrawn else "0.177.1")
    assert (b"Highest supported Codex 0.177.1" in home) is not withdrawn
    _, first, second = page.decode().split('<section class="decision">')
    assert first.index("a" * 40) < first.index(
        "Withdrawn" if withdrawn else "Supported within scope"
    )
    assert second.index("e" * 40) < second.index("Withdrawn") < second.index("Other build")
    assert "support check" not in second


def test_matching_build_without_decisions_has_no_recommendation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, _ = _catalog_fixture(manifest, execution)
    document["consumers"][0]["decisions"] = []
    document["records"] = []
    catalog = parse_catalog(json.dumps(document).encode())
    with assembly.lease:
        badge, page, home = render_views(
            catalog, {}, (prove_assembly(assembly),), assembly, "b" * 40
        )
    assert json.loads(badge)["message"] == "—"
    assert b"Unassessed build" in page
    assert b"No supported stable Codex version" in home
    assert b"support check" not in page
    assert b"Supported within scope" not in page


def test_catalog_only_sibling_requires_visible_manifest_before_support(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assembly, manifest, execution = _candidate(tmp_path, monkeypatch)
    document, raw = _catalog_fixture(manifest, execution)
    sibling = deepcopy(document["consumers"][0])
    sibling["manifest_sha256"] = "f" * 64
    sibling["decisions"][0]["qualification"]["scope"] = "Superseded build"
    document["consumers"].append(sibling)
    catalog = parse_catalog(json.dumps(document).encode())
    with assembly.lease:
        badge, page, home = render_views(
            catalog,
            {hashlib.sha256(raw).hexdigest(): raw},
            (prove_assembly(assembly),),
            assembly,
            "b" * 40,
        )
    view = page.decode()
    assert json.loads(badge)["message"] == "0.177.1"
    assert view.index("Multiple builds share") < view.index(f"<code>{manifest}</code>")
    assert view.index(f"<code>{manifest}</code>") < view.index("Supported within scope")
    assert "Superseded build" not in view
    assert home.index(manifest.encode()) < home.index(b"Highest supported Codex 0.177.1")

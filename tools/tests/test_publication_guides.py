# Copyright (c) 2026
# ruff: noqa: S101

"""Verify guide compilation and the independent deployment inventory."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from codex_session_gc import guidance
from tools.build_release import DOCUMENTS
from tools.compatibility.publication_documents import guide_paths, pack_guides, unpack_guides
from tools.compatibility.publication_guides import render_guides
from tools.compatibility.publication_page import REPO, ROOT
from tools.compatibility.publication_readback import BASE

_REVISION = "b" * 40


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """Create only the public inputs plus excluded synthetic canaries."""
    (tmp_path / "pyproject.toml").write_text(
        '[tool.hatch.build.targets.sdist]\nonly-include = ["README.md", "docs/index.md", '
        '"docs/first.md", "native/README.md"]\n'
    )
    (tmp_path / "docs").mkdir()
    (tmp_path / "native").mkdir()
    (tmp_path / "README.md").write_text("# Project\n\n## Release 0.5.0\n")
    (tmp_path / "native/README.md").write_text("# Native code\n\n[License](../LICENSE)")
    (tmp_path / "docs/index.md").write_text(
        "# Guides\n\n[Install](first.md#install-050) · [Build](../native/README.md)\n"
    )
    (tmp_path / "docs/first.md").write_text(
        "# First steps\n\n###### Install 0.5.0\n\n"
        "[Up](index.md) · [Old version](../README.md#release-050)\n\n"
        '```sh\necho "$APP" && cat < input\n```\n\n'
        "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
        "<script>alert(1)</script>\n\n[unsafe](javascript:alert(1))"
    )
    (tmp_path / "docs/unlisted.md").write_text("EXCLUDED-CANARY")
    (tmp_path / "docs/image.svg").write_text("EXCLUDED-CANARY")
    return tmp_path


def test_render_public_samples(checkout: Path) -> None:
    """Links and GFM tables work without executable content or script dependencies."""
    raw = render_guides(checkout, _REVISION)
    assert raw == render_guides(checkout, _REVISION)
    assert b"EXCLUDED-CANARY" not in raw
    pages = unpack_guides(checkout, raw)
    assert set(pages) == {
        "guides/index.html",
        "guides/first/index.html",
        "guides/native/index.html",
    }
    index = pages["guides/index.html"].decode()
    assert f'href="{ROOT}guides/first/#install-050"' in index
    assert f'href="{ROOT}guides/native/"' in index
    article = pages["guides/first/index.html"].decode()
    assert '<h6 id="install-050">' in article
    assert f'href="{REPO}/blob/{_REVISION}/README.md#release-050"' in article
    assert "<table>" in article
    assert "echo &quot;$APP&quot; &amp;&amp; cat &lt; input" in article
    assert "<script" not in article
    assert 'href="javascript:' not in article
    guide = checkout / "docs/first.md"
    guide.write_text(guide.read_text() + "\n\nUpdated installation\n")
    updated = unpack_guides(checkout, render_guides(checkout, _REVISION))
    assert b"Updated installation" in updated["guides/first/index.html"]
    assert pages["guides/index.html"] == updated["guides/index.html"]


def test_guide_contents_use_emitted_heading_ids(checkout: Path) -> None:
    """Offer local H2 jumps with stable duplicate handling and escaped readable names."""
    (checkout / "docs/index.md").write_text(
        "# Guides\n\n## **Check** & `install`\n\n### Detail\n\n## Check & install\n"
    )
    pages = unpack_guides(checkout, render_guides(checkout, _REVISION))
    index = pages["guides/index.html"].decode()
    assert "<details><summary>On this page</summary>" in index
    for anchor in ("check--install", "check--install-1"):
        assert f'<h2 id="{anchor}">' in index
        assert f'<a href="#{anchor}">Check &amp; install</a>' in index
    assert 'href="#detail"' not in index
    assert "Guide index" not in index
    assert '<span aria-current="page">Guides</span>' in index
    assert f'href="{ROOT}guides/first/"' in index
    assert b"<details>" not in pages["guides/first/index.html"]


@pytest.mark.parametrize(
    "link",
    [
        "[Private](unlisted.md)",
        "[Outside](../../other.md)",
        "[Missing heading](first.md#absent)",
        "[Insecure](http://example.org/)",
        "[Remote](//example.org/)",
        "![Asset](image.svg)",
        "![Tracker](https://example.org/image.png)",
    ],
)
def test_bad_link_blocks_preparation(checkout: Path, link: str) -> None:
    """A broken route or undeclared asset prevents a new generation."""
    (checkout / "docs/index.md").write_text(f"# Guides\n\n{link}")
    with pytest.raises(ValueError, match=r"destination|assets"):
        render_guides(checkout, _REVISION)


@pytest.mark.parametrize("entry", ["docs", "docs/*.md", "docs/../other.md", "docs/native.md"])
def test_reject_invalid_inventory(checkout: Path, entry: str) -> None:
    """Broad source sets, traversal and colliding output names cannot be published."""
    config = checkout / "pyproject.toml"
    config.write_text(config.read_text().replace('"docs/first.md"', json.dumps(entry)))
    with pytest.raises(ValueError, match=r"collision|individual"):
        guide_paths(checkout)


@pytest.mark.parametrize("name", ["docs", "docs/first.md"])
def test_reject_redirected_source(checkout: Path, name: str) -> None:
    """A symlink cannot substitute a different tree or guide."""
    path = checkout / name
    target = path.rename(checkout / "other")
    path.symlink_to(target)
    with pytest.raises(ValueError, match=r"regular|symlink"):
        render_guides(checkout, _REVISION)


def test_output_members_are_not_chosen_by_download(checkout: Path) -> None:
    """Refuse missing, unexpected and compatibility-replacing outputs."""
    pages = json.loads(render_guides(checkout, _REVISION))
    for unexpected in ("index.html", "compatibility/current.json", "guides/search.json"):
        with pytest.raises(ValueError, match=r"inventory"):
            unpack_guides(checkout, pack_guides({**pages, unexpected: "unexpected"}))
    del pages["docs/index.md"]
    with pytest.raises(ValueError, match=r"inventory"):
        unpack_guides(checkout, pack_guides(pages))


def test_distribution_guides_resolve() -> None:
    """Exercise the exact public guide inventory, installer and task deep links."""
    root = Path(__file__).resolve().parents[2]
    raw = render_guides(root, _REVISION)
    pages = unpack_guides(root, raw)
    index = pages["guides/index.html"].decode()
    for slug in (
        "getting-started/#browse-and-select",
        "cleanup/#protect-a-history-with-keep",
        "cleanup/#read-a-project-ranking",
        "mcp/#explain-a-code",
        "mcp/#recover-a-lost-response",
        "recovery/#cleanup",
    ):
        assert f'href="{ROOT}guides/{slug}"' in index
    install = pages["guides/install/index.html"]
    assert b"&quot;$GH&quot; attestation verify &quot;$GC_INSTALLER&quot;" in install
    assert f'href="{ROOT}compatibility/"'.encode() in install
    assert f'href="{ROOT}guides/install/"'.encode() in install
    assert b'aria-current="page">Install' in install
    assert b'aria-current="location">Guides' not in install
    assert 'aria-current="page">Guides' in index
    assert b'aria-current="location">Guides' in pages["guides/cleanup/index.html"]
    assert b"auth status --hostname github.com" in install
    for source in ("SUPPORT.md", "CONTRIBUTING.md"):
        assert f'href="{REPO}/blob/main/{source}"' in index
    assert f'href="{REPO}/security/advisories/new"' in index
    assert {"SUPPORT.md", "CONTRIBUTING.md", "SECURITY.md"}.isdisjoint(guide_paths(root))
    assert b"<table>" in pages["guides/architecture/index.html"]
    assert b'id="replace-an-existing-050-installation"' in pages["guides/recovery/index.html"]


def test_guidance_references_resolve_in_release_and_published_guides() -> None:
    """Each shipped topic must point to the same distributed and rendered section."""
    root = Path(__file__).resolve().parents[2]
    paths = guide_paths(root)
    pages = unpack_guides(root, render_guides(root, _REVISION))
    site = urlsplit(BASE)
    assert guidance.all_topics()
    for topic in guidance.all_topics():
        source, _, section = topic.reference.partition("#")
        assert source in DOCUMENTS, topic.key
        target = paths[source]
        assert section, topic.reference
        assert any(
            f'<h{level} id="{section}">'.encode() in pages[target] for level in range(1, 7)
        ), topic.reference
        path = ROOT + target.removesuffix("index.html")
        assert topic.as_dict()["guide"] == f"{site.scheme}://{site.hostname}{path}#{section}"

# Copyright (c) 2026

"""Render the public distribution guides in the read-only preparation job."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from html import escape
from typing import TYPE_CHECKING

from markdown_it import MarkdownIt
from mdit_py_plugins.anchors import anchors_plugin

from codex_session_gc.artifacts.bundle import MANIFEST_MAX_BYTES
from tools.compatibility.publication_candidate import _directory, _read
from tools.compatibility.publication_documents import guide_paths, pack_guides
from tools.compatibility.publication_page import REPO, ROOT, page
from tools.compatibility.publication_readback import BASE

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_it.token import Token

_STYLE = """
.guide-layout { display: grid; gap: 2rem; grid-template-columns: minmax(0, 1fr) }
.guide-layout article { max-width: 74ch; min-width: 0 }
.guide-layout article > * + * { margin-block-start: 1em }
.guide-layout h2, .guide-layout h3 { margin-top: 1.75em; margin-bottom: .5em }
.guide-layout h2 { border-top: 1px solid var(--line); padding-top: 1em }
.guide-layout :target { background: var(--tint) }
.guide-layout :is(ul, ol) { padding-left: 1.4em }
.guide-layout li + li { margin-top: .55em }
.guide-layout li p { margin: .6em 0 }
.guide-layout code { font-size: .92em }
.guide-layout pre {
  background: var(--surface); border: 1px solid var(--line); border-radius: .6rem;
  white-space: pre-wrap; padding: 1em; line-height: 1.55; tab-size: 4;
}
.guide-layout table {
  border-collapse: collapse; width: 100%; font-size: clamp(.875rem, 4.4vw, .94rem);
  overflow-wrap: break-word;
}
.guide-layout table code { overflow-wrap: anywhere }
.guide-layout th { background: var(--tint) }
.guide-layout th, .guide-layout td {
  border: 1px solid var(--line); text-align: left; padding: clamp(.25rem, 1vw, .7rem);
  vertical-align: top;
}
.guide-links {
  display: flex; flex-wrap: wrap; justify-content: space-between; gap: .75rem;
  margin-bottom: 1.5rem; font-size: .95rem;
}
.guide-links summary { cursor: pointer; font-weight: 600 }
.guide-links details[open] { flex-basis: 100% }
.guide-links ol { margin-bottom: 0 }
.guide-nav {
  align-self: start; background: var(--surface); border: 1px solid var(--line);
  border-radius: .75rem; padding: .75rem;
}
.guide-nav :is(a, span) { display: block; padding: .5rem; border-radius: .35rem }
.guide-nav [aria-current] { background: var(--tint); font-weight: bold }
.guide-nav strong { display: block; padding: .5rem }
@media (min-width: 60rem) {
  .guide-links .jump-guides { display: none }
  .guide-layout { grid-template-columns: minmax(0, 1fr) 17rem }
}
"""


@dataclass(frozen=True, slots=True)
class _Document:
    url: str
    title: str
    anchors: set[str]
    tokens: list[Token]


def _document(md: MarkdownIt, root: Path, source: str, url: str) -> _Document:
    path = root / source
    _directory(path.parent)
    tokens = md.parse(_read(path, MANIFEST_MAX_BYTES).decode())
    headings = [token for token in tokens if token.type == "heading_open"]
    ids = {str(token.attrGet("id") or "") for token in headings}
    if (
        not headings
        or tokens[0].tag != "h1"
        or sum(t.tag == "h1" for t in headings) != 1
        or len(ids) != len(headings)
        or ids.intersection({"", "content", "topics"})
    ):
        msg = f"Expected an opening title and unique public anchors in {source}."
        raise ValueError(msg)
    return _Document(url, tokens[1].content, ids, tokens)


def _link(source: str, href: str, docs: dict[str, _Document], revision: str) -> str:
    if href == BASE:
        return f"{ROOT}compatibility/"
    if href.startswith("https://github.com/"):
        return href
    path, _, anchor = href.partition("#")
    target = posixpath.normpath(posixpath.join(posixpath.dirname(source), path)) if path else source
    if target in {"LICENSE", "NOTICE"} and not anchor:
        return f"{REPO}/blob/{revision}/{target}"
    if not href or target not in docs or (anchor and anchor not in docs[target].anchors):
        msg = f"Unresolved or unsafe guide destination in {source}: {href}"
        raise ValueError(msg)
    return (docs[target].url if path else "") + (f"#{anchor}" if anchor else "")


def _contents(tokens: list[Token]) -> str:
    links = []
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or token.tag != "h2":
            continue
        anchor = escape(str(token.attrGet("id")))
        label = "".join(
            child.content for child in tokens[index + 1].children or () if child.content
        )
        links.append(f'<li><a href="#{anchor}">{escape(label)}</a></li>')
    if not links:
        return ""
    return f"<details><summary>On this page</summary><ol>{''.join(links)}</ol></details>"


def _render(md: MarkdownIt, name: str, docs: dict[str, _Document], revision: str) -> str:
    doc = docs[name]
    for token in doc.tokens:
        for child in token.children or ():
            if child.type == "image":
                msg = f"Guide images require declared public assets in {name}."
                raise ValueError(msg)
            if child.type == "link_open":
                href = str(child.attrGet("href") or "")
                child.attrSet("href", _link(name, href, docs, revision))
    links = []
    for source, other in docs.items():
        if source == "README.md":
            continue
        title = escape(other.title)
        if source == name:
            links.append(f'<span aria-current="page">{title}</span>')
        else:
            links.append(f'<a href="{other.url}">{title}</a>')
    content = md.renderer.render(doc.tokens, md.options, {})
    body = f"""
<div class="guide-layout">
<div>
<nav class="guide-links" aria-label="Guide shortcuts">
{_contents(doc.tokens)}
<a class="jump-guides" href="#topics">All guides</a>
<a href="{REPO}/blob/{revision}/{name}">View Markdown</a>
</nav>
<article>{content}</article>
</div>
<nav id="topics" class="guide-nav" aria-label="All guides">
<strong>All guides</strong>{"".join(links)}
</nav>
</div>"""
    return page(doc.title, body, _STYLE, current_path=doc.url)


def render_guides(root: Path, revision: str) -> bytes:
    """Resolve every local Markdown link before handing HTML to the publisher."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        msg = "Expected a complete publisher commit for guide source links."
        raise ValueError(msg)
    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    md.use(anchors_plugin, max_level=6)
    paths = guide_paths(root)
    docs = {
        source: _document(md, root, source, ROOT + output.removesuffix("index.html"))
        for source, output in paths.items()
    }
    docs["README.md"] = _document(md, root, "README.md", f"{REPO}/blob/{revision}/README.md")
    return pack_guides({source: _render(md, source, docs, revision) for source in paths})

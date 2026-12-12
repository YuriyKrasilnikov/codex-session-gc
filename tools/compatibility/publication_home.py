# Copyright (c) 2026

"""Project introduction for the same verified release shown in the matrix."""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from tools.compatibility.publication_page import REPO, ROOT, page

if TYPE_CHECKING:
    from tools.compatibility.publication_matrix import Summary

_STYLE = """
.intro, .paths { display: grid; gap: 2rem }
.intro { align-items: center }
.intro h1 { font-size: clamp(2rem, 4.3vw, 3.25rem); line-height: 1.09; text-wrap: balance }
.intro p { margin-top: 1rem; color: var(--muted) }
.intro .lead { font-size: 1.125rem; color: var(--ink); max-width: 47ch }
.actions { display: flex; flex-wrap: wrap; gap: .75rem; margin: 1.5rem 0 }
.actions a {
  padding: .75rem 1rem; font-weight: 650; border: 1px solid var(--accent);
  border-radius: .5rem; text-decoration: none;
}
.actions a:hover { text-decoration: underline }
.actions .start { background: var(--accent); color: var(--surface) }
.sample {
  background: #102939; color: #eff7ff; border-radius: 1rem; margin: 0;
  border: 1px solid #385060; padding: clamp(1rem, 2.35vw, 1.75rem);
}
.sample figcaption { display: flex; justify-content: space-between; gap: .5rem; flex-wrap: wrap }
.sample small { color: #bdd3df; font-size: .875rem }
.sample pre {
  white-space: pre-wrap; font: .875rem/1.75 var(--mono);
  border-block: 1px solid #395569; margin: 1.25rem 0; padding: 1.25rem 0;
}
.sample b { color: #78ebce; white-space: normal }
.distribution {
  height: .625rem; margin: .65rem 0; border-radius: 1rem;
  background: linear-gradient(to right, #78ebce 75%, #adbfff 75%);
}
.sample ul { display: flex; flex-wrap: wrap; gap: .25rem 1rem; list-style: none; padding: 0;
  margin: 0; font-size: .9375rem }
.sample li:first-child { color: #78ebce }
.sample li:last-child { color: #c4cfff }
.intro .pair { display: flex; flex-wrap: wrap; gap: .5rem 1.5rem;
  font-weight: 650; font-size: 1.125rem }
.intro .pair + p { margin-top: .35rem }
.choices { border-top: 1px solid var(--line); margin-top: 2.5rem; padding-top: 2rem }
.choices > p { color: var(--muted); margin: .75rem 0 }
.paths h3 { font-size: 1.2rem }
.paths { margin-top: 1.5rem }
.paths p { margin: .6rem 0; color: var(--muted) }
.resources {
  display: flex; gap: 1rem 1.5rem; flex-wrap: wrap; padding-top: 1.5rem; margin-top: 2rem;
  border-top: 1px solid var(--line);
}
@media (min-width: 57rem) {
  .intro { grid-template-columns: 1fr 1fr }
  .paths { grid-template-columns: repeat(3, 1fr) }
}
"""


def render_home(summary: Summary, publisher_source: str) -> bytes:
    """Render a static first review with a text excerpt from a synthetic storage scan."""
    version = escape(summary.gc)
    build = (
        "<span>Multiple builds share this version. Match your manifest SHA-256 "
        f"before using this result.<br><code>{escape(summary.manifest)}</code></span>"
        if summary.shared_version
        else ""
    )
    status = (
        "No supported stable Codex version"
        if summary.codex == "—"
        else f"Highest supported Codex {escape(summary.codex)}"
    )
    body = f"""
<div class="intro">
<div>
<h1>See where Codex sessions use disk space</h1>
<p class="lead">Rank projects by size, protect conversations with <strong>Keep</strong>
and preview exactly which stopped histories you could remove.</p>
<p class="pair">
<a href="{REPO}/releases/tag/v{version}">GC {version}</a>{build}
<a href="{ROOT}compatibility/#latest">{status}</a>
</p>
<p>Ubuntu 26.04 LTS · x86_64 · glibc 2.43</p>
<div class="actions">
<a class="start" href="{ROOT}guides/install/">Verify and install</a>
<a href="{ROOT}compatibility/">Check compatibility</a>
</div>
<a href="{ROOT}guides/getting-started/">Start a read-only review</a>
<p>Lost a cleanup reply? Keep the original receipt.
<a href="{ROOT}guides/recovery/#cleanup">Recover without retrying</a>.</p>
</div>
<figure class="sample">
<figcaption><strong>Storage report</strong><small>Synthetic example · excerpt</small></figcaption>
<pre><code><b>$ codex-session-gc storage --home /demo/codex</b>

Allocated 2,416,640 bytes (0 unknown objects)
Logical 2,400,000 bytes (0 unknown objects)</code></pre>
<strong>Logical bytes by folder</strong>
<div class="distribution" aria-hidden="true"></div>
<ul><li>sessions · 75%</li><li>archived_sessions · 25%</li></ul>
</figure>
</div>
<section class="choices">
<h2>Choose how to review</h2>
<p>Check your exact build and Codex version locally. A published assessment cannot
confirm your saved selection or authorize cleanup.</p>
<div class="paths">
<div><h3>Terminal interface</h3>
<p>Open Storage, compare projects and preview a selection. Stop at Preview to leave
histories in place.</p>
<a href="{ROOT}guides/getting-started/#browse-and-select">Browse and select histories</a></div>
<div><h3>Command line</h3>
<p>Use <code>storage</code> to compare allocated space with file sizes.
These totals include data that cleanup may retain.</p>
<a href="{ROOT}guides/getting-started/#preview-with-the-cli">Preview with the CLI</a></div>
<div><h3>MCP client</h3>
<p>Connect a client in read-only mode to inspect projects and review the scope of
a proposed cleanup.</p>
<a href="{ROOT}guides/mcp/">Set up MCP</a></div>
</div>
</section>
<nav aria-label="Resources" class="resources">
<a href="{ROOT}guides/">Documentation</a>
<a href="{REPO}/releases">All releases</a>
<a href="{REPO}/blob/main/SUPPORT.md">Get help</a>
<a href="{REPO}/blob/main/CONTRIBUTING.md">Contribute</a>
<a href="{REPO}/tree/{escape(publisher_source)}">Source repository at publication</a>
</nav>
"""
    return page("Review Codex session storage", body, _STYLE, current_path=ROOT).encode()

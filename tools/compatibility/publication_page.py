# Copyright (c) 2026

"""Shared, self-contained HTML for public project pages."""

from html import escape

REPO = "https://github.com/YuriyKrasilnikov/codex-session-gc"
ROOT = "/codex-session-gc/"

_STYLE = """
:root {
  color-scheme: light dark;
  --bg: #f5f8fa; --surface: #fff; --ink: #112739; --muted: #455e70;
  --line: #cad9df; --accent: #00675f; --tint: #dcf5ee;
  --mono: ui-monospace, "SFMono-Regular", Consolas, "Liberation Mono", monospace;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0c1721; --surface: #13232f; --ink: #eff6f9; --muted: #b2c7d4;
    --line: #385060; --accent: #78ebce; --tint: #123c39;
  }
}
* { box-sizing: border-box }
body {
  margin: 0; background: var(--bg); color: var(--ink); overflow-wrap: anywhere;
  font: 1rem/1.55 system-ui, sans-serif;
}
main, .site-nav { width: min(68rem, 92%); margin: auto }
main { padding: clamp(1.5rem, 4vw, 3.5rem) 0 }
h1, h2, h3, p { margin: 0 }
h1, h2, h3 { line-height: 1.2; letter-spacing: -.025em }
h1 { font-size: clamp(1.85rem, 4vw, 2.8rem) }
code { font-family: var(--mono) }
a, summary { color: var(--accent); text-underline-offset: .2em }
a:hover, summary:hover { text-decoration: underline; text-decoration-thickness: 2px }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 3px }
:target { scroll-margin-top: 1rem }
.skip { position: absolute; left: 1rem; top: -10rem; padding: .6rem; background: var(--surface) }
.skip:focus { top: .5rem }
.site-header { background: var(--surface); border-bottom: 1px solid var(--line) }
.site-nav {
  display: flex; align-items: center; flex-wrap: wrap; gap: .25rem clamp(.8rem, 3vw, 2rem);
  padding: .85rem 0; font-size: .9375rem; font-weight: 600;
}
.site-nav a { text-decoration: none; color: var(--ink); padding: .45rem 0 }
.site-nav a:hover, .site-nav [aria-current] { color: var(--accent); text-decoration: underline }
.site-nav .brand { margin-right: auto; font: bold 1.1rem var(--mono); letter-spacing: -.04em }
.brand span {
  background: var(--accent); color: var(--surface); padding: .3rem; border-radius: .4rem }
@media (max-width: 39rem) { .brand { flex-basis: 100% } }
"""


def page(title: str, body: str, styles: str, *, home: bool = False) -> str:
    """Frame pre-rendered content with navigation valid at both publication paths."""
    current = ' aria-current="page"'
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · codex-session-gc</title>
<style>{_STYLE}{styles}</style>
</head><body>
<a class="skip" href="#content">Skip to content</a>
<header class="site-header">
<nav class="site-nav" aria-label="Project">
<a class="brand" href="{ROOT}"{current if home else ""}>
<span aria-hidden="true">&gt;_</span> codex-session-gc</a>
<a href="{REPO}#download-and-install">Install</a>
<a href="{ROOT}compatibility/"{"" if home else current}>Compatibility</a>
<a href="{REPO}#readme">README</a>
</nav></header>
<main id="content">{body}</main>
</body></html>
"""

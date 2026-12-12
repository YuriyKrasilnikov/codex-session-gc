# Copyright (c) 2026

"""Present exact release matches without requiring JavaScript or a wide table."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from html import escape
from typing import TYPE_CHECKING

from codex_session_gc.compatibility.catalog import DecisionState, LookupState, resolve_version
from tools.compatibility.publication_page import REPO, ROOT, page

if TYPE_CHECKING:
    from codex_session_gc.compatibility.catalog import Catalog, CatalogDecision
    from codex_session_gc.compatibility.record import SupportRecord
    from codex_session_gc.installation.discovery import Release


@dataclass(frozen=True, slots=True)
class Build:
    """An individual verified release and only its own decisions."""

    release: Release
    manifest: str
    decisions: tuple[CatalogDecision, ...]
    catalog_client_version: int | None
    shared_version: bool


@dataclass(frozen=True, slots=True)
class Summary:
    """The stable release and the version displayed on its badge."""

    gc: str
    codex: str
    manifest: str
    shared_version: bool
    catalog_client_version: int | None = None


def _producer_version(decision: CatalogDecision) -> tuple[int, ...]:
    if decision.target.repository != "openai/codex":
        return ()
    match = re.fullmatch(
        r"refs/tags/rust-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)",
        decision.target.source.ref,
    )
    return tuple(map(int, match.groups())) if match else ()


def _decision_order(item: CatalogDecision) -> tuple[bool, tuple[int, ...]]:
    version = _producer_version(item)
    return bool(version) and item.state is DecisionState.SUPPORTED, version


def summarize(latest: Build, catalog: Catalog) -> Summary:
    """Use only exact, supported stable targets of the selected assembly."""
    versions = (
        _producer_version(item)
        for item in latest.decisions
        if item.state is DecisionState.SUPPORTED
    )
    target = ".".join(map(str, max(versions, default=()))) or "—"
    if (
        target != "—"
        and resolve_version(catalog, latest.manifest, target).state is not LookupState.SUPPORTED
    ):
        target = "—"
    version = latest.release.version
    return Summary(
        version,
        target,
        latest.manifest,
        latest.shared_version,
        latest.catalog_client_version,
    )


_STYLE = """
.intro { margin: .75rem 0 1.5rem; max-width: 74ch; color: var(--muted) }
.build {
  background: var(--surface); margin: 1.25rem 0; border: 1px solid var(--line);
  border-radius: 1rem; padding: 0 clamp(.95rem, 3vw, 2rem);
}
.build:target { border-color: var(--accent) }
.build-head, .decision { padding: 1.25rem 0 }
.build-head, .jump { display: flex; gap: .8rem 1.5rem; align-items: center; flex-wrap: wrap }
.build-head h2 { font-size: 1.55rem; min-width: 24% }
.build-head details { margin-left: auto }
.build-head details[open] { width: 100% }
.eyebrow {
  display: block; font-size: .78rem; letter-spacing: .09em; text-transform: uppercase;
  font-weight: 700; color: var(--accent); margin-bottom: .35rem;
}
.command {
  display: block; user-select: all; padding: .75rem; border-radius: .45rem;
  background: var(--bg); color: var(--ink); margin: .4rem 0;
}
.decision {
  border-top: 1px solid var(--line); display: grid;
  gap: 1rem; grid-template-columns: minmax(0, 1fr) minmax(0, 3fr);
}
.decision h3 { font-size: 1.2rem }
.state {
  display: inline-block; max-width: 100%; margin-top: .6rem; padding: .22rem .65rem;
  color: var(--accent); background: var(--tint); font-size: .9rem;
  font-weight: 650; border-radius: .45rem;
}
.withdrawn { color: #9b3510; background: #ffeadc }
@media (prefers-color-scheme: dark) { .withdrawn { color: #ffbf94; background: #522919 } }
.scope { max-width: 74ch }
.scope p + p, .scope li + li { margin-top: .6rem }
.scope strong { display: block; color: var(--muted); font-size: .9rem }
.scope ul { padding-left: 1.2rem }
summary { cursor: pointer; padding: .5rem 0; font-weight: 600 }
details[open] summary { margin-bottom: .5rem }
dl { margin: 0; padding: .85rem; border-radius: .5rem; background: var(--bg) }
dt { font-weight: 600; color: var(--muted); font-size: .9rem }
dd { margin: 0; font: .95rem/1.55 var(--mono) }
dd + dt { margin-top: .6rem }
.identify { width: 100% }
.other { border-top: 1px solid var(--line); padding: 1rem 0; color: var(--muted) }
.jump { font-size: .95rem }
@media (max-width: 50rem) {
  .decision { grid-template-columns: minmax(0, 1fr) }
  .build-head { align-items: flex-start; flex-direction: column }
  .build-head details { margin-left: 0 }
}
"""


def _evidence(item: CatalogDecision, publisher: str) -> str:
    source = item.target.source
    record = item.record_sha256
    record_url = f"{REPO}/blob/{publisher}/compatibility/records/{record}.json"
    repository = escape(item.target.repository)
    commit = source.commit
    if item.target.repository == "openai/codex":
        commit = f'<a href="https://github.com/openai/codex/tree/{commit}">{commit}</a>'
    return f"""<details><summary>Source and assessment record</summary>
<dl><dt>Producer</dt><dd>{repository} · {escape(source.ref)}</dd>
<dt>Producer commit</dt><dd>{commit}</dd>
<dt>Record SHA-256</dt><dd><a href="{record_url}">{record}</a></dd>
<dt>Qualification report SHA-256</dt><dd>{item.qualification.report_sha256}</dd>
</dl></details>"""


def _decision(
    item: CatalogDecision,
    publisher: str,
    record: SupportRecord,
    *,
    shared_ref: bool,
    latest: Summary | None,
) -> str:
    version = _producer_version(item)
    target = (
        "Codex " + ".".join(map(str, version))
        if version
        else escape(f"{item.target.repository} · {item.target.source.ref}")
    )
    if shared_ref:
        target += f"<br>Commit <code>{item.target.source.commit}</code>"
    if item.state is DecisionState.SUPPORTED:
        state = '<span class="state">Supported within scope</span>'
        action = "Check that your installation and work meet these conditions before previewing."
        if latest and version and latest.codex == ".".join(map(str, version)):
            target = '<span class="eyebrow">Highest supported stable version</span>' + target
            if latest.catalog_client_version == 1:
                action = (
                    '<code class="command">codex-session-gc support check '
                    f"--codex-version {latest.codex}</code>"
                    "This contacts the signed catalog channel and saves an observation. "
                    "Your selected assessment stays unchanged."
                )
        reason = ""
    else:
        state = '<span class="state withdrawn">Withdrawn</span>'
        action = "Stop cleanup for this target. Check for an updated assessment."
        reason = f"<p><strong>Reason</strong> {escape(item.reason or '')}</p>"
    conditions = "".join(f"<li>{escape(c.description)}</li>" for c in record.conditions)
    terms = (
        f"<details><summary>Assessment conditions</summary><ul>{conditions}</ul></details>"
        if conditions
        else ""
    )
    return f"""<section class="decision">
<div><h3>{target}</h3>{state}</div>
<div class="scope">{reason}
<p><strong>Scope</strong> {escape(item.qualification.scope)}</p>
<p><strong>Next step</strong> {action}</p>
{terms}{_evidence(item, publisher)}</div></section>"""


def _build(
    build: Build,
    publisher: str,
    latest: Summary,
    assessments: dict[str, SupportRecord],
) -> str:
    current = build.manifest == latest.manifest
    identifier = "latest" if current else build.manifest
    release = build.release
    label = '<span class="eyebrow">Latest stable release</span>' if current else ""
    peak = ""
    if current and latest.codex == "—":
        peak = "<p>Highest supported stable Codex — No supported stable version for this build.</p>"
    identity = (
        '<p class="identify">Multiple builds share this version. Match your manifest SHA-256 '
        f"before using this result.<br><code>{build.manifest}</code></p>"
        if build.shared_version
        else ""
    )
    details = f"""<details><summary>Build identity</summary>
<dl><dt>Manifest SHA-256</dt><dd>{build.manifest}</dd>
<dt>Release archive SHA-256</dt><dd>{release.artifact.sha256}</dd>
<dt>GC source</dt><dd>{escape(release.source.ref)} · {release.source.commit}</dd></dl></details>"""
    refs = Counter((d.target.repository, d.target.source.ref) for d in build.decisions)
    rows = "".join(
        _decision(
            item,
            publisher,
            assessments[item.record_sha256],
            latest=latest if current else None,
            shared_ref=refs[item.target.repository, item.target.source.ref] > 1,
        )
        for item in sorted(build.decisions, key=_decision_order, reverse=True)
    )
    if rows:
        other = (
            "<strong>Different Codex target?</strong> Unlisted targets are unassessed for "
            "this build, even one patch away. Wait for an exact assessment before cleanup."
        )
    else:
        other = (
            "<strong>Unassessed build.</strong> No assessment for this release. "
            "Wait for an exact assessment before cleanup."
        )
    return f"""<section class="build" id="{identifier}">
<div class="build-head"><h2>{label}GC {escape(release.version)}</h2>
{identity}{peak}{details}</div>
{rows}<p class="other">{other}</p></section>"""


def render_matrix(
    builds: list[Build],
    summary: Summary,
    publisher: str,
    revision: int,
    assessments: dict[str, SupportRecord],
) -> str:
    """Place the exact latest manifest first, independent of catalog ordering."""
    ordered = sorted(
        builds,
        key=lambda b: (
            b.manifest == summary.manifest,
            tuple(map(int, b.release.version.split("."))),
        ),
        reverse=True,
    )
    counts = Counter(b.release.version for b in builds)
    sections = "".join(_build(b, publisher, summary, assessments) for b in ordered)
    links = "".join(
        f'<a href="#{b.manifest}">GC {escape(b.release.version)}'
        + (f" · build {i}" if counts[b.release.version] > 1 else "")
        + "</a>"
        for i, b in enumerate(ordered[1:], start=2)
    )
    jump = (
        f'<nav class="jump" aria-label="Other builds">Other builds {links}</nav>' if links else ""
    )
    body = f"""<span class="eyebrow">Catalog revision {revision}</span>
<h1>Codex compatibility</h1>
<p class="intro">Match your GC build and exact Codex version. Your installation may use a
different record.
<a href="{ROOT}guides/compatibility/#read-only-compatibility-observations">
Check local compatibility</a>
and review your selection before authorizing cleanup.</p>
{jump}{sections}"""
    return page("Codex compatibility", body, _STYLE, current_path=f"{ROOT}compatibility/")

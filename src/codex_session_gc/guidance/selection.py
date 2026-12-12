# Copyright (c) 2026

"""Offline explanations for selection, retention and storage observations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.guidance.model import Topic
from codex_session_gc.planning.closed_work import ClosedWorkReason

if TYPE_CHECKING:
    from collections.abc import Iterable

_RETAINED = "docs/cleanup.md#why-a-history-stays"
_SELECTION = "docs/cleanup.md#browse-and-select"
_RANKING = "docs/cleanup.md#read-a-project-ranking"
_STORAGE = "docs/cleanup.md#inspect-disk-usage"
_PREVIEW = "docs/cleanup.md#cli-preview-and-cleanup"

_REASONS = (
    Topic(
        ClosedWorkReason.KEEP.value,
        "Keep protects this history",
        "The selected home has a Keep mark for this exact ID. It applies to manual and "
        "rule selections and can also protect ancestors and providers.",
        ("Check Keep status for the same home and ID. Leave the mark in place if unsure.",),
        "docs/cleanup.md#protect-a-history-with-keep",
    ),
    Topic(
        ClosedWorkReason.NOT_SELECTED.value,
        "Outside the requested IDs",
        "This history belongs to the work group but falls outside the exact selection.",
        ("Compare the requested IDs with the group members. Leave unrelated histories out.",),
        _SELECTION,
    ),
    Topic(
        ClosedWorkReason.BUSY_WORK.value,
        "A work member is loaded or active",
        "Even an idle but loaded member retains the whole work group. The witness identifies "
        "one such member.",
        ("Wait for the work to stop and all writers to release it before a fresh preview.",),
        _RETAINED,
    ),
    Topic(
        ClosedWorkReason.PROTECTED_ORIGIN.value,
        "History origin is unknown",
        "The observed metadata cannot establish the history's source classification.",
        ("Check the home and release compatibility. Leave the history in place while unsure.",),
        _RETAINED,
    ),
    Topic(
        ClosedWorkReason.ARCHIVE.value,
        "Archive state is unknown",
        "The archive state of the history or one of its owned files is unresolved.",
        ("Check storage diagnostics for this ID. Avoid inferring archive state from a path.",),
        _RETAINED,
    ),
    Topic(
        ClosedWorkReason.AGE.value,
        "Last activity is recent or unknown",
        "Activity must be known, even for exact IDs. With a cutoff it must fall strictly "
        "before that UTC instant. Equality falls outside the window.",
        ("Compare the recorded activity with the cutoff. Check inactivity separately.",),
        "docs/cleanup.md#choose-an-age-boundary",
    ),
    Topic(
        ClosedWorkReason.NO_HISTORY.value,
        "No owned history was identified",
        "The observation could not link an owned history file to this thread. "
        "This leaves its size and ownership unresolved.",
        ("Check thread and rollout identities and coverage in storage diagnostics.",),
        _STORAGE,
    ),
    Topic(
        ClosedWorkReason.DESCENDANT.value,
        "A retained child protects its parent",
        "Removing the parent would cascade to a retained spawn child.",
        ("Follow the witness ID to the child's retention reason. Check the chain to its end.",),
        _RETAINED,
    ),
    Topic(
        ClosedWorkReason.PROVIDER.value,
        "A surviving history needs this provider",
        "The witness depends on data in this history, possibly an earlier physical version. "
        "A logical fork alone does not establish this dependency.",
        ("Trace the provider rollout in storage diagnostics and preserve it for the consumer.",),
        _RETAINED,
    ),
    Topic(
        ClosedWorkReason.ATTACHED_THREAD.value,
        "An attachment retains its source",
        "The witness identifies an attached history. Selecting both IDs together still "
        "protects the source.",
        (
            "Review attachments separately. Each cleanup needs its own authorization.",
            "Check the attachment receipt before a fresh source preview. Stop if uncertain.",
        ),
        "docs/cleanup.md#clean-up-an-attachment-and-its-source",
    ),
    Topic(
        ClosedWorkReason.GUARDIAN_ASSOCIATION.value,
        "Guardian association is unresolved",
        "The selected Guardian lacks a verified historical parent association. "
        "This relationship is separate from spawn ownership.",
        ("Check the SQL and header evidence. Leave the Guardian in place if they disagree.",),
        _RETAINED,
    ),
)

_BY_REASON = {topic.key: topic for topic in _REASONS}


def retention_hints(reasons: Iterable[str]) -> list[str]:
    """Summarize known reasons in first-seen order, leaving witness rows to the caller."""
    seen: set[str] = set()
    lines = []
    for reason in reasons:
        if reason in _BY_REASON and reason not in seen:
            seen.add(reason)
            topic = _BY_REASON[reason]
            lines.append(f"{topic.title} · codex-session-gc explain {topic.key}")
    return lines


TOPICS: tuple[Topic, ...] = (
    *_REASONS,
    Topic(
        "storage_size",
        "Read preview byte estimates",
        "conditional_reclaim_bytes sums candidate file lengths. shared_retained_bytes sums "
        "bytes in distinct retained provider files that candidates use directly or indirectly. "
        "Neither value predicts free disk space.",
        ("Review candidate files and retained providers separately. Do not add these totals.",),
        _RANKING,
    ),
    Topic(
        "incomplete_size",
        "Distinguish a lower bound from zero",
        "A null stored_bytes or a + or >= marker means known_stored_bytes is a lower bound. "
        "Zero known bytes can hide missing data. An exact zero is a measured value.",
        ("Check incomplete counts, diagnostic coverage and missing files before comparing sizes.",),
        _RANKING,
    ),
    Topic(
        "empty_selection",
        "No histories selected",
        "Browsing matches or expanding a group alone selects no IDs. A preview with retained "
        "IDs and no deletion candidates is a different case.",
        ("Check filters and review exact IDs. For a preview, inspect errors and retained rows.",),
        _SELECTION,
    ),
    Topic(
        "hidden_selection",
        "Selected histories outside the filter",
        "Changing filters can hide selected IDs. Ordinary refresh preserves the selection, "
        "including IDs that no longer resolve. Invalid filters make visibility counts unavailable.",
        ("Open Review selection and check hidden and missing IDs before preview.",),
        _SELECTION,
    ),
    Topic(
        "selection",
        "Check per-history filters",
        "Filters must all match the same history. Exact cwd is case-sensitive. "
        "The minimum size uses known bytes. A maximum requires an exact size. "
        "The agents scope includes ordinary agents and Guardians.",
        (
            "Check each selected ID, including hidden rows.",
            "A contextual parent stays unselected unless explicitly chosen.",
        ),
        _SELECTION,
    ),
    Topic(
        "rules",
        "Review saved rule matches",
        "All predicates must hold. Agent status restricts matches to ordinary agents. "
        "Refreshing a prior evaluation narrows its IDs with the original cutoff.",
        (
            "Start a new evaluation for new matches.",
            "Review surviving IDs and any cutoff before separate authorization.",
        ),
        "docs/cleanup.md#saved-selection-rules",
    ),
    Topic(
        "work_groups",
        "Understand the full work group",
        "Group totals include the root and spawn descendants, even when only a child matches. "
        "Guardian associations and attachments do not add spawn children.",
        (
            "Compare matching IDs with the full group.",
            "A root request with a cutoff and no exact subset considers the whole group.",
        ),
        _RETAINED,
    ),
    Topic(
        "preview",
        "Read a conditional preview",
        "Requested IDs can differ from deletion candidates. A witness identifies a history "
        "behind a retention decision. Native checks can still narrow or refuse cleanup.",
        (
            "Check errors, roots, exact candidates, retained rows and files.",
            "Verify that work has stopped. A preview cannot authorize execution.",
        ),
        _PREVIEW,
    ),
    Topic(
        "project_summary",
        "Compare matching projects",
        "Each exact stored cwd ranks by descending known bytes for all matches or closed "
        "ordinary agents. Unknown totals with no known bytes come last. Ties favor complete "
        "totals, then ascending paths.",
        ("Check the rank and incomplete counts. Verify inactivity separately.",),
        _RANKING,
    ),
    Topic(
        "storage",
        "Read a storage observation",
        "Logical bytes measure file lengths. Allocated bytes measure filesystem space. "
        "The observation includes data outside the catalogue. A missing association means "
        "an observed filename ID lacked a matching SQL row.",
        ("Check filesystem and SQL coverage and observation times before comparing totals.",),
        _STORAGE,
    ),
    Topic(
        "confirmation",
        "Check the exact request before consent",
        "Textual and MCP bind confirmation to a reviewed request. A digest alone cannot "
        "express human consent. CLI apply proceeds without a second prompt.",
        (
            "Check the home, cutoff, roots, exact IDs and files. Stop on any mismatch.",
            "Resolve any uncertain prior attempt first.",
        ),
        _PREVIEW,
    ),
    Topic(
        "storage_diagnostics",
        "Trace a missing or shared history",
        "A thread ID identifies a history. A rollout ID identifies a physical version. "
        "Limited coverage or a truncated page can hide related observations.",
        (
            "Check coverage and remaining pages. Compare SQL ownership and provider links.",
            "Preserve files while dependencies remain unclear.",
        ),
        _STORAGE,
    ),
)

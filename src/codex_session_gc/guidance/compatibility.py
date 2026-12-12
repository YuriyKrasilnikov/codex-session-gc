# Copyright (c) 2026

"""Offline explanations for existing local checks and exact catalog decisions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from codex_session_gc.compatibility.catalog import LookupState
from codex_session_gc.compatibility.observation import RecordAvailability
from codex_session_gc.compatibility.record import BindingState, SupportStatus
from codex_session_gc.guidance.model import Topic

if TYPE_CHECKING:
    from codex_session_gc.diagnostics import DoctorReport

_LOCAL = "docs/compatibility.md#read-only-compatibility-observations"
_SELECT = "docs/compatibility.md#selecting-an-assessment"
_SAVED = "docs/compatibility.md#inspect-saved-status"
_REQUEST = "docs/compatibility.md#request-an-assessment"
_UPGRADE = "docs/recovery.md#upgrade-an-installed-release"

TOPICS = (
    Topic(
        "compatibility",
        "Check local compatibility",
        "Doctor checks individual artifacts and databases. A match cannot authorize cleanup.",
        (
            "Compare the actual producer, storage and helper with the assessment conditions.",
            "Check coverage separately. Doctor cannot establish the producer's effective home.",
        ),
        _LOCAL,
    ),
    Topic(
        "helper_unavailable",
        "Helper could not be checked",
        "The helper identity is unknown. A catalog lookup cannot verify a local executable.",
        (
            "Check the installed profile and pass the absolute helper path to doctor --helper.",
            "Check access and observation limits before repeating the local check.",
        ),
        _LOCAL,
    ),
    Topic(
        "helper_mismatch",
        "Helper failed the local check",
        "The supplied executable failed validation against the installed package.",
        (
            "Use the helper from the same verified release as the running package.",
            "Keep any older installation needed to read unresolved receipts.",
        ),
        "docs/compatibility.md#updating-an-installed-release",
    ),
    Topic(
        "doctor_mismatch",
        "Storage differs from the profile",
        "A database schema or migration differs from the installed execution contract.",
        (
            "Pause cleanup and check the selected home and release qualifications.",
            "Do not edit storage or substitute a profile to force a match.",
        ),
        _LOCAL,
    ),
    Topic(
        "missing_required",
        "Required state database missing",
        "Doctor could not find the authoritative state database under this home.",
        ("Check --home against the producer's storage location. Leave missing files absent.",),
        _LOCAL,
    ),
    Topic(
        "absent_optional",
        "Optional database absent",
        "This profile permits the database to be missing.",
        ("Leave it absent and check the remaining observations.",),
        _LOCAL,
    ),
    Topic(
        "doctor_unknown",
        "Local check incomplete",
        "Doctor could not establish a result for the reported item.",
        (
            "Check the reported path, access and read limits before repeating doctor.",
            "For an unreadable package profile, verify the installed release.",
        ),
        _LOCAL,
    ),
    Topic(
        "mcp_connection",
        "Verify the connected MCP server",
        "The configured command and the process serving an existing connection can differ.",
        (
            "Compare compatibility_status gc_version on that connection with the intended GC.",
            "If they differ, check the registration, reconnect and verify the response again.",
        ),
        "docs/mcp.md#verify-the-actual-connection",
    ),
    Topic(
        "read_only",
        "Read-only MCP access",
        "This mode omits Keep changes, cleanup application and reconciliation.",
        (
            "Inspect or preview work with the tools on this connection.",
            "For a lost response, use cleanup_status with the original operation UUID.",
        ),
        "docs/mcp.md#choose-access",
    ),
    Topic(
        "installation",
        "Upgrade an installation",
        "Selecting an assessment cannot replace the application, profile or native helper.",
        (
            "Keep the original installation and receipts while older operations are unresolved.",
            "Stage a verified matching bundle alongside it and check the new installation.",
        ),
        _UPGRADE,
    ),
    Topic(
        "first_client_upgrade_required",
        "Catalog client upgrade required",
        "The selected GC build needs a release with catalog support.",
        (
            "Check the side-by-side upgrade procedure and retain older receipt consumers.",
            "Check the exact Codex target again with the new installation.",
        ),
        _UPGRADE,
    ),
    Topic(
        "channel_unavailable",
        "Catalog check unavailable",
        "The check did not establish current support. Saved information can be stale.",
        (
            "Check the verifier, connectivity and reported error before another explicit check.",
            "Use support status offline to inspect the last observation.",
        ),
        _SELECT,
    ),
    Topic(
        "consumer_unassessed",
        "GC build unassessed",
        "The observed catalog has no entry for this exact GC distribution.",
        (
            "Verify the selected installation and manifest, even if version labels match.",
            "Request an assessment for the exact build if it is missing.",
        ),
        _REQUEST,
    ),
    Topic(
        "target_unassessed",
        "Codex target unassessed",
        "The catalog lists this GC build but has no decision for the exact Codex target.",
        (
            "Check the exact producer version and request an assessment if needed.",
            "Do not infer support or incompatibility from nearby versions.",
        ),
        _REQUEST,
    ),
    Topic(
        "ambiguous",
        "Codex version is ambiguous",
        "The version matches multiple withdrawn targets with no supported choice.",
        ("Check the exact source identity and request clarification before relying on a claim.",),
        _REQUEST,
    ),
    Topic(
        "withdrawn",
        "Assessment withdrawn",
        "The catalog withdrew the decision. A saved selection can still name that record.",
        (
            "Stop relying on the withdrawn assessment and read the withdrawal reason.",
            "Resetting to the bundle cannot reverse a withdrawal.",
        ),
        _SELECT,
    ),
    Topic(
        "superseded",
        "Assessment replaced",
        "The observed catalog points to a different record for this target.",
        ("Review the replacement digest and conditions before choosing whether to select it.",),
        _SELECT,
    ),
    Topic(
        "supported",
        "Support within scope",
        "The observed decision covers a specific build and target. It grants no cleanup authority.",
        ("Check the conditions, saved selection and local observations before review.",),
        _SELECT,
    ),
    Topic(
        "support_status",
        "Inspect saved support",
        "Saved verification describes an earlier observation. It cannot establish freshness.",
        ("Compare the selection, record digest, conditions and last channel observation.",),
        _SAVED,
    ),
    Topic(
        "channel_not_observed",
        "No channel observation",
        "No saved catalog decision is available here.",
        ("Check the managed installation before choosing an explicit online support check.",),
        _SELECT,
    ),
    Topic(
        "support_unknown",
        "Support operation outcome unknown",
        "The resulting local state needs verification.",
        ("Inspect support status for the same installation before making another change.",),
        _SAVED,
    ),
    Topic(
        "support_unavailable",
        "Support observation unavailable",
        "The installation or support evidence could not be checked.",
        (
            "Check the installation identity, saved selection and record availability.",
            "Do not assume a fallback to the bundled record.",
        ),
        _SAVED,
    ),
    Topic(
        "binding_mismatch",
        "Support identities differ",
        "An observed identity differs from the selected support record.",
        ("Review the mismatched fields and verify the selected record and local inputs.",),
        _LOCAL,
    ),
    Topic(
        "support_refused",
        "Support check or change refused",
        "An input, verification or local identity check failed.",
        (
            "Inspect the reported details and compare installation, profile and helper identities.",
            "A catalog update cannot fix a local mismatch.",
        ),
        _SELECT,
    ),
    Topic(
        "review_required",
        "Assessment needs review",
        "The record does not establish support within scope.",
        ("Check the claim and conditions for the exact build before relying on it.",),
        _SELECT,
    ),
)

LOOKUP_TOPICS = {
    LookupState.SUPPORTED: "supported",
    LookupState.WITHDRAWN: "withdrawn",
    LookupState.CONSUMER_UNASSESSED: "consumer_unassessed",
    LookupState.TARGET_UNASSESSED: "target_unassessed",
    LookupState.AMBIGUOUS: "ambiguous",
}
_OUTCOMES = {
    **{state.value: key for state, key in LOOKUP_TOPICS.items()},
    "supported_as_observed": "supported",
    "superseded": "superseded",
    "first_client_upgrade_required": "first_client_upgrade_required",
    "channel_unavailable": "channel_unavailable",
    "publication_pending": "channel_unavailable",
    "channel_not_observed": "channel_not_observed",
    "unavailable": "support_unavailable",
    "unknown": "support_unknown",
    "refused": "support_refused",
    "conflict": "support_unknown",
    "observed": "support_status",
    "bundled": "support_status",
    "selected": "support_status",
    "unchanged": "support_status",
}


def support_topic(outcome: str) -> str:
    """Translate an exact support outcome without interpreting free-form details."""
    return _OUTCOMES.get(outcome, "compatibility")


def doctor_topics(report: DoctorReport) -> tuple[str, ...]:
    """Prioritize problems over routine observations without reading any new state."""
    keys = list(report.artifact_topics)
    support = report.source_support
    if support.availability is RecordAvailability.UNKNOWN:
        keys.append("support_unavailable")
    if support.bindings is not None and support.bindings.state is BindingState.MISMATCH:
        keys.append("binding_mismatch")
    if support.record is not None:
        if support.record.status is SupportStatus.REQUIRES_EXECUTION_CHANGE:
            keys.append("installation")
        elif support.record.status in (SupportStatus.UNASSESSED, SupportStatus.REVIEW_REQUIRED):
            keys.append("review_required")
    if any(action.enabled and action.kind == "reconnect_mcp" for action in report.actions):
        keys.append("mcp_connection")
    keys.extend(
        support_topic(status)
        for channel in (report.channel, report.configured_channel)
        if channel is not None and isinstance(status := channel.get("status"), str)
    )
    routine = ("channel_not_observed", "supported", "absent_optional", "compatibility")
    problems = tuple(dict.fromkeys(key for key in keys if key not in routine))
    return problems or tuple(key for key in routine if key in keys)

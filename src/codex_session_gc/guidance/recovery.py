# Copyright (c) 2026

"""Recovery guidance for an existing cleanup attempt."""

from codex_session_gc.guidance.model import Topic

_CLEANUP = "docs/recovery.md#cleanup"
_OUTCOMES = "docs/recovery.md#interpreting-outcomes-and-changing-versions"

_RESULTS = (
    Topic(
        "cleanup_result",
        "Read a cleanup result",
        "The outcome describes the attempt. Recorded effects describe files and logical bytes, "
        "which do not measure reclaimed disk space.",
        (
            "Check each work root, the retained IDs and any refusal reasons.",
            (
                "Follow the reported recommended_action. If it is missing or unclear, keep the "
                "receipt and hold dependent changes. Do not retry an uncertain cleanup."
            ),
        ),
        _OUTCOMES,
    ),
    Topic(
        "unknown",
        "Cleanup outcome unknown",
        "Delivery, final state or helper shutdown may still be unresolved.",
        (
            "Keep the original receipt and hold dependent changes. Do not retry cleanup.",
            (
                "Check the original report for recommended_action. For a missing reply, see "
                "lost_response."
            ),
        ),
        _OUTCOMES,
    ),
    Topic(
        "partial",
        "Only part of the work completed",
        "Some work may have completed while other roots were skipped, refused or unresolved.",
        (
            "Keep the receipt and compare individual results. Do not repeat the batch.",
            "Hold changes that depend on uncertain results. Check recommended_action separately.",
        ),
        _OUTCOMES,
    ),
    Topic(
        "not_dispatched",
        "No recorded request for this unit",
        "At observation time the receipt showed no request for this unit. "
        "The original call may still be running.",
        (
            "Check whether the call has finished and review other units separately.",
            "Keep the original receipt. Do not start a replacement attempt.",
        ),
        _OUTCOMES,
    ),
    Topic(
        "lost_response",
        "Cleanup reply lost",
        "A timeout or cancellation can leave deletion uncertain.",
        (
            "Hold dependent changes and do not retry or create a replacement operation ID.",
            (
                "For CLI, keep the original absolute --receipt path. For the terminal UI, "
                "use the printed receipt path. Its filename UUID differs from the operation ID."
            ),
            "In either MCP mode, call cleanup_status with the original operation_id first.",
            (
                "If evidence is missing or unreadable, leave the outcome unknown. "
                "Keep the original installation and report."
            ),
        ),
        _CLEANUP,
    ),
    Topic(
        "stale_preview",
        "Preview no longer matches",
        "The selection or storage may have changed since review.",
        (
            (
                "Discard the old confirmation. If cleanup may have started, use lost_response "
                "and resolve the original attempt first."
            ),
            (
                "For unsubmitted work, preview again and review the exact IDs, retained histories "
                "and current storage before deciding whether to authorize cleanup."
            ),
        ),
        "docs/cleanup.md#cli-preview-and-cleanup",
    ),
)

_ACTIONS = (
    Topic(
        "reconcile",
        "Observe the saved attempt",
        "Reconciliation can append evidence. It never repeats deletion or starts skipped work.",
        (
            "Use the original installation and receipt to reconcile.",
            (
                "For CLI or terminal UI, use codex-session-gc reconcile --online --receipt PATH "
                "with the original absolute receipt path."
            ),
            (
                "In either MCP mode, check cleanup_status with the original operation_id first. "
                "Only cleanup-enabled MCP can run reconcile_cleanup with that same ID."
            ),
            "If the result stays uncertain, keep dependent changes on hold.",
        ),
        _CLEANUP,
    ),
    Topic(
        "inspect_receipt",
        "Check the original receipt",
        "Saved evidence may be incomplete, unreadable or unsupported.",
        (
            "Match the receipt to the original attempt. Leave it unchanged.",
            (
                "Check the original CLI --receipt or the terminal UI receipt path. "
                "In either MCP mode, use cleanup_status with the original operation_id."
            ),
            "Keep unresolved effects unknown and hold dependent changes.",
        ),
        "docs/recovery.md#when-evidence-is-missing",
    ),
    Topic(
        "original_consumer_required",
        "Find the installation that wrote the receipt",
        "The current installation cannot interpret all saved evidence.",
        (
            "Keep the receipt and verify the original installation before using it.",
            (
                "Do not convert the receipt or retry deletion. If the original installation "
                "cannot establish the outcome, keep dependent changes on hold."
            ),
        ),
        _OUTCOMES,
    ),
    Topic(
        "none",
        "No receipt action suggested",
        "The report recommends no further receipt action. Some work may still be incomplete.",
        (
            "Review individual results, skipped roots and retained IDs before proceeding.",
            "Do not retry uncertain work or treat this as permission for another cleanup.",
        ),
        _OUTCOMES,
    ),
)

TOPICS = _RESULTS + _ACTIONS


def result_key(action: object, outcome: object) -> str:
    """Use explicit receipt advice before descriptive outcome help."""
    for topic in _ACTIONS:
        if action == topic.key:
            return topic.key
    if outcome in ("unknown", "partial"):
        return str(outcome)
    return "cleanup_result"

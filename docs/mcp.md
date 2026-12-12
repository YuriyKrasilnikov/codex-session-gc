# Connect an MCP client

[Register](#register-the-installed-server) · [Verify](#verify-the-actual-connection) ·
[Inspect](#inspect-a-project) · [Explain](#explain-a-code) ·
[Review](#review-an-operation) · [Recover](#recover-a-lost-response)

## Choose access

Start the server with `--read-only` to inspect storage, preview an exact
selection or look up an existing operation. Check the client's tool list
after connecting.

| Available in both modes | Tools |
| --- | --- |
| Offline help | `explain` |
| Installation and marks | `compatibility_status`, `keep_status` |
| Projects and histories | `catalogue_summary`, `query_catalogue`, `session_details` |
| Storage | `storage_overview`, `storage_objects`, `storage_diagnostics`, `storage_diagnostic_subjects`, `storage_explain` |
| Rules and exact previews | `preview_policy`, `prepare_cleanup` |
| Saved attempts | `cleanup_status` |

Without `--read-only`, the server also exposes `keep_set`, `keep_clear`,
`apply_cleanup` and `reconcile_cleanup`. Use this default mode only when
the client should have those capabilities. Reconciliation can append
evidence. Keep changes can change which histories a future request removes.
Even in read-only mode, SQLite can take coordination locks and update sidecars.

## Metadata and AI clients

A response can include titles, paths, UUIDs, timestamps, sizes, relationships,
installation details and saved operation evidence. The client can send those
details to its model provider. Check the client's sharing policy **before**
connecting to a private home. Prefer a disposable home when testing. Redact
support examples and keep transcripts, raw receipts and credentials private.

## Register the installed server

Use the `mcp_argv` array from [activation](install.md#activate-the-release)
after the `--` separator, keeping each element as a single argument. This
example adds `--read-only` to those server arguments. Substitute the actual
paths and ID from your installation.

```sh
codex mcp add codex-session-gc -- /absolute/release/venv/bin/codex-session-gc \
  mcp --home /absolute/codex-home \
  --helper /absolute/release/codex-session-gc-native \
  --receipt-dir /absolute/receipt-directory \
  --support-install-dir /absolute/application-directory \
  --support-installation-id INSTALLATION_UUID --read-only
codex mcp get codex-session-gc --json
```

Keep the receipt directory outside the home. Before switching registrations,
save outstanding operation IDs and follow the
[upgrade procedure](recovery.md#upgrade-an-installed-release).
Reconnect after any change. Existing connections may still use the old process.

## Verify the actual connection

1. Compare the command returned by `codex mcp get` with the intended registration.
2. On the live connection, inspect `serverInfo.version` from initialization and
   call `compatibility_status` with `{}`. Compare `gc_version` and
   `runtime.mcp_response.value` with the expected package, home, helper and
   support scope. Check `instance_started_at` if a restart was expected.
   These are the server's own observations. A version match alone cannot
   establish binary provenance.
3. Check `runtime.support_selection.value`. The default call observes the
   configured selection. Compare `configured_source` with `effective_source`
   for this observation. An unmanaged server can use the bundle without a
   saved selection. Call with `{"source":"bundled"}` to compare the
   bundled assessment without resetting anything. For an explicit imported
   record, supply both [support digests](compatibility.md#selecting-an-assessment)
   in the fixed installation. A selected but unreadable record stays unavailable.
4. Confirm the tool list matches the intended mode. Stop if the server,
   scope or permissions differ from what you expected.

## Inspect a project

Call `catalogue_summary` with `{}` for stored bytes or
`{"rank":"closed_agent_bytes"}` for closed ordinary agents. Read the
[ranking and size limits](cleanup.md#read-a-project-ranking). Pass the
returned `snapshot_id` and one row's `project_key` to `query_catalogue`.
Keep the same history filters, leaving out `cwd` because the project key
already fixes the directory. Follow `next_offset` as `offset` for more matches.
A key belongs to that snapshot. After a refresh, start again with new keys.

Pick an `id` from `histories` and pass it as `thread_id` with the same
`snapshot_id` to `session_details`. Check the work context and
`keep_status`. A parent displayed for context is outside the selection
unless explicitly included. A storage snapshot ID cannot replace a catalogue ID.

### Investigate missing storage

Call `storage_overview`, then pass its `storage_snapshot_id` to
`storage_objects` with `association: "missing"`. To trace a dependency,
pass that snapshot ID to `storage_diagnostics` with `providers: true`.
Use the returned `diagnostic_id` with `storage_diagnostic_subjects`.
For an individual explanation, call `storage_explain` with that diagnostic
ID and the `subject_id` you want to inspect. Check the reported coverage
before concluding that no dependency exists.

## Explain a code

If `prepare_cleanup` retains a history, pass its `report.retained[].reason`
to `explain`. For `preview_policy`, use `retained[].reason` directly.
For example, if the reason is `retained_descendant`, call `explain` with

```json
{"topic":"retained_descendant"}
```

The tool description lists the exact topic keys. For a saved attempt,
use the `recommended_action` from `cleanup_status`, even when the outcome
is `unknown`. Use `lost_response` if a cleanup reply went missing or
`mcp_connection` for instructions on verifying the server.

Send only the topic key. The reply gives the same explanation and next
steps as the CLI, a section in the release archive (`reference`) and a
live guide link (`guide`). Looking up a topic opens neither reference,
reads no session or receipt and grants no permission. Use
[`storage_explain`](#investigate-missing-storage) for evidence about a
specific storage object.

## Review an operation

Call `prepare_cleanup` with values from the catalogue. For a dated subset,
include the same [UTC cutoff](cleanup.md#choose-an-age-boundary) in each review.
Omitting it requests the exact IDs without an age filter.

```json
{"snapshot_id":"SNAPSHOT_ID","thread_ids":["CHILD_UUID"],"cutoff":"2026-01-01T00:00:00Z"}
```

Inspect `report.deletions`, retained histories, errors and
`report.attachment_cleanup`. Follow the [two separate reviews](cleanup.md#clean-up-an-attachment-and-its-source)
for an attachment and its source. A [rule preview](cleanup.md#saved-selection-rules)
also needs a separate exact preparation.

**Stop here for read-only review.** The result has `can_apply_via_mcp=false`,
without an operation ID, confirmation or receipt. In cleanup mode, a missing
helper, errors or an empty candidate list can also prevent confirmation.

Only proceed after reviewing the current report and explicitly authorizing
the exact candidates. Save `confirmation.operation_id` privately first.
Pass just `operation_id` and `digest` from that confirmation, unchanged,
to `apply_cleanup` on the same server. A digest binds the server's saved
selection. It cannot establish consent. Check each unit in the returned result.

## Recover a lost response

Pass the original `operation_id` to `cleanup_status` with the original receipt
directory. Check `recommended_action` before considering reconciliation.
Only if it is `reconcile` and you have permission to append evidence,
call `reconcile_cleanup` with that ID on a cleanup-enabled connection.
Looking up `reconcile` with `explain` never performs that step.
**Never repeat deletion to test the result.** If the server is gone,
keep the receipt and use the
[original consumer](recovery.md#cleanup).

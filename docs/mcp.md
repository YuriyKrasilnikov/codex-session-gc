# Connect an MCP client

[Register](#register-the-installed-server) · [Verify](#verify-the-actual-connection) ·
[Inspect](#inspect-a-project) · [Explain](#explain-a-code) ·
[Review](#review-an-operation) · [Recover](#recover-a-lost-response)

For a project registry alone, use [resource tools](#resource-tools).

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

## Resource tools

After [creating a registry and a grant](getting-started.md#register-project-files),
configure a separate stdio launch with the operator's absolute executable and
database paths. No Codex home, session helper or MCP Tasks negotiation is
required.

```sh
/absolute/release/venv/bin/codex-session-gc resources mcp \
  --registry /absolute/atlas-state/resources.sqlite --actor builder
```

Call `resource_discover` with `{"data":{}}`. Check `rights`, `actions`,
`decisions`, `fields`, `source_quality` and `fact_kinds` before sending a
request. Only tools available at launch are listed. Each operation checks
the grant again. Reconnect after the operator changes a grant. The client
cannot initialize the registry or choose another launch identity through a
tool call. Session cleanup access supplies no resource rights. History
access and removal each require a separate grant.

Resource results can include project names, paths, session IDs, task labels
and decisions. Check where the client sends or logs them. Use a separate
observer grant when a client only needs review. Check `query_fields` and
`query_options` for available projections, filters and ordering. The
`fields` list describes registry lookups.

Every tool takes one `data` object. Its contents match the JSON supplied to
the corresponding CLI action. For example, call `resource_lookup` with
`{"data":{"group_id":"GROUP_ID","limit":10}}`.

| Right | Tools | Request fields in `data` |
| --- | --- | --- |
| Any current grant | `resource_discover` | Empty object |
| `observe` | `resource_scan` | Up to 100 `paths` or one `directory` with optional `limit` |
| `observe` | `resource_query` | Optional `filters`, `sort`, `direction`, `fields` or `group_by`, `limit`, `cursor` |
| `observe` | `resource_lookup` | Exactly one of `group_id`, `version_id`, `resource_id` |
| `observe` | `resource_events` | `version_id` |
| `observe` | `resource_due` | `before` as a timestamp with a time zone |
| `register` | `resource_register` | [Manifest fields](getting-started.md#register-project-files), optionally `session`, `participant` and `call` per item |
| `register` | `resource_complete` | `group_id`, `request_key` |
| Depends on decision | `resource_decide` | `request_key`, `decision`, `version_id` or supported `group_id`, plus fields below |

For queries, lookups, events and due reviews, optionally supply `limit` from 1 to 100. Repeat
the same query and limit with the returned `cursor` until it is null. Start
over if the cursor is no longer available. A lookup with `more` set shows a
partial relationship list. For all currently visible links call `resource_lookup`
with `version_id`, `relationships: true` and a page limit inside `data`.
Repeat with the returned cursor. Before returning, `resource_query` checks the
grant and visible registry in a final read snapshot. If that view differs from
the view used to build the result, it refuses with `Resource view changed.
Refresh and retry.` Start a new query without the old cursor. An independent
change outside the visible view does not invalidate the result. Intermediate
changes that leave the same final view may not be detected. A later change can
occur after the final check. A returned page does not authorize an
operation or establish current filesystem identity. Recheck before acting.
The events list describes changes and can omit an incoming relationship. A null `cycle` means the traversal stopped
before it could establish whether a cycle exists. It grants no permission
to remove a file.

### History, maintenance and cleanup

| Rights required together | Tools | Request fields in `data` |
| --- | --- | --- |
| `read_history`, `register` | `resource_history_import` | `session`, absolute `path`, optional `physical` and `decoded` byte limits |
| `read_history`, `register` | `resource_history_cancel` | `session` |
| `read_history`, `observe` | `resource_history_snapshot` | `session`, optional `after`, `ranges_after` and `limit` |
| `observe`, `administer` | `resource_maintenance_usage`, `resource_maintenance_preview`, `resource_maintenance_apply` | [Maintenance inputs](cleanup.md#registry-maintenance) |
| `observe` | `resource_plan` | `group_id` and optional `read_budget_bytes`, or `plan_id` for further pages |
| `observe`, `remove`, `finished_outputs` | `resource_confirm` | `plan_id`, `digest`, fresh `operation_id`, `confirm` set to true |
| `observe` | `resource_status` | Original `operation_id` |
| `observe`, `administer`, `finished_outputs` | `resource_reconcile` | `operation_id`, zero-based `index`, `version_id` |

History tools also require a [permitted session](getting-started.md#optional-history-evidence).
For plans and status, pass `next_offset` back as `offset` until null.
[Check the job and review all pages](cleanup.md#finished-build-outputs)
before confirmation. **Confirmation authorizes all eligible names.**
Save the operation ID before calling. If the connection drops, use
`resource_status` with that ID. No MCP Tasks extension is required.

### Project decisions

| Right | Decisions | Additional fields |
| --- | --- | --- |
| `register` | `annotate` | `purpose`, `tags` or both |
| `register` | `fact` | `kind`, `source` (`intent`, `tool_result`, `claim` or `observation`), optionally `occurred_at`, `session`, `participant`, `call` |
| `protect` | `review` | `review_at` with a time zone |
| `protect` | `keep`, `candidate`, `withdraw` | None |
| `protect` | `use`, `release` | `task` |
| `protect` | `depend`, `unlink`, `dispute` | `target` version ID |
| `protect` | `successor` | `target` version ID and `reproduction` reference |
| `administer` | `transfer` | Recipient `project` |
| `administer` | `accept`, `unkeep` | None |

Use a completed group instead of a version only for `annotate`, `review`,
`keep`, `unkeep`, `candidate` and `withdraw`. After a lost response, retry
the same action with the original request key and identical data.

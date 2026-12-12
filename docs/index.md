# User guides

- **First visit** · [Install a verified release](install.md) and [review a project](getting-started.md).
- **Lost a response?** · [Inspect the original attempt](recovery.md) before taking any further action.
- **Changing versions** · [Check compatibility](compatibility.md) and [upgrade alongside the previous installation](recovery.md#upgrade-an-installed-release).
- **Investigating an unexpected result** · [Read the cleanup contract](contract.md) or [trace how the parts fit together](architecture.md).

## Check support for a Codex version

To check the signed channel, substitute your exact Codex CLI version.

```sh
codex-session-gc support check --codex-version 0.177.1
codex-session-gc support status
```

The network check authenticates and saves a catalogue observation, leaving
your selected assessment unchanged. Offline status shows saved information,
including known withdrawals. Newer publications may exist. To select a verified
assessment or return to the bundled one, see
[update and reset](compatibility.md#selecting-an-assessment).

## Before cleanup

Choose stopped local work and wait for metadata and history
references to finish updating. Cleanup checks ownership, schema and retained
dependencies. Cached steering text, local image paths and search metadata may
remain in the derived turn metadata cache.

## Inspect disk usage

```sh
codex-session-gc storage --home /absolute/codex-home
codex-session-gc storage --home /absolute/codex-home --objects missing --json
codex-session-gc storage-diagnostics --home /absolute/codex-home --thread THREAD_UUID --providers --json
codex-session-gc catalogue summary --home /absolute/codex-home --rank closed_agent_bytes --json
```

Storage reports logical and filesystem-allocated bytes, including data outside
the session catalogue. Diagnostics explain observed missing objects and
relationships. `--providers` inspects bounded history headers for physical
dependencies. The catalogue summary ranks projects by `stored_bytes` by default
in both CLI and MCP. The example ranks observed closed ordinary agent bytes.
For the same ranking in MCP, pass `rank="closed_agent_bytes"` to
`catalogue_summary`. In the terminal interface, open **Storage** and choose
**Problems**. Inspecting storage leaves your selection
unchanged. Reported stored bytes are not a promise of reclaimed disk space.

## Terminal cleanup

[Review a project in the terminal](getting-started.md#browse-and-select).
To authorize deletion after preview, check the exact IDs and retention reasons
again, type `DELETE` and choose **Execute DELETE**. Native checks can still
refuse or narrow the selection.

Highlight a history and press `k` to set **Keep** or `u` to clear it. Keep
protects the exact history across manual and rule-based cleanup. Restart older
cleanup clients on a Keep-capable release before relying on the mark. See
[Keep commands and recovery](contract.md#protect-a-history-with-keep).

Attached histories may retain their source. Review and remove chosen attachments
with their own confirmation and receipt, then preview the source again. See
[attachment cleanup](contract.md#clean-up-an-attachment-and-its-source).
For repeatable selections, [save a cleanup rule](contract.md#saved-selection-rules).

## CLI preview and cleanup

The CLI can preview a stopped work root and an exact selected child. The example
uses no age filter. Replace both UUIDs with the IDs you reviewed.

```sh
codex-session-gc plan --online --home /absolute/codex-home \
  --closed-work PARENT_UUID --select-thread CHILD_UUID --json
```

Inspect the complete report, including candidates, retained dependencies and
errors. A preview is conditional and is not an executable saved plan. The
following command performs deletion after fresh checks. **CLI `apply` does not
ask for a second confirmation.** Run it only after authorizing the exact request.

```sh
codex-session-gc apply --online --home /absolute/codex-home \
  --closed-work PARENT_UUID --select-thread CHILD_UUID \
  --helper /absolute/release/codex-session-gc-native \
  --receipt /absolute/new-cleanup.sqlite --json
```

Use a new receipt outside the selected home. To select by age, add an explicit
UTC `--cutoff` to both commands. Without `--select-thread`, a cutoff is required
and the request considers the work's root and descendants subject to eligibility
and retention checks. The preview can differ from the eventual outcome. More
about selection, ownership and outcomes is in the [cleanup contract](contract.md).

## MCP

Activation prints an `mcp_argv` array with the installed server, home, helper,
receipt directory and installation context. Use those exact arguments when
registering the server with `codex mcp add`. Replace the paths and ID in this
example with the values from activation.

```sh
codex mcp add codex-session-gc -- /absolute/release/venv/bin/codex-session-gc \
  mcp --home /absolute/codex-home \
  --helper /absolute/release/codex-session-gc-native \
  --receipt-dir /absolute/receipt-directory \
  --support-install-dir /absolute/application-directory \
  --support-installation-id INSTALLATION_UUID
codex mcp get codex-session-gc --json
```

Reconnect the client after changing registration. A configuration read describes
the configured command, not the server already answering an existing connection.
Call `compatibility_status` on that connection to observe the responding server.

Use `query_catalogue`, `catalogue_summary` and `session_details` to inspect
histories. `storage_overview`, `storage_objects`, `storage_diagnostics`,
`storage_diagnostic_subjects` and `storage_explain` inspect storage. To clean up,
call `prepare_cleanup` with explicit thread IDs, review its conditional report,
and explicitly authorize `apply_cleanup` with the returned confirmation fields.
The digest binds the selection to its confirmation. Apply requires explicit consent.
Keep the operation UUID for status and recovery.

`keep_status` inspects marks, while `keep_set` and `keep_clear` change them in
cleanup-enabled mode. Add `--read-only` to the server arguments for observation
without MCP apply or reconciliation. See [observation and confirmation](contract.md#observation-and-confirmation).

## Metadata and AI clients

Reports can contain session titles, working directories, IDs, timestamps, sizes
and relationships. MCP sends these to its client, which may include them in
requests to its configured model provider. Read-only mode limits changes but can still
expose this metadata. Share only the minimum redacted diagnostic information
needed and do not publish raw receipts or conversation transcripts.

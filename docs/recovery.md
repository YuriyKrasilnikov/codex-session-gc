# Recovery receipts

**Lost a reply or cancelled cleanup? Keep the original receipt and operation
ID. Do not repeat deletion to discover the result.** Leave dependent changes
on hold while the result is uncertain.

| Symptom | Start here | Evidence to preserve |
| --- | --- | --- |
| Project file cleanup lost its reply | [Project resource attempts](#project-resource-attempts) | Registry, operation ID and control of the affected outputs |
| Session cleanup stopped responding | [Cleanup](#cleanup) | Receipt path, operation UUID, original installation and report |
| The launcher may have switched versions | [Installer activation](#installer-activation) | Installation UUID, application and bin directories, verified installer |
| A support check or update failed | [Compatibility update](#compatibility-update) | Installation UUID, selected record and verification context |
| A Keep response was lost | [Inspect marks](cleanup.md#protect-a-history-with-keep) | Selected home and exact history ID |

[Interpret outcomes](#interpreting-outcomes-and-changing-versions) ·
[Upgrade](#upgrade-an-installed-release) · [Historical 0.5.0 replacement](#replace-an-existing-050-installation)

## Cleanup

For offline help, run `codex-session-gc explain lost_response`. If you have
a cleanup report, use its `recommended_action` as the topic when it is
`inspect_receipt`, `original_consumer_required`, `reconcile` or `none`.
For example, `codex-session-gc explain reconcile` describes the operation
without running it. If the action is missing or unfamiliar, use
`codex-session-gc explain cleanup_result`. An `unknown` or `partial`
outcome alone cannot tell you which action applies.

Find the receipt for the original attempt.

- **CLI** — Use the absolute `--receipt` path from the original command.
- **Terminal interface** — Use the path printed after `Receipt:`. The filename
  is `cleanup-<UUID>.sqlite`. The interface generates this UUID separately
  from the operation ID.
- **MCP** — Call `cleanup_status` with the original `operation_id` first.
  This reads saved evidence in either mode. The receipt is
  `<operation_id>.sqlite` in the original receipt directory.

Check the [receipt locations](#upgrade-an-installed-release) if the path
is missing. If you cannot match the receipt or its evidence to the original
attempt, the outcome remains unknown. Do not guess a path or retry deletion.

If the server is unavailable or the delivery remains uncertain, run this
with the installation that created the receipt. Reconciliation can append
evidence. In cleanup-enabled MCP, use `reconcile_cleanup` with the same ID.

```console
codex-session-gc reconcile --online --receipt /absolute/cleanup.sqlite --json
```

Reconcile accepts no home, helper or selection override and never starts another
helper, sends deletion or continues undispatched work. Its scope is
`saved_journal_units`; roots skipped before receipt creation are outside that scope.
A duplicate apply observes its saved attempt; a different confirmation digest
under the same UUID is refused. An unclaimed MCP reference cannot execute after
a server restart. A completed pre-dispatch refusal is retained by that process;
without a durable receipt, a restarted process reports unknown. Missing/unreadable
receipt means unknown, including when an original call might still be preparing. Do not create a new UUID to retry uncertainty.

For guided attachment cleanup, keep the first receipt and its exact selection.
Use that receipt or operation UUID to inspect a lost reply. Read-only MCP can
read status. Reconciliation can append evidence and requires the cleanup
capability. When the intended attachment removals are confirmed, preview the
original source again. Any subsequent source removal has its own authorization,
attempt and receipt.

## Installer activation

Use the [verified installer](install.md#activate-the-release) with
`--action status` and the original installation ID. Preserve the original
`--install-dir` and `--bin-dir` if customized. For a recorded activation
intent, use `--action reconcile` with that same ID and directories.
It records an observed terminal state without repeating or reversing the switch.

- `active` means the intended launcher and intact release were observed.
  Confirm the version via the launcher and [reconnect MCP](mcp.md#verify-the-actual-connection).
- `not_activated` means the previous launcher state was observed.
- `unknown` means the switch remains unresolved. Preserve both installations
  and the activation evidence. Do not force a switch.

A completed stage with no activation intent is a separate case. Follow the
[activation steps](install.md#activate-the-release) for that staged ID.

### Return to an earlier installation

For a reversible client switch, keep a separately verified installation with
its own application and bin directories. Record both absolute launcher paths,
installation IDs and MCP commands. Resolve any outstanding activation first.
Stop submitting cleanup, then select the earlier launcher and reconnect with
its matching MCP command. Verify the CLI version and the responding server.
Return to the newer version by selecting its original paths and reconnecting.

This changes the client only. Preserve the registry, Keep decisions and
receipts. The withdrawn GC 0.11.0 release introduced resource registry
format 1. GC 0.10.0 has no resource commands and cannot manage that
registry. A client that encounters an unknown registry format refuses
writes. Use a matching client to inspect prior operations.
Do not overwrite a managed link, replay a recorded activation or restore an
old database over a newer one. If activation ended as `not_activated`, the
previous launcher remains selected. Use fresh installation and bin directories
for a new independent installation.

## Compatibility update

Run `codex-session-gc support status` on the same managed installation.
Compare the selection and last catalog observation with the record you
expected. A failed check cannot establish freshness. Missing selected data
can leave the assessment unavailable. Use the same installation, record
digest and context digest to inspect an imported record. Follow the
[assessment procedure](compatibility.md#selecting-an-assessment) to check
again or explicitly change the selection. Neither action repairs a cleanup
receipt or resolves an interrupted launcher switch.

## When evidence is missing

If you cannot verify the original consumer or recover its evidence, keep
the outcome unresolved. Independent read-only inspection can continue.
For help, describe the command or tool, versions, outcome and redacted
error. Keep raw receipts, home paths, session titles and credentials private.

## Receipt format and evidence

Only the current schema-2 receipt identity is supported. `recovery/journal.py`
validates its application identity, tables and event relations. Unsupported old
schemas are refused without conversion. The SQLite file is separate from source
storage; UI/MCP require its directory outside the selected home.

Exclusive creation requires an absent path with an existing parent. Start and unit
declarations use durable SQLite transactions and parent-directory synchronization.
Payloads retain their exact bytes, type/version and SHA-256. Append-only evidence
records intent before request bytes, original delivery, terminal observations and
clean shutdown separately. The receipt stores supplied evidence; its existence
alone proves neither permission nor deletion effects.

The launch ledger records intent, registration of the observed owned incarnation,
fencing and closure/absence evidence. A pending launch must be fenced or registered;
a registered launch requires explicit closure or valid absence evidence. A launch
generation remains unresolved until every member resolves. Generation-specific
lifecycle evidence never overwrites original delivery or clean-shutdown records.
Unreadable process identity is not absence. Transport cancellation waits for owned
cleanup and preserves unresolved lifecycle evidence if cleanup is unproven.

Read-only `inspect` never creates or repairs a receipt. SQLite recovery-required
state is explicit; `recover` is the separate writable operation for an already
validated supported identity. Reconciliation may append digest-bound observation
evidence to the existing receipt, preserving the original request and delivery.

## Interpreting outcomes and changing versions

| Result | Next action |
| --- | --- |
| `confirmed` | Check the recorded scope, effects and any retained IDs before proceeding. |
| `refused` | Inspect the reason and affected units. Resolve the cause before considering a new review. |
| `partial` | Preserve completed work. Identify skipped, refused and uncertain units separately. |
| `unknown` | Inspect ownership and unit evidence with the original consumer. Keep dependent work on hold. |
| `not_dispatched` (unit only) | No request was recorded for this unit at observation time. Check whether the original call is still in progress. |

Original
delivery and observed final state remain distinct. `CONFIRMED_FINAL_STATE` means
selected effects were observed absent within the declared bound; it does not
attribute every effect to the original invocation or measure reclaimed space.
CLI and MCP derive the effective outcome from the same saved evidence. A unit
without a recorded request is `not_dispatched` at observation time; a recorded
request without a terminal outcome or definitive reconciliation remains `unknown`.
Missing ownership settlement keeps the aggregate operation outcome unknown. Later positive lifecycle evidence can
settle ownership without inventing an original clean-shutdown event. Reviewed
roots without a journal unit remain skipped; they are not freshly observed. A
confirmed unit alongside skipped or undispatched work keeps the operation partial.

For older receipts whose derived effects require the original profile consumer,
current status can report schema-neutral saved lifecycle evidence while marking
those details `original_consumer_required`. Use the retained original consumer
for detailed effects. A suggested consumer action is available only when its
installation identity can be verified; otherwise locate and verify the original
consumer yourself. The current consumer does not automatically launch it or
convert the receipt. An unresolved older receipt may remain unknown if its
original consumer cannot establish the required observations.

A receipt-based effects report counts recorded removed physical files and their
logical bytes when validated saved evidence supports the attribution; a proven
undispatched unit has zero recorded removals.
It distinguishes complete, partial and unavailable evidence from the operation
outcome. A reviewed logical byte total, when available, comes from the recorded
confirmation manifest and may exceed the executed selection. The observation time
is when the receipt was read. These logical sizes do not measure allocated blocks
or reclaimed disk space. Later observation of absent targets does not reconstruct a
missing native result or attribute those removals to the original invocation.

Unknown/partial effects block dependent mutation until their safety is established;
independent read-only work may continue. There is no blind replay or whole-store
rollback.

Completed current-format records can be displayed from saved metadata after the
qualified helper changes, without decoding/replaying retired requests. Fresh
observation of unresolved selected effects requires its exact supported profile/wire
contract. Saved process ownership can be reconciled independently, including when
all units already have definitive delivery results.
Keep the prior qualified consumer and its evidence while unresolved dependencies
remain. Storage migrated beyond that consumer's schema may leave the outcome
unresolved; keeping a binary does not promise it can read newly migrated storage.
There is no fallback to a retired wire format or automatic journal migration.

## Upgrade an installed release

1. Stop submitting new cleanup calls. Let outstanding calls return, retain their
   operation UUIDs/receipt paths, and close the old UI or disconnect the old MCP
   client normally. Cancellation can still leave unknown evidence; a missing reply
   is not permission to retry.
2. List the receipt directories you actually used: explicit `--receipt` paths,
   UI/MCP `--receipt-dir`, or the default `$XDG_STATE_HOME/codex-session-gc/receipts`
   (`~/.local/state/codex-session-gc/receipts` when unset). Keep those files and the
   old installation. There is no command that discovers every receipt on disk.
3. For each unresolved receipt, use its original installed consumer:

   ```console
   /absolute/old/venv/bin/codex-session-gc reconcile --online --receipt /absolute/cleanup.sqlite --json
   ```

   Preserve partial/unknown results. Reconciliation is observation, never a resend.
   Inspect startup, launch lifecycle and unit uncertainty independently. A newer
   storage schema can refuse the old consumer; do not rewrite its profile to force
   it to proceed.
4. Follow the verification, staging, activation and status commands in the
   [installation guide](install.md) for the selected
   release. Keep the old installation and its receipts while they are needed.
   Use the installation ID returned by staging and check the chosen home and
   receipt locations before activation. If the current launcher is unmanaged,
   activation requires its observed absolute path in `--expected-current`. A
   0.4.0 or unmanaged 0.5.0 installation in the same application directory needs
   this option. Use the same explicit `--install-dir` and `--bin-dir` throughout
   when choosing non-default directories.

   For the reissued 0.6.0 package over an earlier 0.6.0 installation, choose
   a fresh `--install-dir` and a fresh `--bin-dir`. The existing version directory
   is not replaced. After activation, use the new absolute CLI path and switch
   the MCP registration as described below.

   Use [activation status and reconciliation](#installer-activation) to resolve
   an interrupted switch. An installed consumer that provides
   `codex-session-gc update` accepts the same installer arguments. Version
   0.4.0 does not provide that command. Open the new UI or run a read-only
   `plan` to check observation of the chosen home.
5. Before replacing an MCP registration, confirm the old client has no outstanding
   cleanup calls and retain all unresolved UUIDs/receipts. Use the [registration
   command](mcp.md#register-the-installed-server) with the new Python/helper paths and the same chosen home/receipt roots;
   then reconnect the client. Re-registering does not resolve an unknown operation.
   A managed installation's reported command also fixes the support application
   directory and installation ID. Later support records can be selected by digest
   per `compatibility_status` call without another registration.
6. Remove the old installation only after no receipt depends on its qualified
   consumer. A missing configured receipt directory does not prove there are no
   receipts elsewhere.

Profile matching compares the entire saved Payload and raw contract JSON bytes,
not merely helper/schema/wire values. A change to qualification evidence, source
identity or JSON formatting can prevent a new consumer from freshly observing an
older unresolved receipt. Record validation of an unchanged execution contract
outside its raw profile. Any byte change requires preserving the named prior
consumer and resolving its receipt dependencies explicitly; do not rewrite a
saved profile to make it match.

Version 7 binds the tagged age policy to the saved declaration and apply context.
A null declaration cutoff means the exact-ID policy, whose per-unit ceiling must
remain within the confirmed selection. Completed older receipts remain observable;
unresolved older effects need their exact original consumer and are never retried
by a newer consumer.

## Replace an existing 0.5.0 installation

An application directory already containing `releases/0.5.0` cannot stage another
installation of that version. To install another 0.5.0 copy, choose a fresh
application directory **and** a fresh bin directory, both under your control. Use
the same two paths for staging, activation and status:

```sh
python3.14 -I /absolute/verified/codex-session-gc-installer-0.5.0.pyz --release v0.5.0 --action stage \
  --install-dir /absolute/new-application-directory --bin-dir /absolute/new-bin-directory \
  --gh /absolute/path/to/gh --uv /absolute/path/to/uv --python /absolute/path/to/python3.14
python3.14 -I /absolute/verified/codex-session-gc-installer-0.5.0.pyz --action activate \
  --installation-id INSTALLATION_UUID --install-dir /absolute/new-application-directory \
  --bin-dir /absolute/new-bin-directory --home /absolute/codex-home \
  --receipt-dir /absolute/receipt-directory
python3.14 -I /absolute/verified/codex-session-gc-installer-0.5.0.pyz --action status \
  --installation-id INSTALLATION_UUID --install-dir /absolute/new-application-directory \
  --bin-dir /absolute/new-bin-directory
```

Use the new bin directory's absolute `codex-session-gc` path and the MCP command
reported by activation. The old launcher and existing client registrations are
not switched by this operation. Retain the old installation and its receipt
consumers while unresolved receipts depend on them; inspect those receipts using
their original consumer as described above.

## Project resource attempts

Project file tools are not included in v0.10.0. For a session cleanup
attempt, [inspect the original receipt](#cleanup).

Keep the job's outputs and their parent directories under project control.
Press **Y** in `resources ui` and enter the saved operation ID, or
[check status by CLI or MCP](cleanup.md#recover-a-lost-result). Use the
same registry. A session receipt cannot answer a project file request.

Keep the operation ID when a cleanup reply is lost. Read status under a
current project grant. Never resubmit to find out what happened. Status uses
the original item order and version IDs, even when a name has been reused.
Each page contains at most 100 entries and reflects one read transaction.
A later page can include newer evidence. An unavailable ID gives no evidence
of success or failure.

The journal binds an ID to the project, actor, grant revision, executor,
action, reviewed membership and revision, and ordered candidate versions.
Each candidate binds the exact name, ancestor identities, version and
decision revision. The only permitted effect is unlinking that single name.
The caller must establish project confirmation independently. Equality of
a digest proves neither permission nor confirmation. Identical authorized
submissions return status without resuming work. Changed bindings conflict.

1. Check every name against its registered version and commit the entire
   intent before dispatch. A failure here requests no action. Every item
   starts as `unattempted`.
2. Order dispatches by version in the shared registry. Commit a reservation
   as `uncertain` before requesting an effect. Other IDs cannot dispatch a
   reserved or confirmed version. Record a blocked competitor as `refused`.
   The same transaction reserves that version against new uses in the
   registry. This reservation survives a worker rollback or lost reply.
3. Under the registry write transaction, recheck current authority,
   reservation, protections and exact filesystem identity before any effect.
   A trusted executor can report `refused` with evidence that it took no
   action or `confirmed` with a receipt for that version and effect.
   A lost receipt, interrupted transaction or ambiguous result leaves the
   reservation uncertain. Stop at uncertainty. Later items remain untouched.
4. A mixture of confirmed and other items is `partial`. Otherwise uncertainty
   takes precedence over refusal. Check each item before deciding what remains.
   For example, after the second request loses its reply, a three-item
   attempt can report confirmed, uncertain and unattempted respectively.

Reconciliation requires administrative authority and independent attributable
evidence for the exact operation, ordinal and version. Append the decision
and retain the original evidence. Only proof that no action occurred can
release an uncertain reservation for another attempt. Confirmation marks
the original version removed in the same transaction as the receipt,
including when the original worker transaction rolled back.
Absence of a path or receipt alone proves nothing. Neither status nor
reconciliation calls the executor. An interrupted attempt never resumes automatically.

Preserve the operation binding, ordered target identities, dispatch states,
reservations, receipts and reconciliation attribution through compaction,
descriptive erasure and migration. Keep the registry and journal together.
An incompatible writer must refuse changes. Do not roll back to a database
copy that predates an effect. A restored stale copy cannot prove which
requests reached the filesystem.

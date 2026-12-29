# Review and clean up selected histories

For a read-only walkthrough, start with [your first review](getting-started.md).
If a deletion might already have started, [recover the saved attempt](recovery.md)
before making a new selection.

[Find large projects](#inspect-disk-usage) · [Terminal](#browse-and-select) ·
[CLI](#cli-preview-and-cleanup) · [MCP](mcp.md) ·
[Attachments](#clean-up-an-attachment-and-its-source) ·
[Keep](#protect-a-history-with-keep) · [Rules](#saved-selection-rules)

Use the [matched installation](install.md) for the home you intend to inspect.
Replace each example path and UUID. Before cleanup, stop the selected work,
let related metadata and reference updates finish, and check the
[conditions for your version](compatibility.md#release-qualifications).
A closed agent label alone cannot tell you whether a writer is still active.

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
**Problems**. These views leave the selection unchanged. For diagnostics
on a physical rollout, replace `--thread THREAD_UUID` with
`--rollout ROLLOUT_UUID`. Check coverage and truncation before drawing
conclusions from missing rows. [Trace storage in MCP](mcp.md#investigate-missing-storage).

For `storage --objects missing`, the file name was observed. Its thread ID
had no match in the observed SQL membership. Incomplete SQL coverage can
leave that association unknown. Check the current pointer and any provider
links before interpreting a file as unused.

### Read a project ranking

The CLI summary returns one page at a time. When JSON includes a non-null
`next_offset`, use it as `--offset` on the next request, keeping the same
filters and rank. Each CLI request observes storage afresh.

In **Project summary**, switch from **All stored bytes** to **Closed ordinary
agent bytes** to reproduce the example on the current matches. Select a project
row with Enter to filter by its exact stored working directory. Preserve case
and spelling. Projects with different stored paths remain separate even if
both paths reach the same directory.

Rankings use descending known bytes. Incomplete totals with no known bytes
come last. For tied byte counts, complete observations come first, then paths
in ascending order. A `+` in the table or a null `stored_bytes` means that
`known_stored_bytes` gives only a lower bound. An exact zero is different.
For a missing object, inspect the diagnostic subjects and provider links
before deciding what to retain. A surviving history may need the physical
file that holds an earlier version of another history.

Stored bytes describe file lengths. Allocated bytes describe filesystem space.
Even the conditional estimate for selected files cannot predict free space
after cleanup. Use a fresh storage observation to compare totals afterwards,
allowing for unrelated activity.

In a preview, `conditional_reclaim_bytes` sums candidate file lengths.
`shared_retained_bytes` sums the byte lengths of provider files outside
the candidate set. Each file counts once, even when several candidates
depend on it directly or indirectly. Keep these figures separate.
Run `codex-session-gc explain incomplete_size` for help reading lower bounds.

## Browse and select

Open the terminal interface in an interactive terminal:

```sh
codex-session-gc ui --home /absolute/codex-home \
  --receipt-dir /absolute/receipt-directory
```

The interface can discover the matched bundled helper. Use `--helper` to select
one explicitly. The receipt directory must be outside the Codex home.

1. Browse work groups or individual histories. Filter by project, activity,
   size, archive state or type. Enter expands a group and Space toggles a history.
   **Select matches** can select many histories at once. Check the result
   before changing filters. On a short screen, scroll the content and use Tab
   to reach the actions.
2. Choose **Review selection** to inspect all selected IDs, including those hidden
   by filters. A contextual parent is not selected automatically. Remove
   unwanted IDs, including any that can no longer be resolved, or clear the
   selection and start again. If the filter is invalid, correct it before
   interpreting the visible and hidden counts.
3. Choose **Back** or press Esc, then choose **Preview**. Review the fresh preview, exact
   IDs and retention reasons. Type `DELETE` and choose **Execute DELETE** only
   when you authorize that selection. Native checks can still refuse or narrow it.

Highlight a history and press `k` to set **Keep** or `u` to clear it. Keep
protects the exact history across manual and rule-based cleanup. Restart older
cleanup clients on a Keep-capable release before relying on the mark. See
[Keep commands and recovery](#protect-a-history-with-keep).

Attached histories may retain their source. Review and remove chosen attachments
with their own confirmation and receipt, then preview the source again. See
[attachment cleanup](#clean-up-an-attachment-and-its-source).
For repeatable selections, [save a cleanup rule](#saved-selection-rules).

Filters apply together to each history. A minimum size checks the known
lower bound. A maximum requires an exact size. A group total still includes
histories hidden by filters. If no IDs are selected, check the matches first.
If IDs were selected but no candidates remain, check the preview errors and
[retention reasons](#why-a-history-stays).

### Choose an age boundary

The terminal **Activity strictly before UTC** field and MCP `before` or
`cutoff` accept a calendar date such as `2026-01-01` for midnight UTC.
Use the full instant `2026-01-01T00:00:00Z` for CLI `--cutoff`. A history
active at that instant is outside the selection. Clearing the terminal date
removes the age condition for selected IDs. Recheck the entire selection
after changing it, including IDs hidden by other filters.

## CLI preview and cleanup

The CLI can preview a stopped work root and an exact selected child. The example
uses no age filter. Replace both UUIDs with the IDs you reviewed.

```sh
codex-session-gc plan --online --home /absolute/codex-home \
  --closed-work PARENT_UUID --select-thread CHILD_UUID --json
```

Repeat `--closed-work` for each work root and `--select-thread` for each
chosen history. Include a root as a selected ID only if you intend to remove
that history too. For a dated subset, keep both flags and add
`--cutoff 2026-01-01T00:00:00Z` to the preview and the eventual request.

Inspect the complete report, including candidates, retained dependencies and
errors. A preview is conditional and is not an executable saved plan. The
following command performs deletion after fresh checks. **CLI `apply` does not
ask for a second confirmation.** Run it only after authorizing the exact
request and choosing an unused absolute receipt path in an existing
directory outside the home.

```sh
codex-session-gc apply --online --home /absolute/codex-home \
  --closed-work PARENT_UUID --select-thread CHILD_UUID \
  --helper /absolute/release/codex-session-gc-native \
  --receipt /absolute/new-cleanup.sqlite --json
```

Without `--select-thread`, a cutoff is required
and the request considers the work's root and descendants subject to eligibility
and retention checks. The preview can differ from the eventual outcome. More
about selection, ownership and outcomes is in the [cleanup contract](contract.md).

### Why a history stays

Read the retained ID, its reason and any `witness` ID together. For example,
if a parent shows `retained_descendant`, look up the witness child in the
retained rows. Its own reason may lead to another history. For a short
offline explanation, use the exact reason code, for example
`codex-session-gc explain retained_descendant`. This reads no history data.

- A loaded or active member protects the whole work group, even when idle.
  Wait for writers to release the work before a fresh preview.
- Unknown origin or archive state leaves eligibility unresolved. Check the
  home and release compatibility. Preserve histories with uncertain metadata.
- A surviving consumer can require an earlier physical version of a provider.
  Follow the rollout links in storage diagnostics. A logical fork alone
  does not establish this dependency.
- Spawn descendants belong to the work group. A Guardian has a separate
  historical association. Its SQL and header evidence must agree. Selecting
  its associated parent does not select the Guardian.
- An [attachment](#clean-up-an-attachment-and-its-source) protects its source
  even when both are selected. Review them separately.

### Verify the result

Save the operation ID, receipt location and report privately. Check individual
units as well as the overall outcome. A retained provider, protected history
or unselected descendant can keep a root in place. If no candidates qualify,
there is no dispatch or receipt. If you lose the response, **do not assume that
a missing receipt means nothing happened**. Follow [recovery](recovery.md).

## Clean up an attachment and its source

Preview the exact source history. The report identifies observed attachments
that retain it and their work roots. Select and review the chosen attachments
explicitly, then authorize their removal separately. Check the first receipt and
its exact effects before preparing a fresh preview of the original source. A
surviving attachment or another dependency can still retain it. Authorize source
removal separately and use a distinct receipt.

For example, if attachment B uses source A, take B's own work root from
the report. Preview B with that root and B's ID using the [CLI example](#cli-preview-and-cleanup).
A is outside this request. If B is protected or retained, or if its removal is
uncertain, stop here. After confirming B's removal, repeat the preview with
A's original root, ID and date policy. Never reuse B's receipt for A.

The CLI supplies read-only `plan` commands for resolved histories. Each reads
storage independently. Compare the reported home device and inode and review
work roots before applying. In the terminal, enter the chosen observed child IDs in
the source review and choose **Preview chosen children**. After confirmed
attachment removal, choose **Fresh source preview**. In MCP, inspect
`report.attachment_cleanup`, prepare the chosen IDs in a
separate call, then refresh the catalogue and prepare the original source IDs
with the original date policy. Review and authorize each confirmation.

## Protect a history with Keep

Use the matching helper to protect an exact history ID. In the terminal,
highlight a history and press `k` to set Keep. Check that the ID appears
in the status for the selected home.

```sh
codex-session-gc keep set --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native THREAD_UUID
codex-session-gc keep status --home /absolute/codex-home
```

To remove protection, press `u` on that history or clear its mark explicitly.

```sh
codex-session-gc keep clear --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native THREAD_UUID
```

Clearing a mark leaves the history in place. A later deletion still needs a
new review and authorization. MCP exposes `keep_status` in both modes and `keep_set` and `keep_clear` in
cleanup-enabled mode. If a response is lost, check status before deciding on a
further action. Restart older cleanup clients on a Keep-capable release before
relying on a mark. Keep state lives in `.codex-session-gc/keep.sqlite3` in the
selected home and should be included when preserving or restoring it. Replacing
it offline with an older copy can roll marks back.

## Saved selection rules

Save a JSON document outside the Codex home. This example selects closed
ordinary agents whose last activity was more than 90 days before evaluation.

```json
{
  "version": 1,
  "cwd": "/example/project",
  "history_kind": "ordinary_agents",
  "agent_status": "closed",
  "older_than_days": 90
}
```

Use `work_roots` for a list of exact root UUIDs. Combine it with `cwd` to
restrict histories to both conditions. Choose `before` with a UTC-aware
timestamp for a fixed boundary, or omit age. A positive `older_than_days`
uses 24-hour days and displays the effective UTC boundary in each report.

```console
codex-session-gc plan --online --home /absolute/codex-home --rule /absolute/rule.json --json
codex-session-gc ui --home /absolute/codex-home --rule /absolute/rule.json
```

The report shows exact matches, retained histories and conditional deletion
candidates. Textual uses `r` to start a new evaluation. When proceeding from a
rule selection to review, Textual refreshes the observed facts, narrows the
previously selected rule IDs using the frozen cutoff, and prepares one fresh
confirmation for the surviving selection. Opening a rule and pressing `r` show
matches without preparing a physical cleanup plan. Press `r` to review newly
eligible histories with a new clock reference. CLI and MCP policy previews still
include their full physical result.

To proceed in the CLI, use the surviving roots and exact IDs in a new
manual plan, carrying the reported cutoff into `--cutoff` when present.
Review that request before applying it. The rule file itself cannot be applied.

MCP `preview_policy` takes the same JSON object as its `rule` argument. To
refresh a prior evaluation, supply its `prior_ids` and, for an age rule, its
resolved `prior_cutoff`. Review the surviving IDs before separate exact
preparation and authorization. An independent manual preparation makes no
claim about whether those IDs still satisfy a rule. All cleanup uses current
Keep marks in the matched native helper.

## Finished build outputs

A project can remove selected regular files from a completed job through
the resource CLI, terminal or MCP. It needs a registry and an operator who controls the job
until the final outcome, including after a disconnect. Review and removal
work without a Codex home, session access or historical import.

### Before granting removal

Use a fresh job directory. Check the scheduler, the producer and all its
descendants. Wait for them to finish and release handles, mappings and pending
writes. Reserve the selected names, their aliases, directories and mounts
against writes, moves and reuse through completion. Other jobs can keep
writing unrelated files. If an independent writer can interfere, withhold
`finished_outputs`. A grant records the operator's decision. It cannot stop
another process or verify that a job has ended.

Use the same registry for all participants. Configure every service location
at initialization, including session files and image databases. Only grant
`finished_outputs` for controlled roots. The effective user must own the
root, each directory below it and the file. Directories must have mode 0700.
Each output must have a single link on the same Linux mount as its root.
The executor admits OverlayFS and ext4 for qualified installations. Run the
finished-output and resource cleanup trials on disposable storage on the
actual target mount before granting access. The local OverlayFS trials below
do not establish behavior on other mounts. Other filesystems, including 9p,
remain unavailable for removal.

### Review and confirm

Start with a completed registration group. See [project registration](getting-started.md)
for setup and the meaning of `GC` and `DB`. Record Keep, active uses and
dependencies first. Keep the final report outside the group or protect it.
All eligible members in the plan are included, even without a candidate flag.
An operator can use a separate actor for this job after checking the conditions
above. Grant replacement invalidates that actor's existing plans.

```sh
"$GC" resources grant --registry "$DB" --actor cleaner --project atlas \
  --root /work/atlas/out --right observe --right remove --right finished_outputs
echo '{"group_id":"GROUP_ID"}' | "$GC" resources plan --registry "$DB" --actor cleaner
```

Replace placeholders with returned values. With `observe` alone a plan can
describe the group but cannot select files for removal. A new plan writes a
durable snapshot. Review every page of that same snapshot, passing the
returned `plan_id` and `next_offset` as `offset` until it is null. Pages
contain up to 100 entries. Check the names, versions, reasons, eligible count,
links and allocation. A fresh plan or a narrower registration group lets you
change the selection before confirmation.

```sh
echo '{"plan_id":"PLAN_ID","offset":100}' | "$GC" resources plan --registry "$DB" --actor cleaner
```

Each plan allows up to 1,024 accepted registrations, including repeated
declarations. Split larger jobs into completed groups. The default content
read budget per pass is 64 MiB, enough for four full registration chunks of
256 outputs averaging 64 KiB. To review larger logs, supply an explicit
`read_budget_bytes` with `group_id` in a new plan. Choose an integer from
zero through 9,223,372,036,854,775,807. Candidates reserve their observed
logical size in path order. Unknown sizes and files exceeding the remaining
budget stay out of the selection. Smaller subsequent candidates can still fit.
Sparse files count at their logical size.

The worker reads eligible contents in chunks of up to 64 KiB outside registry
transactions. It retains fingerprints and metadata without storing file
contents. Confirmation can read up to the same budget again for comparison.
Choose the budget for available I/O time. These are byte limits, with no
wall-clock guarantee for reads, lock waits or filesystem sync. Plans and
receipts consume registry space until separately retired.

Save a fresh `operation_id` before sending a confirmation. Use the same actor,
plan ID and digest. This authorizes one removal per eligible version across
**all pages** of the frozen plan.

```sh
echo '{"plan_id":"PLAN_ID","digest":"DIGEST","operation_id":"atlas-build-41","confirm":true}' |
  "$GC" resources confirm --registry "$DB" --actor cleaner
```

The registry records intent before dispatch. Each item has its own reservation
and write transaction. The worker checks authority, current protections and
their revision, service exclusions, each parent, file identity and version
before unlinking one name relative to the verified directory. New protections
or a changed binding can only reduce the selection. A confirmed removal blocks
later use of that generation. The receipt reports the name count, remaining
links and prior allocation in 512-byte blocks. Recovered bytes are unknown.

### Confirm from the terminal

Open `"$GC" resources ui --registry "$DB" --actor cleaner`. Press **Space**
on the completed group, **G** for the full selection and **M** for a plan.
Review every page with **N** and **P**. **Esc** leaves an unsubmitted plan.
With removal rights and eligible names, **C** opens a separate prompt.
Save the displayed operation ID first. Only if the project approves every
eligible name and maintains control of the job, type the exact displayed
phrase, such as `REMOVE 2`, and submit. This action is irreversible.

### Recover a lost result

```sh
echo '{"operation_id":"atlas-build-41"}' | "$GC" resources status --registry "$DB" --actor cleaner
```

Page through status using `offset` and `limit`. A partial result can include
uncertain and unattempted items. Cancellation or a lost connection cannot
establish whether an effect occurred. Repeating the identical confirmation
returns the existing attempt without dispatching it again. Uncertainty stops
further dispatch and blocks that version even under a new ID. Preserve the
job's exclusion while investigating.

An operator with `observe`, `administer` and `finished_outputs` can check an
uncertain item using the returned zero-based index and version.

```sh
echo '{"operation_id":"atlas-build-41","index":0,"version_id":"VERSION_ID"}' |
  "$GC" resources reconcile --registry "$DB" --actor recovery
```

Reconciliation can record a refusal only when the original binding and
version remain present under the no-reuse guarantee. Absence or replacement
leaves the outcome unresolved. Status and reconciliation never unlink files.
For MCP, call `resource_plan`, `resource_confirm`, `resource_status` and
`resource_reconcile` with the same JSON object under `data`.

### How the single-output trials established the boundary

The original disposable trials used a lock file to order participants.
The application uses registry write transactions for that role.

1. Start with the resource owner's operation. If it can delete a specified
   generation, verify that the owner checks the authorized scope and generation
   as part of the effect and refuses stale requests. Python's bytecode compiler
   supplies no such deletion operation. Linux unlink takes a name and has no
   expected-version argument. The following case relies on the build's lifetime.
2. The test runner reserves a fresh directory for one build. It creates the
   allowed root `job`, its `scratch` parent directory for the output and a
   stable lock file before starting the producer. The runner controls the
   ancestors for the test lifetime. It schedules no renames, mount changes,
   gate replacements or additional builds there. Check this against the job
   scheduler, directory provisioning and the code of all participants. The
   sibling writer opens only its own progress file for writing. The closed
   set of cooperating processes is an assumption about the job. Mode 0700
   cannot exclude another process with the same user ID.
3. The owner spawns one Python process for a synchronous `py_compile` call on
   fixed source. It creates only one output version at `scratch/module.pyc`.
   The producer starts no children, exports no handles and queues no deferred
   work. The owner waits for successful process exit before review. No handle
   to the fresh output existed before the build. Review opens it briefly and
   closes it. There are no other readers, writers, mappings, aliases or pending
   jobs in this case. For other builds, account for descendants, inherited and
   shared handles, mappings and outstanding requests before admitting a file.
4. Review exactly that regular file. Compare Linux mount IDs and filesystem
   type, directory and file device and inode, ownership and mode, a single link,
   size, modification and status-change times and the small file's exact bytes.
   The root and parent must be private directories owned by the current user
   on the same mount as the output. Check again under the lock. An earlier
   replacement, edit, parent swap or second hard link stops removal. Reuse
   retires the selection even if the bytes match. Equal timestamps, reused
   inode numbers and even identical contents cannot prove uninterrupted
   ownership. Exclude untracked reuse throughout the job.
5. All participating clients take an exclusive `flock` on the same permanent
   file before changing protection, use or access or acting on the selection.
   An earlier Keep, consumer or revocation blocks removal. A later Keep or
   consumer cannot attach to the absent version. Hold exclusion from the final
   checks through unlink and recording the result. The worker owns the lock
   independently of its request channel. In the trials, closing the channel
   before unlink or after unlink but before recording the result left the
   competitor blocked even after the worker wrote the result, until release.

The markers in these trials stand for decisions about a single output.
They do not implement durable authorization or recovery. Stop on missing
evidence, possible independent access, lost exclusion or an uncertain result.
Do not retry an uncertain removal. Keep authorized inspection available.

### What the filesystem trials showed

The tests in `tests/test_finished_outputs_boundary.py` and
`tests/test_finished_outputs_ordering.py` also deliberately unlink without
enforcing the conditions above. They schedule replacement, edits, parent moves,
aliases, open readers and new entries before the check, between check and
unlink and after unlink. An independent process replaced a checked name even
while the owner held the lock. Unlink removed the replacement. An open parent
descriptor followed the moved directory. Changing permissions left an open
writer able to write. An unrelated new entry survived.

A second hard link retained the contents. After removal of the last name,
the open reader still saw the bytes, zero links and positive allocated blocks
(`st_blocks`). Count removed names separately from storage reclaimed. These
observations establish neither when free space increases nor equivalent
behavior on another filesystem.

## Reviewing project files

Use [the reviewer grant](getting-started.md#review-registered-files) to inspect
up to 100 absolute names or one directory without registering anything.

```sh
echo '{"paths":["/work/atlas/out/report"]}' | "$GC" resources scan --registry "$DB" --actor reviewer
echo '{"directory":"/work/atlas/out","limit":25}' | "$GC" resources scan --registry "$DB" --actor reviewer
```

Inspect `items`, `totals` and `gaps`. A directory request examines a bounded number of direct
entries. Service locations and unresolved aliases are withheld. A coverage
gap can mean an inaccessible directory, an unverified link or an incomplete
listing. Only a confirmed absence establishes that a name was missing.

Two verified hard links count once in unique totals. Logical length and
allocated blocks describe different measurements. Unknown measurements are
reported separately from zero. A surviving link, an open file or shared
storage can prevent space recovery. Multiple links remain ineligible for
removal. Loss of history may leave the origin unknown.

A review freezes the names, versions and overlapping reasons for retention.
A replacement at the same name needs a fresh review. If access to any
registered version changes, request a new review before reading further
pages or totals. Unregistered files remain available for observation within
authorized roots. A plan grants no removal permission.

## Registry maintenance

An operator with both `observe` and `administer` can review and erase a
project's purpose descriptions for one visible version. This operation
does not touch project files or sessions.

1. Call `maintenance_usage` with an empty object for registry storage.
   Add `version_id` to measure visible claim and event text for one version.
2. Call `maintenance_preview` with that `version_id` and optionally
   `budget_bytes`. Review the one-based claim positions, group identifiers
   and event keys in `eligible`. A stop reason means no approval is available.
3. Call `maintenance_apply` with the same inputs, the returned `confirmation`
   and `decision` set to `erase_purpose`. Each call rechecks visibility,
   grant, version state and the selected fields. After a conflict, interruption
   or lost reply, reopen and preview again.

The current purpose becomes empty and previous registration and annotation
events lose their purpose field. The registry records the decision and count
in the same transaction. `removed` counts fields, `retained` counts measured
records whose identities remain, `anonymized` is zero and `unknown` flags
incomplete selection. Tags, paths, decisions, dependencies, Keep, unresolved
attempts, history checkpoints and coverage gaps remain. Replaying a registration
or annotation with the same project and request key returns its durable receipt.
A new key is an independent event. Preserve receipts and cleared fields through
reindexing and any schema migration. An unknown registry format refuses writes.

### Reading storage measurements

Database, free page, rollback journal, WAL and shared memory extents cover the
whole registry, including other projects. They cannot attribute costs to one
project. In the SQLite snapshot, `in_use_page_bytes` includes schema pages,
internal pages and unused space within occupied pages. Adding
`free_page_bytes` gives `page_bytes`, which can differ from the main file's
`database_bytes` in WAL mode.

Preview and apply report the effective `budget_bytes` and how many more
bytes the temporary reserve requires in `temporary_budget_shortfall_bytes`.
Separately, `journal_reserve_excess_bytes` shows how far the journal reserve
exceeds its ceiling. Raising the request budget cannot reduce that excess.
Both differences are zero when their respective limits are met.

Scoped text measures visible claims and non-link events, with indexed
text keys counted separately. It excludes tree overhead, integer identifiers,
padding and unrelated tables. The retained text estimate excludes eligible
purpose text. Physical table and index totals remain unknown.
`physical_breakdown_reason` is `dbstat_unavailable` when SQLite lacks the
`dbstat` module and `not_measured` when the module is present but unused.

Replay receipts lack root and session provenance, so their aggregate counts
and key bytes are unavailable even for an administrator. Each receipt retains
a 64-byte fingerprint plus the encoded project and request key.

The application samples sidecar growth before commit. Exact temporary peak
is unavailable. Logical removal does not guarantee space recovery or physical
erasure. Even after every visible row is clear and the indexes have been
rebuilt, fragments can remain inside the main SQLite file. Old readers,
journals, WAL frames, backups, external logs, manifests, previous responses
and unrelated fields can also retain copies. Keep sensitive content out of
purpose descriptions.

### When maintenance stops

Each selection allows 256 measured records, 2,000,000 primary text bytes
and approximately two million SQL instructions. The maximum temporary
budget is 256 MiB. For `temporary_limit`, check the reported reserve before
raising the requested budget. For `disk_space`, restore free capacity first.

SQLite limits database growth to 1 MiB during the operation. Its journal size
setting cannot cap peak transaction writes. The preflight therefore reserves
journal space for every page including permitted growth and overhead. The
reported `journal_reserve_bytes` is this conservative calculation, and
`journal_reserve_limit_bytes` is its 64 MiB ceiling. For a visible version in
preview or apply, if selection completes and the journal mode is supported,
exceeding that ceiling stops the operation with `journal_limit` before erasure.
An incomplete selection or unsupported journal mode takes precedence. General
`maintenance_usage` reports these values without evaluating a selection.
Neither value measures the peak journal or WAL size. The reported sidecar sizes
are observations at specific points, and `temporary_peak_bytes` remains unknown.
Compare `page_count` with `journal_page_limit`. At 4,096 bytes per page
the ceiling is 15,844 existing pages. Even a single description can trigger
`journal_limit`. A larger temporary budget cannot override it. Keep the
registry intact and defer erasure until an authorized reduction in page count
or a supported larger transaction bound is available. Inspection remains
available. Never drop protection or replay evidence to meet the limit.

# codex-session-gc

[![GC / Codex compatibility](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2FYuriyKrasilnikov.github.io%2Fcodex-session-gc%2Fcompatibility%2Fbadge.json&query=%24.message&label=GC%20%2F%20Codex&color=blue)](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)
[![Tested on Ubuntu 26.04 x86_64](https://img.shields.io/badge/tested-Ubuntu%2026.04%20x86__64-E95420)](docs/compatibility.md)
[![Python CI](https://github.com/YuriyKrasilnikov/codex-session-gc/actions/workflows/python.yml/badge.svg?branch=main&event=push)](https://github.com/YuriyKrasilnikov/codex-session-gc/actions/workflows/python.yml?query=branch%3Amain+event%3Apush)

[Install](#download-and-install) · [Terminal UI](#browse-and-select) · [CLI](#cli-preview-and-cleanup) · [MCP](#mcp) · [Check my installation](#diagnose-compatibility)

Browse Codex storage, select stopped work and delete an exact set of histories
while unrelated sessions continue running. The terminal interface uses Textual;
CLI and MCP operations share its selection rules. MAIN histories can be selected.
Explicit Guardian histories can also be selected. Their historical parent association
does not select or require deletion of the parent. Age is a caller-supplied filter,
not a fixed retention policy.

## What is new in 0.9.0

Explicit support commands check signed compatibility data, select an assessment
for an installation, inspect the saved selection offline, or reset it to the
bundled assessment. The paired badge shows the latest released GC and its newest
exact supported Codex target; the compatibility page lists the full assessed set. The compatibility view separates a configured MCP command
from the server actually responding on a connection. An assessment is advisory;
it does not authorize cleanup or install a new GC release.

The assessment covers selected stopped local stock Codex CLI 0.177.1 work on
Ubuntu 26.04 LTS x86_64 with glibc 2.43 under the documented conditions. The
cleanup profile admits the exact optional thread-history schema through
migration 9 or 10. The separate derived turn metadata cache is outside cleanup:
cached text, image paths and search metadata may remain. Keep original receipt
consumers for older receipts. [Compatibility details](docs/compatibility.md)

## What was new in 0.8.0

`codex-session-gc --version` reports the version of the running GC package.
MCP clients can read the same version in `serverInfo.version` and in the
`gc_version` field of `compatibility_status`, in both server modes.

Textual now shows rule matches without preparing a physical cleanup plan until
you review the selection. Review refreshes the prior selection and prepares one
fresh confirmation. Large selections with 500 or more roots can also be
prepared without the previous SQL limit on the initial root list.

The bundled assessment covers selected stopped local Codex CLI 0.173.0 work
within the stated conditions, using the existing qualified helper and profile.
Doctor and MCP now report a named-path observation for the separate Guardian V3
board, including whether that path is outside the loaded profile. This observation
does not discover the producer root or authorize deletion.
[Compatibility details](docs/compatibility.md#080-contract)

## What was new in 0.7.1

- Interactive date filters and MCP accept calendar dates as UTC midnight and
  validate timestamps with their timezone. Direct `--cutoff` requires an explicit
  UTC timestamp. Selection shortcuts and details follow the active catalogue.
- Whole-work previews include the complete requested selection. CLI and MCP
  agree on saved unit outcomes and report removal counts and logical bytes only
  where receipt evidence supports them. A unit without a recorded request is
  `not_dispatched` at observation time; a recorded request without a terminal
  outcome or definitive reconciliation remains `unknown`.
- Saved MCP results remain readable after restart when the helper is unavailable.
  Cleanup-enabled MCP returns a conditional preview without confirmation when no
  helper is configured or discovered. Oversized preparation replies are refused
  before a declaration is registered.
- Recovery recognizes a replacement process using an old PID when stable
  incarnation evidence is available. Installed Textual and cleanup-enabled MCP
  discover the bundled qualified helper when omitted; an explicitly selected
  helper remains the one used. Receipt directory paths are checked before activation.

The release retains the qualified wire-7 helper and scoped Codex CLI 0.172.0
support assessment for Ubuntu 26.04 LTS x86_64. Keep earlier consumers while unresolved
receipts require them. [Compatibility details](docs/compatibility.md)

## What was new in 0.7.0

- Review the complete accumulated selection, including histories outside the
  current filter and unresolved IDs, before previewing cleanup.
- See recorded removed file counts and logical bytes from validated receipt
  evidence, with partial or unavailable evidence identified explicitly.

This release retains the qualified helper and storage profile described for
0.6.1. The effect summary does not measure reclaimed disk space.

## What was new in 0.6.1

The bundled compatibility assessment covers selected stopped local work from
Codex CLI 0.172.0. The release uses the same qualified wire-7 helper and storage
profile as v0.6.0. See the supported storage configurations and exclusions
before applying cleanup. [Compatibility details](docs/compatibility.md#061-contract)

## What was new in 0.6.0

- See which projects and histories take up space, including files outside the
  catalogue. Inspect the dependency that keeps a history in use.
- Mark a history **Keep** to protect it across manual and rule-based cleanup.
  Upgrade all cleanup clients for that home before relying on the mark.
- Save a rule such as “closed agents in this project older than 90 days” and
  review fresh matches on each run. Exact selections can omit the age filter.
- Review an attachment and its source in two steps with separate confirmations
  and receipts. Follow progress while the preview and cleanup run.

The 0.6.0 helper supports selected stopped local Codex CLI 0.171.0 work
within the stated conditions. Stock and installed-client checks observed bounded
cases; they do not establish a complete lifecycle guarantee. The reissued package
bundles the `supported_within_scope` support record. [Compatibility details](docs/compatibility.md)

## What was new in 0.5.2

The published 0.5.2 package supports selected stopped local Codex 0.171.0
work within the boundaries described in [compatibility](docs/compatibility.md).
It uses state migration 64, thread history migration 9 and SQLite 3.54.1 in the
application and helper. Keep older receipt consumers while their unresolved
operations require them.

## What was new in 0.5.1

The installer avoids false storage refusals on affected filesystems while
dependencies create and rename temporary directories. It checks the free-space
floor during each subprocess and cumulative installation growth at subprocess
boundaries.

## What was new in 0.5.0

A matched installer stages releases alongside older consumers and reports an
explicit MCP command. The cleanup contract recognizes attached histories, the state
schema at migration 62, and stopped work whose spawn relationship still records
`Open`. Doctor and MCP can compare an explicitly
imported source-support record with the current helper and profile; that record
does not authorize cleanup. The terminal keeps essential controls visible while
its content scrolls in compact windows.

## Download and install

The installation workflow uses a matched Linux x86_64 bundle and a
standard-library installer. Obtain the published assets and independently
verify their attestations before using them. Python 3.14 or newer, `uv` and a
separately trusted GitHub CLI (`gh`) are prerequisites. The qualified deployment
is Ubuntu 26.04 LTS, glibc 2.43; other environments require qualification.
For version 0.9.0, the native contract uses wire 7, the exact state schema
through migration 64, either exact thread-history schema through migration 9
or 10, and the specified companion schemas. Earlier releases have their own
[compatibility conditions](docs/compatibility.md).

Obtain the full 40-character assembly source commit for the selected release
independently from a trusted release record. The commands below resolve Latest
once and use that exact tag for the installer download and staging. Keep the
same shell and variables for both command blocks. Use a trusted `gh` whose
`attestation verify --help` includes
`--repo`, `--signer-workflow`, `--source-digest`, `--source-ref`,
`--predicate-type`, `--deny-self-hosted-runners` and `--format`. Verify the
bootstrap before executing it; an unverified installer cannot verify itself:

```sh
set -eu
mkdir codex-session-gc-download
cd codex-session-gc-download
GC_RELEASE="$(gh release view --repo YuriyKrasilnikov/codex-session-gc --json tagName --jq .tagName)"
printf '%s\n' "$GC_RELEASE" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'
GC_INSTALLER="codex-session-gc-installer-${GC_RELEASE#v}.pyz"
gh release download "$GC_RELEASE" --repo YuriyKrasilnikov/codex-session-gc \
  --pattern "$GC_INSTALLER"
GC_ASSEMBLY_COMMIT=FULL_40_CHARACTER_ASSEMBLY_COMMIT
gh attestation verify "$GC_INSTALLER" \
  --repo YuriyKrasilnikov/codex-session-gc \
  --signer-workflow YuriyKrasilnikov/codex-session-gc/.github/workflows/artifacts.yml \
  --source-digest "$GC_ASSEMBLY_COMMIT" --source-ref refs/heads/main \
  --predicate-type https://slsa.dev/provenance/v1 --deny-self-hosted-runners \
  --format json
```

The verifier checks the downloaded file as the attestation subject. Stop on any
verification failure; do not execute the bootstrap. The attestation establishes
assembly origin, not cleanup correctness or a native rebuild. The exact source
commit is an input to verification, not a value inferred from the downloaded file.

Stage the release using separately trusted absolute executable paths. The command
prints an installation ID; retain that exact ID for activation and recovery.
Substitute your actual existing Codex home and receipt directory:

```sh
python3.14 -I "$GC_INSTALLER" --release "$GC_RELEASE" \
  --action stage --gh /absolute/path/to/gh --uv /absolute/path/to/uv \
  --python /absolute/path/to/python3.14
python3.14 -I "$GC_INSTALLER" --action activate \
  --installation-id INSTALLATION_UUID --home /absolute/codex-home \
  --receipt-dir /absolute/receipt-directory
python3.14 -I "$GC_INSTALLER" --action status \
  --installation-id INSTALLATION_UUID
```

Activation reports the exact `mcp_argv` for registering the server. Status can
identify a completed staged installation without an activation intent; activate
that same ID explicitly. For an existing activation intent, `--action reconcile
--installation-id INSTALLATION_UUID` records an observable terminal state without
repeating the switch. An unknown switch remains unknown; reconciliation does not
resume installation or retry it. Use the same installation directory. The
installer verifies the downloaded bundle before consuming it and does not modify
Codex configuration. A missing or insufficient verifier causes refusal. The
installer and its local executables must be trusted independently. Installation
requires network access and does not require a Rust toolchain.

For an existing installation, retain old receipt consumers and follow
[recovery and upgrades](docs/recovery.md). Consumers of the
[0.4.0 release](https://github.com/YuriyKrasilnikov/codex-session-gc/releases/tag/v0.4.0)
must retain it while their unresolved receipts require it. A version directory
already present in an application directory is not replaced. To upgrade an
earlier 0.6.0 installation to the reissued package, choose both a fresh `--install-dir` and a fresh `--bin-dir` when staging and activating it;
use the resulting absolute CLI and explicitly replace the MCP registration with
the reported command. This does not switch a launcher in the old application
directory. The same-version 0.5.0 example in
[recovery and upgrades](docs/recovery.md#replace-an-existing-050-installation)
illustrates this procedure.

## Source checkout

```sh
git clone https://github.com/YuriyKrasilnikov/codex-session-gc.git
cd codex-session-gc
uv sync --locked
```

Run `.venv/bin/python -m codex_session_gc` in place of `codex-session-gc` below.
For cleanup, download and retain the qualified helper from the matching release
bundle, then pass its absolute path with `--helper`. A source rebuild with a
different binary digest requires separate qualification and a new matched release;
it is not an installation shortcut. See [native reconstruction and package
assembly](native/README.md), [architecture](docs/architecture.md) and
[Codex updates](docs/compatibility.md).

## License

The project is licensed under [Apache-2.0](LICENSE). [NOTICE](NOTICE) retains
upstream attribution. The `third_party` directory contains dependency notices and
their source index; these accompany source packages, wheels and release bundles.

## Diagnose compatibility

Observe the installed profile, supplied helper and exact database schemas before
investigating a Codex update:

```sh
codex-session-gc doctor --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native
codex-session-gc doctor --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native --json
```

The report also observes a named Guardian V3 board path under the selected home;
other roots and use of that file are not established. MCP `compatibility_status`
reports the same coverage. The report shows the raw installed profile SHA-256, source identity, expected and
observed helper digests, and each declared database's schema/migration result.
An absent optional database differs from a missing authoritative state database,
a mismatch, or an unavailable observation. Exit status is 0 when the supplied
helper and present databases match, 1 for a known mismatch or missing state, and
3 for incomplete observations without a known mismatch. Omitting `--helper`
leaves that observation unknown. `--max-read-bytes` and `--timeout-seconds`
control observation bounds using the existing execution defaults.

Doctor does not change user tables or histories, copy storage, create cleanup receipts,
launch the helper, or acquire application maintenance/writer ownership. Ordinary
SQLite read transactions can create or update WAL/SHM coordination files and use
SQLite locks. Results are separate observations, not a global snapshot or
permission to delete; execution still requires native ownership and fresh checks.
The source-support claim is separate from these local observations. Producer
identity supplied on the command line remains an unverified caller observation;
an unknown running binary origin is not inferred from a version string.
Doctor observes the installation's configured support selection. To compare an
explicitly imported record
against the current profile and helper, use the returned record and context
digests:

```sh
codex-session-gc doctor --home /absolute/codex-home \
  --helper /absolute/release/codex-session-gc-native \
  --support-install-dir /absolute/application-directory \
  --support-installation-id INSTALLATION_UUID \
  --support-record-sha256 RECORD_SHA256 --support-context-sha256 CONTEXT_SHA256 --json
```

All four support options are required together. A missing or changed selection
is reported unavailable; doctor does not substitute the bundled record. The
saved receipt records a past verification and is not fresh authentication or
cleanup authority. Local profile, helper and database observations stay separate.
See [compatibility](docs/compatibility.md) for the supported boundary.

## Inspect disk usage

The storage command provides a whole-home storage overview.

```sh
codex-session-gc storage --home /absolute/codex-home
codex-session-gc storage --home /absolute/codex-home --json --objects missing
```

The command shows logical regular-file bytes and filesystem-reported allocated
bytes. The totals include history directories, database files and sidecars,
packages, worktrees, cache, plugins, and other entries. Hard-linked names share
one contribution. The overview counts a symbolic link itself and stops at
other mount boundaries.

With `--objects`, page through physical history names using `--offset` and
`--limit`. Each CLI invocation makes a fresh observation. An owner marked
`missing` was absent from the complete SQL owner observation. The report shows
unknown associations and observation gaps explicitly. File and SQL observations
have separate intervals. Normal SQLite WAL coordination can create or update
sidecar files. The overview supports inspection. Cleanup uses separate selection and
confirmation commands.

Use `storage-diagnostics` to inspect observed problems and the relationships
behind them. A lookup by thread or rollout UUID shows its evidence, or a page of
candidates if several observed objects share the rollout UUID.

```sh
codex-session-gc storage-diagnostics --home /absolute/codex-home
codex-session-gc storage-diagnostics --home /absolute/codex-home --thread UUID --json
```

In Textual, choose **Problems** in **Storage** or open a history row to inspect
its evidence. In MCP, start with `storage_diagnostics` for the current storage
snapshot, then call `storage_diagnostic_subjects` or `storage_explain` with the
returned diagnostic ID. All pages of that ID share one observation. Coverage
identifies which sources were complete and where an absent row is inconclusive.

To inspect physical history providers, add `--providers` to
`storage-diagnostics`, choose **Providers** in Textual, or pass
`providers: true` to MCP `storage_diagnostics`. This reads bounded metadata
from history names in the selected snapshot. The report distinguishes
physical prefix dependencies, logical forks and attachments. An incomplete
provider observation leaves open the possibility of additional consumers.

## Browse and select

The browser opens with the largest work groups first. Works mode keeps expandable
context; Histories mode ranks matching histories across all works in a flat list.
Choose the ordering field and ascending or descending direction. Reordering keeps
selected IDs unchanged and never selects contextual parents. Each group shows its own
stored bytes, agent bytes and total across distinct physical histories, including
plain and Zstandard representations and pre/post-revert rollouts. Known observed
bytes are kept separately from an exact total: an incomplete observation shows
`≥known` and an unknown total. Sorting ranks the known observed amount; it does
not claim to order unknown actual totals. Equal known amounts put exact totals
before incomplete totals, then use the stable session ID. Wholly unknown amounts
stay last in both directions; exact zero is a value. Activity ordering also keeps
missing dates last. These are stored lengths, not promised recovered disk space. Shared providers and conditional reclaim remain unknown
until the complete cleanup preview. MAIN, ordinary agent, Guardian and
unknown source labels come from stored source metadata; a missing parent does
not make a history MAIN.

Filter by text, exact stored directory, archive state, last activity, stored-byte
bounds, history type and work group. Directory choices compare stored cwd strings
literally and case-sensitively, including punctuation and brackets; paths are not
resolved or normalized. Agents (all) includes ordinary agents and Guardians;
separate choices narrow to either source classification.
A minimum byte bound can be proved by the known lower bound; a maximum requires
an exact total. Both bounds apply together. Sort by total size, own size, agent
size or activity. The date matches each
history whose known last activity is strictly earlier than the selected UTC
instant. Group activity is shown separately. The initial date is visible and
editable; it does not select anything automatically.

Enter expands a group. Space toggles the focused matching history; Select matches
selects matching histories without selecting a contextual parent automatically.
Changing filters preserves selected IDs. Choose **Review selection** to review all
selected histories, including those outside the current filter, remove an
individual history or clear the selection. The view shows unresolved IDs if a
selected history is no longer present in the current snapshot. An invalid filter
leaves visible and hidden counts unavailable; the complete selection remains
available. Ordinary Refresh preserves the selected IDs and cannot add deletion
IDs. Rule selection retains its separate narrowing behavior. Selection sizes
separate known stored bytes from an exact total when observations are incomplete.
CLI preview and MCP preparation include a `selection_summary` with history count,
known and exact stored bytes, incomplete-history count and missing-ID count.

Preview reads scoped SQL metadata and bounded metadata headers across the managed
physical namespace, including orphan consumers. It does
not copy databases or read complete history bodies. Review the exact IDs, cutoff,
sizes and retention reasons. Type literal `DELETE` to dispatch once. Native
ownership, history-provider and current-state checks may still refuse or narrow
the conditional selection. A catalogue lifecycle label is not proof of closure.

Esc or Cancel stops and reaps the preview worker before dispatch. After dispatch,
the interface joins the owned execution and preserves its result and receipt.
For partial or unknown results, keep the receipt and reconcile; do not repeat the
original delete command merely because its reply was lost.

During execution, the terminal browser shows the operation UUID, elapsed waiting time,
the current root when known and returned root outcomes. Returned outcomes may
include refusal, partial or unknown results; they do not promise reclaimed space.
Native silence remains waiting. Progress is transient, so keep the receipt for
recovery even if the display closes.

The UI starts with no date filter; select exact histories to preview them. Enter
a UTC date to restrict eligibility, or clear it to return to exact-ID selection.
`ui --cutoff` sets the visible initial UTC boundary. `--receipt-dir` chooses the
durable receipt directory, which must be outside the selected Codex home. Its
default is the user's state directory. The UI requires an interactive terminal.

## CLI preview and cleanup

Use the matching wire 7 helper for the workflows below.
Choose a stopped session root and an explicit UTC cutoff:

```console
codex-session-gc plan --online --home /absolute/codex-home \
  --cutoff 2026-08-01T00:00:00Z --closed-work PARENT_UUID --json
```

The date above is an example. Repeat `--closed-work` for independent roots.
By default the requested set includes each root and its spawned descendants.
Repeat `--select-thread UUID` to request only particular histories instead:

```console
codex-session-gc apply --online --home /absolute/codex-home \
  --cutoff 2026-08-01T00:00:00Z --closed-work PARENT_UUID \
  --select-thread CHILD_UUID --helper /absolute/codex-session-gc-native \
  --receipt /absolute/new-cleanup.sqlite --json
```

Omit `--cutoff` only when supplying at least one `--select-thread`; that mode
requests exactly those IDs without an age filter. All other eligibility and
retention checks still apply. Omitting `--select-thread` considers the selected work's whole membership against
the cutoff and retention rules. The cutoff narrows deletion eligibility, not the
ownership scope. Retained descendants prevent selecting their cascading parent.
Unknown origin, age, archive state, missing history and ambiguous topology remain
visible as retention or refusal. Known MAIN and archive states are not automatic
policy exclusions; the native contract determines supported effects.

### Clean up an attachment and its source

Select the exact source history and preview it. The report lists observed
attachments retaining that source and shows the work root where it can be
resolved. Each attachment needs an explicit selection. Review and remove the
chosen attachments first. After verifying the first receipt and its exact
effects, open a fresh preview of the original source. A surviving attachment
or another dependency can still retain the source. Authorize its removal
separately and save a distinct receipt.

The CLI prints read-only `plan` commands for resolved histories. Each command
reads current storage independently. Compare the reported home device and inode
and review the work roots before applying. Textual lets you select attachments
from the source review and offers a fresh source preview after confirmed
attachment removal.

### Protect a history across cleanup runs

Use **Keep** for an exact history that should survive manual selection,
whole-work cleanup and saved rules in this Codex home. When a kept history
uses a shared history, the planner also preserves the data it needs.

```console
codex-session-gc keep set --home /absolute/codex-home --helper /absolute/codex-session-gc-native THREAD_UUID
codex-session-gc keep status --home /absolute/codex-home
codex-session-gc keep clear --home /absolute/codex-home --helper /absolute/codex-session-gc-native THREAD_UUID
```

In Textual, highlight a history and use `k` to set Keep or `u` to clear it.
MCP offers `keep_status` in both profiles and `keep_set`/`keep_clear` in the cleanup
profile. A mark applies to the selected storage home and becomes effective when the
matched helper confirms it. A later cleanup can refuse even if its preview
predates the mark. Clearing Keep allows a new ordinary review.

Use a Keep-capable installation for every client that deletes from this home.
Upgrade and restart any older cleanup processes first. Keep is in
`.codex-session-gc/keep.sqlite3` inside the selected home. Include this state
when preserving or restoring the home. Offline replacement with a valid older
copy can roll marks back.

### Reuse a cleanup selection rule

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

MCP `preview_policy` takes the same JSON object as its `rule` argument. To
refresh a prior evaluation, supply its `prior_ids` and, for an age rule, its
resolved `prior_cutoff`. Review the surviving IDs before separate exact
preparation and authorization. An independent manual preparation makes no
claim about whether those IDs still satisfy a rule. All cleanup uses current
Keep marks in the matched native helper.

Pass `--timings` to `plan` or `apply` to see elapsed time and observed work
counts. An interactive terminal shows the current measured stage while the
command runs. With `--json`, the final response includes a `timings` object.
Unreached stages are listed separately from stages measured at zero duration.
Helper round-trip time measures the caller's wait, including process handling.
Measurements are separate from selection, confirmation and saved receipts.

Textual shows the current stage while preview or cleanup is running. Preview
can report both caller wait and work measured inside its read-only subprocess.
For rule review, the total elapsed time includes refreshing the rule and
catalogue through the displayed ready, empty, error or cancelled result.
MCP clients that supply a progress token receive request-scoped notifications
with measured stages and counts. Worker elapsed time is contained within
caller wait. Missed notifications do not change the returned operation result.

Preview JSON contains `roots`, `selected`, conditional `deletions`, corresponding
`sizes` in stored bytes, `retained` reasons and `errors`. `physical_manifest` binds
every selected owner's actual representation, immutable rollout ID, path, stat,
header digest and independent history/fork metadata. `shared_retained_bytes`
counts distinct transitive providers outside the selected physical set;
`conditional_reclaim_bytes` is the selected stored total, not guaranteed disk
reclaim. `incomingReferencesComplete` records complete observed provider headers;
`closureCertified` remains false. These observations are not an atomic snapshot
or a certificate that writers have released ownership. Preview is read-only and non-executable. Apply takes fresh observations;
it does not execute a saved preview file. Guardian previews identify their historical
parent association. UI confirmation and MCP declarations bind that association; a
changed association is refused before dispatch. Direct CLI apply derives fresh facts.

Apply reports every requested root, selected subset, retained reason and native
outcome, including work never dispatched. Confirmed eligible work alongside a
skipped root produces a partial aggregate. When no selected history is eligible,
no helper or receipt is created. `--default-provider` defaults to `openai`;
individual stored providers are checked separately.

Cleanup results also summarize recorded removed files and their logical bytes
when the saved request and native result provide valid evidence. Partial or
unavailable evidence is shown explicitly alongside the operation outcome. The
reviewed logical byte total describes the recorded confirmation manifest when
available; execution may have been narrower. These figures are not allocated
blocks or reclaimed filesystem space. The report observation time is when the
receipt was read, not when a file was removed. JSON results include `effects`,
`reviewed_logical_bytes`, `observed_at` and `recommended_action`; effect counts
and bytes can be null when the evidence is unavailable.

## Results after interruption

Use only the saved receipt:

```console
codex-session-gc reconcile --online --receipt /absolute/cleanup.sqlite --json
```

Reconcile accepts no home, helper or selection override. It never sends another
deletion request or continues work that was not dispatched. Its scope is
`saved_journal_units`; roots skipped before receipt creation are outside that
scope. Original delivery outcomes and observed final states remain distinct.
Reconciliation may establish that targets are now absent without proving which
invocation removed them; a missing native result therefore remains unavailable
for recorded removal counts and bytes.

Completed current-format journal records can be displayed using their saved
metadata even after the qualified helper changes. A fresh observation of an
unresolved request requires the exact current profile and wire format. Retired
profiles and journal schemas are not converted or tried automatically.
`CONFIRMED_FINAL_STATE` means the selected effects were observed absent within
the declared bound; it does not attribute every effect to a particular invocation
or measure reclaimed space.

Plan exits 0 for an available conditional selection and 3 for unavailable facts
or an invalid selection. Apply and reconcile exit 0 for confirmed, 3 for refused,
and 4 for partial or unknown. Invalid arguments exit 2.

## Storage and resource contract

Catalogue reads metadata in a short read-only live-WAL transaction, closes it,
then walks active/archive names and obtains stat identities through safe directory
descriptors. Each catalogue observation owns one pool of at most eight workers.
Workers obtain full nofollow metadata through borrowed parent descriptors, in
chunks of at most 16 sibling names. At most eight chunks are outstanding; results
are reduced in enumeration order. Each batch settles before recursion or parent
descriptor closure, and the pool is joined before observation returns. Catalogue
teardown waits for this work. A blocked filesystem call has no finite completion
guarantee. Catalogue never opens history content. Filename ownership and immutable
rollout identity distinguish reverted histories and competing copies; ambiguous
objects are attributed to no owner's known subtotal. Missing namespace coverage
retains known lower bounds without inventing an exact total. SQL history mode is
reported as SQL metadata; physical lineage remains explicitly unknown. Filtering,
grouping and paging use detached metadata. Independent databases do not form one
global concurrent snapshot. Path checks reject observed invalid paths and changed
endpoint identities; they do not establish uninterrupted namespace ownership.

Preparation reads scoped metadata, selected effect keys and bounded first-line
physical headers. Native execution holds maintenance and writer/lifecycle ownership
of the whole root and all actual spawn descendants, including unselected siblings.
A busy member refuses that work before effects. Under retained ownership and
transactions, it checks the complete closure, walks bounded namespace headers to
protect retained providers, and revalidates schema, identities and exact SQL effects.
A spawn edge marked `Open` or `Closed` is relationship metadata, not evidence of
inactivity; a status-only change does not itself refuse cleanup. Unknown status or
an ambiguous parent refuses. Related selected-thread metadata updates and
dependency-reference publication
(for example, a new fork history reference) must finish before cleanup; acquiring a
writer guard does not independently certify their completion. Selected descriptors
remain open for the checks immediately before unlink. History bodies are not
scanned or hashed.

The native contract uses wire 7 and the exact bundled state schema
through migration 64, the qualified thread-history variants through migration
9 or 10, and the companion schemas. Its bounded path supports plain JSONL and Zstandard, legacy and paginated history,
and every observed pre/post-revert rollout belonging to a selected owner.
Historical physical metadata may differ from the current SQL provider or role;
the current header must agree with current SQL. Unsupported schema identities,
old wire versions and ambiguous competing representations refuse.
A selected Guardian requires matching SQL/header source identity, a valid historical
parent association and no incoming spawn edge. Its associated parent need not exist
or be closed; selecting that parent never implicitly selects the Guardian. Exact
selected-owner rows in `guardian_review_feedback` and `thread_read_receipts` are
deleted for both ordinary and Guardian histories; unselected opaque rows remain
untouched. Matched retained Guardians keep their existing physical writer guards.
See the [compatibility conditions](docs/compatibility.md#090-behavior) and the
selected assessment for the producer and history modes exercised.
The separate file-backed Guardian V3 board, custom internal controllers and
arbitrary direct ephemeral-library access are outside the qualified scope.

`--max-read-bytes` defaults to 256 GiB and `--timeout-seconds` to six hours per
collection or dispatch. These are cooperative limits, not memory reservations or
kernel completion guarantees. Database and selected rollout extents are admission bounds;
unrelated and retained body lengths do not become global rollout-size limits.
SQLite page reads use a cooperative deadline rather than exact I/O accounting.
Requests are limited to 16 MiB, first-line metadata to 1 MiB including its newline,
and combined native output to 1 MiB. Bounds do not expand automatically.

The separately built helper uses Rust 1.99.1 and Edition 2024. See
[native build instructions](native/README.md). A new binary requires qualification
and a matching bundled identity; an arbitrary successful build is not accepted.

## MCP

The stdio server exposes `compatibility_status`, `query_catalogue`, `session_details`, `prepare_cleanup`,
`apply_cleanup`, `cleanup_status`, `reconcile_cleanup`, and the storage overview tools. Register it with absolute paths:

Use the exact `mcp_argv` returned by activation when registering the server
with `codex mcp add`. It binds the installed release, chosen home, receipt
location, application directory and installation ID; registration changes the
client configuration. `compatibility_status` uses the configured support selection
when called without arguments. To compare an imported record, pass both `record_sha256` and
`context_sha256` to that tool. It reads within the startup installation scope;
clients cannot choose a filesystem path or a different installation. Selecting
another imported record takes effect on the next call without restarting.

For observation only, add `--read-only` to the server arguments. This mode exposes
`compatibility_status`, `query_catalogue`, `session_details`, `prepare_cleanup`, `cleanup_status`
and the storage overview tools.
Preparation returns a conditional report with `can_apply_via_mcp=false` and creates
no cleanup operation UUID, declaration or receipt. It needs no helper. Apply and
reconciliation tools are unavailable because both can write application data or
receipt evidence. Default mode retains the confirmed apply and reconciliation
tools. Read-only describes application data and receipt evidence; SQLite read
coordination may still use locks or sidecars.

Choose the home used by Codex when activating the installation. Starting the
server itself does not edit client configuration.
Reconnect the client to load changed server code. Ask for the largest project
groups, agents last active before a chosen date, or a preview for explicit IDs.
Query and details share a cached catalogue identity; explicit refresh replaces it.
`query_catalogue` accepts `cwd` for exact stored-directory equality and
`archive_state` values `archived`, `not_archived` or `unknown`. Its `scope` values
`ordinary_agents` and `guardians` narrow the existing combined `agents` scope.
These predicates combine with text, date, size and work filters on detached
metadata. `order_target=work` accepts `sort` values `total`, `own`, `agents` or
`activity`; `order_target=history` accepts `stored_bytes` or `activity`.
`direction` is `asc` or `desc`. The default is work/total/desc; invalid combinations
are refused. For the largest matching agents across works, use
`scope=agents, order_target=history, sort=stored_bytes, direction=desc`.
For the oldest matching histories in one work, combine its `roots` filter with
history/activity/asc. The response echoes `order` with `target`, `field` and
`direction`. Filtering and ordering cover the full matching history sequence before
pagination; `total_matches`, offsets and limits count histories in either mode. Contextual parents remain in group summaries and are not matching
histories unless their own facts match. Changing filters does not reread storage.
`prepare_cleanup` requires explicit `thread_ids`; its `cutoff` may be omitted or
null to request exactly those IDs without an age filter. A report with no deletion
candidates has no confirmation and cannot be applied.
When `attachment_cleanup` appears in the report, use its observed IDs to review
the attachments. Prepare the explicitly chosen attachments in a separate call.
After checking the saved first result and its exact effects, refresh the
catalogue and prepare the original source IDs with the new snapshot and the
original date policy. Review and authorize that new confirmation separately.
Read-only clients can inspect guidance and read saved status.
Preparation reads fresh scoped facts and returns a conditional report without a
journal or deletion. Pages contain at most 100 histories; preparation accepts at
most 200 distinct IDs per request. Larger selections can use the terminal UI.

Review the complete preparation report, then explicitly call `apply_cleanup` with
the unchanged string fields from `confirmation`: `operation_id` and `digest`.
The server retains the exact reviewed roots and candidate IDs, cutoff, startup
home identity, Guardian associations, physical manifest and qualified profile.
The client does not return filesystem integers or reconstruct the declaration.
An unclaimed confirmation expires when the server restarts; applying it then
returns unknown without dispatch. A matching saved receipt is observed only. Catalogue JSON uses
`stored_bytes` for an exact total or null, `known_stored_bytes` for the observed
lower bound, `physical_rollouts` for attributed objects and `physical_complete`
for complete membership. Work groups expose corresponding own/agent/total
known and exact stored-byte values plus incomplete-history counts. Initial
`physical_lineage` is `unknown`; shared-retained and conditional-reclaim values
are null until preparation.
The digest binds those inputs; it does not establish human consent. The helper
and receipt directory are fixed at server startup and cannot be chosen by tools.
The receipt directory must be outside the selected home. In cleanup-enabled mode,
without `--helper`, the server discovers the qualified helper using the same rules as Textual. If no helper
is configured or discovered, preparation returns a conditional report without
confirmation. Saved references show their prior outcome when a receipt is available.

In current source builds, open **Storage** in Textual for the same whole-home
overview. Use **Refresh** for a new observation and **Back** to return to your
work selection.

Both MCP capability modes expose `storage_overview` and `storage_objects`.
Call `storage_overview` to get totals and a `storage_snapshot_id`. Pass that ID
to `storage_objects` with an optional association filter, offset and page
limit. These tools use the server's configured home. A page stays tied to its
observation until a successful refresh replaces it.

Keep the operation UUID after cancellation, disconnect or a lost response. Read
`cleanup_status` or call `reconcile_cleanup` with that UUID. Reconciliation may
write observation evidence to the existing receipt and never dispatches deletion.
A duplicate apply observes the saved attempt; a different digest for a prepared
or saved operation is refused. A completed refusal before receipt creation remains
visible to apply and status in that server process. After restart, missing or
unreadable receipts mean unknown, including when an older call may still be preparing. Do not create a replacement operation to retry
an unknown deletion. Transport cancellation waits for owned backend cleanup;
receipts retain explicit unresolved lifecycle state when cleanup is unproven.

## Metadata and AI clients

Tools return metadata such as session titles, stored working directories, IDs,
timestamps, sizes, source/parent relationships and diagnostics. MCP sends these
results to its client; an AI client may include them in requests to its configured
model provider. Read-only mode limits mutations and does not redact metadata.
Do not publish raw cleanup receipts or conversation transcripts in public issues
or releases. Share only the minimal redacted diagnostic information needed.

`catalogue summary --home PATH` ranks matching catalogue histories by their exact
stored working directory. Use `--rank closed_agent_bytes` to rank observed closed
ordinary agents, and `--json` for counts, known bytes, incomplete counts and
nullable exact totals. Filters apply to histories before aggregation. The
summary is advisory and does not grant cleanup permission. The terminal project
summary and read-only MCP `catalogue_summary` offer the same breakdown; MCP
project keys are valid only with their originating catalogue snapshot.

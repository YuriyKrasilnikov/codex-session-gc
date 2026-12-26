# Architecture and ownership

A history can have stopped while another history still reads its data.
For example, a fork may refer to an earlier physical rollout even after
the source has reverted. A project filter can hide that fork. This is why
a catalogue match starts a review and why preparation checks dependencies
outside the visible rows.

For a procedure, follow [selection and cleanup](cleanup.md). For exact
effects, see [the contract](contract.md). If execution was interrupted,
[recover the saved attempt](recovery.md).

## Components and ownership

| Boundary | Source owner | Result and lifetime |
| --- | --- | --- |
| CLI arguments and output | `cli/main.py`, `closed_work_execution.py` | Explicit roots/subset/cutoff; one current protocol |
| Terminal browser | `cli/textual_console.py`, `console_tasks.py`, `console_display.py` | Filtered detached catalogue, reviewed intent and durable receipt path |
| MCP tools | `cli/mcp_server.py`, `execution/confirmed_operation.py`, `confirmed_declaration.py` | Cached browsing, fresh preparation and operation UUID-bound dispatch/status |
| Catalogue | `inventory/catalogue.py`, `metadata_walk.py`, `query.py` | Short read-only live-WAL transaction, then descriptor-relative metadata enumeration |
| Selection | `planning/closed_work.py`, `physical_lineage.py` | Pure explicit selection, retention and provider interpretation |
| Preparation | `execution/closed_work_facts.py`, `closed_work_request.py`, `physical_inventory.py`, `bounded_header.py` | Scoped facts, exact SQL row bounds and bounded namespace headers |
| Physical declaration | `execution/physical_manifest.py`, `parent_relation.py`, `selection_provenance.py` | Typed manifest and distinct spawn/Guardian relations |
| Dispatch and results | `execution/closed_work_apply.py`, `closed_work_operation.py`, `one_shot.py` | Exact qualified child, durable intent and unit result |
| Process ownership | `execution/launch.py`, `owned_launch.py`, `process_identity.py`, `transport.py` | Explicit child command/environment, blocked grant, observed incarnation and reap |
| Recovery | `recovery/journal.py`, `execution/closed_work_reconcile.py` | Append-only evidence; independent owned-process and selected-effect observation without replay |
| Effective operation state | `execution/operation_status.py` | One pure outcome projection over saved delivery, skipped work and current ownership settlement |
| Execution progress | `execution/progress.py` | Volatile operation/root events; producer never invokes or waits for the observer |
| Installation and provenance | `installation/` | Trusted external verifier, held artifact descriptor, staged release and explicit activation |
| Source support | `compatibility/` | Scoped support claim and separate local identity observations; recorded verification is not fresh authentication |

An imported support selection contains one installation ID and exact record and
verification-context digests. The store checks the selected installation and
reads the record under the same per-file bound and cooperative deadline as the
diagnostic observation. `diagnostics.py` compares the record with the current
profile and helper facts; it reports the saved verification context separately.
An unavailable selection stays unavailable and does not change the local facts
or select another record. Neither the saved context nor a matching comparison
authorizes cleanup.

## Catalogue resources

A catalogue observation owns at most eight metadata workers. Workers borrow parent
directory descriptors and process at most 16 sibling names per chunk, with at most
eight outstanding chunks. Results reduce in enumeration order. Each batch settles
before recursion or parent descriptor closure; the pool joins before return.
Detached metadata supports filtering, grouping and paging without holding SQL open.
Unknown membership retains known lower bounds rather than inventing exact totals.
`CatalogueQuery` owns the conjunctive source, archive and literal-directory
predicates and explicit work/history ordering. `CatalogueIndex` returns one
`CatalogueResult` with contextual groups and the authoritative ordered
`matching_histories`. MCP pages that sequence; Textual uses it directly for flat
history rows and retains expandable work context in Works mode. Neither adapter
rebuilds global order from grouped pages. Contextual totals remain complete. Filters do not reread storage; an
explicit catalogue refresh replaces their detached snapshot.

Project summaries reduce the catalogue's matched histories by literal stored
cwd, independently of contextual work groups. Their source and observed agent
status totals retain incomplete measurements. MCP keeps one ranked reduction per
catalogue generation and uses generation-bound project keys for exact drilldown;
these keys do not authorize cleanup.

## Confirmation and execution

Preparation is conditional. UI cancellation before dispatch joins its preview
worker. After dispatch the adapter joins the owned operation and preserves result
and receipt even if a transport response is lost. MCP fixes helper and receipt
location at startup; tools cannot substitute executable paths or receipt roots.
Textual requests a confirmation preview explicitly; ordinary observation allocates
no operation. Its worker binds the observed home identity, qualified profile and
exact selection to one operation UUID. The reviewed declaration travels unchanged
through confirmation into the shared execution mapping. Fresh execution checks
those identities and the reviewed physical/Guardian context before a receipt or
native dispatch. MCP transports only the operation UUID and digest strings;
the immutable declaration remains server-owned. Existing saved receipts supply
observation after restart; an unknown reference never reconstructs execution.
Completed pre-dispatch refusals remain available in process without implying a
durable receipt exists.

Initial rule matching and explicit rule refresh observe the catalogue without
preparing a physical plan. Carried review refreshes the rule against the prior
selected IDs and frozen cutoff, publishes the narrowed selection, then requests
one fresh confirmation for a valid nonempty result. CLI and MCP policy previews
continue to include a physical plan. Textual's total review timing includes the
rule and catalogue refresh through publication of its terminal result.

Closed-work scope and advisory ancestry queries accept initial lists of 500 or
more IDs while preserving their existing bounds and single-read semantics.
MCP startup selects an explicit observation-only or cleanup capability. The same
capability governs tool registration and apply/reconciliation service entry points.
Observation-only preparation uses the plain preview path without allocating an
operation or creating receipt evidence; saved status remains readable.
For imported support, startup also fixes the application directory and
installation ID. `compatibility_status` accepts only the record and context
digests within that scope. Omitting both observes the configured selection
by default. An explicit `source: "bundled"` compares bundled support without
changing the saved selection. Each call reads
the selected evidence afresh, so changing those digests does not require a
server restart or create a latest-record pointer.

The running GC package declares one version used by the CLI and MCP server.
MCP exposes it in `serverInfo.version` and `compatibility_status.gc_version`
for either capability and support selection. It identifies the responding GC,
not the supported Codex producer. Hatch uses the same declaration for source
and wheel metadata.

Execution accepts only the concrete local progress channel before effects. The
native request, profile and receipt formats carry no progress observer. Python
publishes one operation event and at most two events per processed root at existing
composition boundaries. Textual drains the volatile FIFO, retains returned root
IDs/outcomes in its scrollable display and calculates elapsed time locally.
There is no SQL/receipt polling, native percentage or new dispatch route. Observer
lifetime is independent of the owned backend; the existing result and join remain
authoritative if observation stops.

The native command is launched through the packaged `owned_launch.py` gate. It
first sends an exact versioned readiness frame and EOF on a dedicated pipe. The
parent bounds that wait by the operation deadline before observing the blocked
child's incarnation; readiness is neither identity nor a grant. The launcher
closes the readiness descriptor and then requires an exact grant within five
seconds before replacing its own process. The parent records the observed
incarnation before granting exec.
Identity includes marker, start ticks, namespaces, boot/procfs coordinate and UID.
Unreadable or changed observation coordinates are ambiguous, never proof of absence.
The launcher itself has no receipt access. The parent owns registration, fencing,
closure and child reaping; cleanup failure remains evidence alongside the primary
result. `transport.py` declares the complete child command and inherited descriptors.

Native code owns writer guards, namespace checks, database transactions and unlink
checks. Python owns admission, declaration and durable evidence; it does not
emulate native deletion. [Native build documentation](../native/README.md) describes
source reconstruction and the separate qualification boundary.

## Change boundaries

The release assembly consumes a separately qualified native component whose
helper, profile, native inputs and public qualification summary match pinned
identities. The component was built and qualified separately; the artifact workflow
assembles and attests release materials and does not compile the helper. Its
attestation describes assembly origin, not cleanup correctness or native rebuild
reproducibility. Bootstrap verification requires a separately trusted `gh` before
the downloaded installer is run.

The installer checks cumulative owned-tree growth and the free-space floor before
and after each environment subprocess, using one baseline across both subprocesses.
While a subprocess runs, it monitors the free-space floor. Temporary tree growth
that disappears before a boundary is not measured by the growth check.

Replace a module through its typed inputs/results and observable invariants.
A schema or helper change requires exact profile/effect and recovery validation;
a catalogue-only change does not authorize a new deletion route. Keep native
producer evidence attributed to its actual source/binary. Current module exports
and CLI parser define available interfaces. Follow [the update procedure](maintaining-compatibility.md)
for a Codex version change.

## History observations

`resources.history` is a library for explicitly selected work. Ordinary inventory
and cleanup never start a scan. The caller authorizes each source separately.
Supply `Metadata` for a single scoped experimental query or `Selection` for a
specific regular file in a trusted directory. Withholding either input denies
that read. Neither adapter discovers sources, broadens a query or falls back to
another representation. Selection compares device, inode, size, mtime and ctime
before and after reading. This detects changes without providing a snapshot.

A project declaration records intent. A legacy `patch_apply_end` or paginated
`item_completed` containing `FileChange` reports an attempt and patch outcome.
The outer completion alone says nothing about success. Missing or conflicting
status leaves the outcome unknown. Even a declined patch can leave changes.
A `PathChange` records a separately observed effect from an isolated operation.
Compare its generation, provider, turn, item and absolute path against every
candidate. Compare the operation too. For a move, a deletion on the old path
and a creation or overwrite on the new path are separate effects. One can
succeed without the other. Preserve conflicting candidates separately and
withhold corroboration when any conflict remains. No report establishes
current identity, authorship of a file's entire contents or removal rights.

Migration can rewrite a copied item's recorded thread ID to the destination.
Keep it separate from the original actor. Legacy, paginated and metadata reads
all require independently established turn owners. Omit ambiguous owners from
the provider map. Their records remain unattributed. Metadata supplies
nullable final counts, rename endpoints and sometimes an earlier command's
working directory. Never use that directory to resolve a relative patch path.
Within the same verified provider revision compare turn, original item, ordinal
and both path spellings before joining sources. Repeated coordinates remain
separate observations. A command outcome, generic tool invocation, missing
record or zero net change proves no path effect.

### Reading costs and coverage

Plain and Zstd JSONL scans include unrelated lines through the last requested
boundary. A complete scan requires all stored bytes and all decoded bytes.
Separate budgets cover physical and decoded input, each line or metadata result,
and page count. The Zstd decoder accepts concatenated frames with a maximum
64 MiB window. Cancellation is cooperative between reads, decompression steps,
lines and pages. The result includes read-ahead, the allowance at risk on a
failed call, and the last fully processed line or page. Malformed input,
truncation, unavailable sources, changed generations, unsupported extensions
and exhausted limits stop the scan. A completed scan can still contain
interrupted turns, incomplete patches or unavailable metadata.

The authorized metadata transport must bound each UTF-8 result before buffering
and supply its observed revision. Follow the same opaque cursor scope through
empty pages until null. Repeated cursors stop traversal. Result sizes exclude
server-side reads, transport framing and possible cache writes. Only projected
fields leave the reader. It emits no log messages and stores no prompts, patch
bodies, arguments, command output, tool responses or cursors.

### Stock client observations

In fresh Linux homes with an inert response provider, start a persisted thread
in each history mode with experimental support, workspace writes and approval
on request. Use one intercepted patch per turn. Record directory entries, sizes
and content digests before and after each turn independently. Create a one-line
file, move it while changing the line, add a second file then try to add a child
under the moved regular file in the same patch, and finally update an absent
file. Decline approval requests. Request metadata one record per page.

In both versions, calls `create`, `rename` and `partial` appeared on lines 13,
25 and 37 (paginated ordinals 12, 24 and 36). The first two completed. The third
reported declined for a patch listing both paths. The second file existed and
the child did not. The absent update had no patch completion. Replacing the
child addition with deletion of an absent file left neither a second file nor
a partial patch completion. The same reader decoded the retained event
projections from both experiments, including manual Zstd repacks. The table
covers the child addition case. Projection bytes exclude unrelated records.

| Stock Codex | History | Full JSONL bytes | Projected bytes | Projected Zstd bytes | Metadata |
| --- | --- | ---: | ---: | ---: | --- |
| 0.180.0 | legacy | 65,553 | 4,614 | 877 | unsupported |
| 0.180.0 | paginated | 68,257 | 5,119 | 968 | 2 pages, 922 compact result bytes |
| 0.178.0 | legacy | 65,555 | 4,615 | 889 | unsupported |
| 0.178.0 | paginated | 68,258 | 5,122 | 996 | 2 pages, 922 compact result bytes |

Both paginated queries reported a gap and returned the rename then the creation,
with net additions/removals 1/1 and 1/0. Earlier 0.178.0 trials with a restart
also returned ten records from a plain archive. An edit, move and edit yielded
two null count pairs followed by 1/1. Reverting another change left null pairs
while adding an empty file gave 0/0. Repacking that archive from 112,017 to
18,811 bytes left six turns unavailable to metadata. Loaded-thread lists
remained empty around restarted queries. Unchanged rollout bytes do not exclude
cache writes. These archive observations do not establish 0.180.0 archive
service behavior.

With 16 inert trailing turns both the 0.177.3 baseline and 0.178.0 returned
an empty page with continuation. The older baseline lacked file edit extraction.
Source comparison at 0.179.0 showed changes to prompt matching and summary
handling. Live execution output can lose move destinations and remap item IDs.
Hooks carry sensitive live inputs and responses and provide no historical
coverage. These observations confer no compatibility qualification.

### Selected history imports

The history import API accepts one absolute `path` and one `session` per
`history_import`. Grant `read_history`, `register`, the session and a root
containing that file. A protected Codex home can remain excluded from
registration and removal. Only canonical rollout names under
`sessions/YYYY/MM/DD` or `archived_sessions` qualify there. The live directory
date must match the filename. The filename owner and first session header must
match the selection. The registry directory, aliases through symbolic links and
multiply linked files are excluded. This exception applies only to history
import. No command discovers linked histories or opens a second source.

One call consumes a bounded batch. Optional `physical` and `decoded` byte
allowances each default to and cannot exceed 64 MiB. The JSONL record bound is
1 MiB including its newline. Returned byte counts include read-ahead. `parsed`
counts newly projected records. `boundary` counts confirmed complete lines and
`position` counts their uncompressed bytes. The reader commits observations and
the checkpoint together. A retry supersedes an abandoned import.
`history_cancel` takes the session and the same rights and invalidates the
outstanding batch without retracting previously committed events.

- Unchanged completed files require a generation check and zero body bytes.
  An unchanged partial plain file resumes at its confirmed offset.
- After an append, archive move or replacement the reader checks the prior
  prefix using a rolling digest over complete lines. For plain files,
  `verifying` reports a separate `verified_position`. Repeat the same request.
  The verification cursor belongs to that exact generation and decoder and
  cannot advance the confirmed event boundary. If one line cannot fit,
  `record_budget` requires larger byte allowances. An oversized line above the
  record bound remains a gap.
- Zstd retries decompress from the beginning and skip projection of verified
  records. If the prefix and a new complete record cannot fit, `replay_limit`
  preserves the previous checkpoint. Increase the allowance or explicitly
  select a separately authorized plain representation. A compressed prefix
  beyond the maximum cannot be resumed by repeating the request.
- A divergent or shortened prefix reports `changed` and resets the active
  cursor for a new explicit import. Old observations and range receipts survive.
  Byte-identical event prefixes and paths share one observation within a scope.
  Different prefixes remain distinct even when call IDs match. Original actors
  remain unknown without independent evidence.

Use `history_snapshot` with `read_history`, `observe`, the same project,
session and granted roots. During an import it returns the last committed
checkpoint and a running flag. Page events with `after` and request range
receipts with `ranges_after` starting at zero. Use the respective returned
continuations until null. The default limit is 20 and the maximum is 100.
Snapshots read zero history bytes. Check coverage and gaps before independent
session cleanup. A later import of a missing source reports `unavailable`.
Removing the session does not remove minimal event links, source coordinates
or prior gaps. Imports never restore a cleared project description and cannot
establish a current file version or cleanup authority.

A complete read describes the selected byte stream only. The snapshot reports
`attribution` as `unverified` and keeps the recorded thread distinct from the
unknown original actor. Absolute edit endpoints must be within the granted
roots and outside protected service directories. An unauthorized endpoint
withholds the entire edit, including its rename partner. Relative names remain
unresolved. Returning an absolute endpoint rechecks aliases using filesystem
metadata. If an alias makes a visible page unsafe, the reader refuses that page.
Each retained range includes its gap count. Check `prior_incomplete` and earlier
range receipts even when the newest generation is complete. Reimporting an
unchanged complete generation leaves the existing range revision intact.

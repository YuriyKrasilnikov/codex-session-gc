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

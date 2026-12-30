# Supported cleanup contract

The supported operation removes an explicit set of stopped histories while unrelated
Codex work continues. CLI, Textual and MCP use the same selection and native
execution boundary. Age is an operator-supplied filter, never evidence of inactivity.

[Review a selection](cleanup.md) · [Connect MCP](mcp.md) ·
[Interpret a saved result](recovery.md#interpreting-outcomes-and-changing-versions) ·
[Trace implementation ownership](architecture.md)

## Selection and retention

The caller supplies either an explicit UTC cutoff or a nonempty exact set of thread IDs.
The exact-ID policy omits the age threshold only; unknown or changed activity and
all ownership, closure, dependency, and selection guards still retain or refuse work.
With a cutoff, known last activity must be strictly
before that instant. MAIN histories and archived histories may be selected when
the qualified native contract supports their exact effects. Unknown origin, age,
archive state, missing history and ambiguous topology retain or refuse affected
work. A catalogue lifecycle label does not establish current inactivity.

A work root normally includes its spawn descendants. An explicit subset selects
only the declared histories. A retained descendant protects a cascading parent.
Guardian historical association is separate from spawn ownership: selecting a
parent does not select its Guardian, and a selected Guardian need not select,
close or even find its associated parent. Its SQL/header source and association
must agree, with no incoming spawn edge.

Physical ownership, spawn ownership, logical fork provenance and immutable
history-provider references are distinct. Retained consumers protect their required
providers, including pre-revert immutable rollout IDs. A removed consumer does
not implicitly select its provider. Logical fork provenance alone is not a
provider dependency. Unknown or conflicting relations are never repaired in storage.

An attached thread is a separate relationship. An attachment to a selected source
retains that source; inconsistent or unresolved SQL and header attachment facts
refuse affected cleanup. An attachment does not select its source or child.

Keep applies to an exact history ID in the selected home. Preview retains marked
IDs before propagating attachment, cascading ancestor and provider retention.
The matched native helper serializes setting and clearing a mark and committing
cleanup under the rollout maintenance lock. It checks current marks against
each unit before destructive effects, including a mark written after review.
On a lost Keep reply, inspect its observed status. A new delete request still
requires its own explicit authorization.

## Clean up an attachment and its source

The `attachment_cleanup` report describes observed children and their
work roots. Discovery grants no authority to delete an attachment.
[Review the attachment and source separately](cleanup.md#clean-up-an-attachment-and-its-source).

## Protect a history with Keep

The mark belongs to a history, independent of project filters and rule
membership. [Set, inspect or clear a mark](cleanup.md#protect-a-history-with-keep).

## Saved selection rules

A version 1 rule combines predicates with logical AND. Use a nonempty
`cwd`, a nonempty list of unique `work_roots`, `history_kind`, `agent_status`
or an age predicate. At least one predicate is required. Duplicate JSON keys
and unknown fields are invalid.

- `history_kind` accepts `all`, `main`, `agents`, `ordinary_agents` or `guardians`.
- `agent_status` accepts `closed`, `open` or `active` and limits the result
  to ordinary agents. Omit `history_kind` or set it to `ordinary_agents`.
- `before` takes a timezone-aware ISO timestamp. `older_than_days` takes a
  positive integer. The two are mutually exclusive.

[Evaluate a rule and review surviving IDs](cleanup.md#saved-selection-rules).

## Observation and confirmation

Catalogue reads detached SQL metadata and filesystem names/stats without opening
history content. Preparation reads fresh scoped SQL effects and bounded first-line
headers throughout the managed physical namespace, including orphan consumers.
It does not copy databases or scan/hash history bodies. Independent databases
and filesystem observations are not one global atomic snapshot.

An exact stored-byte total is distinct from its observed lower bound and from
allocated or reclaimed space. Incomplete observations expose unknown totals;
conditional reclaim is a selected stored-byte estimate, never measured recovery.

Catalogue predicates apply to each history's stored source, archive state and cwd.
Exact cwd matching is literal and case-sensitive, with no path resolution or
normalization. The combined agents scope includes ordinary agents and Guardians;
narrower scopes distinguish their stored source classifications. Full work context
and its byte totals remain visible when only a child matches. A contextual parent
does not become selected automatically. Filters reuse detached metadata and keep
unknown totals distinct from known lower bounds.

Ordering targets either work groups or individual matching histories. Work metrics
use complete contextual groups, including histories excluded by filters. History
ordering is global across works. Both directions order known byte bounds or known
activity dates before unknown values; exact zero remains a value. Equal numeric
values prefer complete observations, then ascending UUID. Adapters consume the
same complete ordered history sequence before pagination. Reordering preserves
selected IDs and cannot add context to the selection.

The selection view projects every selected ID from the current catalogue snapshot,
including IDs outside the current filter and IDs no longer resolved by the
snapshot. It permits removal of an individual ID or clearing the selection.
An invalid filter makes visible and hidden counts unavailable, not zero. Ordinary
refresh preserves selected IDs; rule mode retains its separate narrowing behavior.
Selection totals distinguish exact bytes from known lower bounds and avoid counting
the same physical object twice. Preview receives the selected IDs, not additional
context rows.

### Read a selection report

| Field | Interpretation |
| --- | --- |
| `selected`, `roots`, `cutoff` | Requested IDs, work context and time boundary. A null cutoff uses the exact IDs. |
| `deletions` | Conditional candidates after retention checks. |
| `retained` | Each retained ID with a reason and, when available, the ID that explains it in `witness`. |
| `physical_manifest` | Observed targets for the candidates. |
| `conditional_reclaim_bytes`, `shared_retained_bytes` | Estimated candidate bytes and bytes in shared physical providers that must stay. |
| `errors`, `closureCertified`, `executable` | Check errors before proceeding. A preview cannot certify closure or execute. |

For example, selecting a provider while an unselected fork still needs it
can place the provider in `retained` and leave `deletions` empty. Removing
the filter that hid the fork does not change its physical dependency.

### Bind an execution request

Preview is read-only and non-executable. Apply observes fresh facts rather than
executing a saved preview. Textual and MCP confirmation bind the home identity,
exact qualified profile, operation UUID, cutoff, roots, selected IDs, physical
manifest and Guardian associations. Textual carries the declaration from its
reviewed preview through literal `DELETE`; ordinary read-only previews allocate
no operation. Changed home/profile identities or Guardian associations refuse
dispatch. A declaration digest does not establish human
consent; the caller must explicitly authorize cleanup. MCP returns a
`confirmation` containing only the operation UUID and digest strings. Apply takes
those two fields and resolves the immutable server-held declaration. It accepts
no full declaration. After restart an unclaimed reference cannot dispatch; a
matching saved reference observes the existing receipt only.

Direct CLI apply creates its binding from fresh facts before creating a receipt,
without an additional confirmation step or a saved-preview input. Its response
preserves the caller's original requested histories and retention reasons. The
receipt records the admitted execution scope: only the exact eligible candidates
enter its selected and requested execution sets. Reconciliation observes that
saved scope without repeating deletion.

MCP `--read-only` exposes browsing, conditional preparation and saved status.
Preparation allocates no cleanup UUID, declaration or receipt and returns
`can_apply_via_mcp=false`. Apply and reconciliation are refused, including direct
service calls; reconciliation can append receipt evidence. Default MCP mode also exposes the Keep mutation tools.
See [MCP access](mcp.md#choose-access) for the complete tool list. This capability prevents application data and evidence
mutations; it does not exclude SQLite's read coordination through locks or
sidecars.

Compatibility diagnosis can compare an explicitly selected imported support
record with the currently observed profile and helper. The saved installation
receipt records where verification was performed; it is not fresh signature
verification, a proof of the running producer, or authority to delete. An
unavailable selected record is not replaced by the bundled record. MCP clients
may select only record and context digests within the installation fixed by the
local server operator.

## Native execution

The qualified native contract uses wire 7 and the exact bundled state,
thread-history and companion schemas. Consult the [compatibility conditions](compatibility.md)
for the selected release, producer, environment and history modes.

Related selected-thread metadata updates and dependency-reference publication
(for example, a new fork history reference) must finish before cleanup. Acquiring
a writer guard does not independently certify their completion. A lifecycle
label or age does not establish inactivity. Each affected rollout, SQLite and
log location must be on a qualified local filesystem. NFS, cross-host coordination
and concurrent offline replacement are outside the scope.

Only the separately qualified native helper mutates session storage. It must
match the bundled binary digest, wire format, exact schemas and migrations.
Unsupported identities refuse; rebuilding does not qualify a binary. There is
no automatic migration, alternate schema or retired-wire fallback.

The manifest binds every selected representation, immutable ID, path, full stat,
header digest and independent history metadata. Current SQL pointer/provenance
must resolve to exactly one current physical member. A plain SQL pointer may
resolve to its same-ID compressed representation. Historical members keep their
own provider/role values. Duplicate representations and unresolved nonempty
namespace objects refuse. Unrelated definitely empty regular files are preserved.

Execution acquires the maintenance lock and writer/lifecycle ownership for the
root and every actual spawn descendant in deterministic order. A busy member,
including an unselected sibling, refuses that work before effects. Under retained
ownership and transactions it checks the complete closure and unique expected
parent, then revalidates current identities and exact row effects. A spawn edge
may record either `Open` or `Closed`; a status-only transition does not authorize
or refuse deletion. Unknown status, a missing, multiple or wrong parent, changed
topology or row incidence refuse. Row-ID bounds do not freeze status bytes.
Selected descriptors remain open through final pre-unlink checks. Retained
provider owners remain guarded. Late rows, changed pointers/stat identities and
expanded physical sets refuse before unapproved effects. Effects may narrow the
requested set; they may never widen it. No Python precheck substitutes for native
revalidation. Direct SQL deletion and ad hoc filesystem cleanup are unsupported.

Exact selected-owner state, history, queue, memory and applicable board effects
are bounded by the bundled profile. Opaque unselected values remain unchanged.
Multi-database/filesystem completion is not atomic; uncertain commit evidence
produces an unknown outcome rather than a rollback claim.

## Results and limits

Terminal-browser progress reports the operation UUID, local monotonic elapsed time and
root boundaries actually observed by Python. A returned root outcome can be
confirmed, refused, partial, unknown or not dispatched. It is not a percentage,
reclaimed-byte measurement or whole-operation success certificate. Native silence
remains waiting. Progress is volatile and cannot replace the final report or
receipt; losing its observer does not cancel or repeat execution.

Confirmed, refused, partial and unknown remain distinct. A confirmed unit followed
by a skipped/refused unit can produce a partial aggregate. No eligible selected
history means no helper dispatch or receipt creation. Reconciliation observes
saved launch ownership and dispatched-unit effects; it never repeats deletion or
continues undispatched work. CLI and MCP share one effective outcome projection:
a unit without a recorded request is `not_dispatched` at observation time; a
recorded request without a terminal outcome or definitive reconciliation remains
`unknown`.
Ownership can be reconciled after all unit results are definitive, without changing
original delivery or shutdown evidence. See [recovery](recovery.md).

Limits are cooperative: the defaults are 256 GiB and six hours per collection or
dispatch; requests are at most 16 MiB, decoded first-line headers at most 1 MiB
including newline, and combined helper output at most 1 MiB. SQLite deadlines do
not count exact physical I/O. A blocked filesystem call has no finite completion
guarantee. History-body integrity, business success, an empty runtime heap and
perpetual absence of later auxiliary rows are not guaranteed. See [compatibility](compatibility.md).

Wire version 7 carries a required tagged age policy. `before` carries a canonical UTC
cutoff; `exact_ids` carries the sorted unique approved per-unit ID ceiling. Deletion
remains bounded by that ceiling and the reviewed physical targets. An empty admitted
selection is advisory and creates no receipt.

## Resource access decisions

Resource clients require a project context established by a trusted local
operator at launch. The grant names an actor and project, a revision, permitted
roots and independent rights to observe, read selected histories, register,
change protections, administer registry data and remove resources. A project
identity is independent of a checkout. A supplied path, project name or session
ID can only narrow a grant. The host must establish a current session before a
current-session selector is usable. A missing context grants nothing.

The grant source must reflect revocation to every participating process and use a
new revision for every change, including a new grant after revocation. Each
request revalidates the bound revision. A cursor is local to its issuing policy,
bound to that context and the issued query, and becomes unavailable when the
grant changes. The in-memory access policy keeps its cursors and reference
tokens local to a process. The registry persists its own cursors across launches.
Operation receipts require separate durable storage and authorization.
Reference resolution rechecks both the grant and object visibility. Clients
must filter visibility before search, ordering, totals and pagination, and must
use the same policy for diagnostics and operation status. A protection or
consumer unknown to the requester can block removal without identifying that
consumer. Existing session and MCP registrations receive no resource grants by
virtue of this contract.

The launch configuration must explicitly supply all service locations, including
session storage, rollout image database, database and log roots, registry,
receipts and temporary state. Removal checks reject paths within those locations and conservatively refuse
any candidate with multiple hard links, without scanning service contents.
No Codex home is required for a manifest.
These checks observe current filesystem state; they do not establish a safe
removal boundary against independent changes. Participating clients must
coordinate access changes and protections with the eventual executor. A process
running under the same operating-system account can act outside this protocol;
this contract is not an operating-system isolation boundary.

## Shared resource registry

Use one local SQLite database for participating projects. Keep its directory
private and separate from managed output. Initialization reserves the database
directory and every additional service root. The application checks schema
version 1 on open and refuses unknown versions. Opening an existing registry
does not create a replacement.

The registry uses the application's qualified SQLite engine. Writes use
`BEGIN IMMEDIATE` to order the grant check, observations and decisions with
other participating processes. A resource query uses read transactions. It builds its result in one read snapshot, then checks the grant and visible registry
in a final read snapshot before returning it. Changes after that final snapshot
may still occur. This check does not change the version 1 registry format. A write
saves the project-scoped request key,
digest of the normalized action and input, result and record changes in one
transaction. After a lost response, repeat the same action with identical data
and key. A changed request needs a fresh key. Grants, replies, claims, events
and decisions survive process restarts and SQLite index rebuilds. Corrections
append events and update current fields. These records have no automatic expiry.

A registration links an address to a resource and an observed version. The
version derives from device, inode, size, modification time and metadata change
time. This identifies a metadata observation and cannot establish byte equality.
Registration records the manifest claim and a separate observation without
reading file contents. An event can describe intent, a tool result, a claim or
an observation. Its observation time can differ from the reported occurrence
time. A report of deletion alone cannot establish the current state of a file.

The first registering project takes storage responsibility. A second project
can register the same live version and independently record use or Keep.
Releasing one task leaves other obligations intact. A dependency protects its
target until the source project unlinks it. Responsibility remains with the
original project until the recipient registers the version and accepts the
transfer. Successor proposals and disputes preserve independent claims. Due
dates, candidate flags and replacements never initiate cleanup.

A registry cursor binds the actor, project, grant revision, query and page
size. Relevant changes invalidate it. When a cursor becomes unavailable,
restart with the original query and no cursor. Even an observation request can
write pagination state, so the local service needs database write access.

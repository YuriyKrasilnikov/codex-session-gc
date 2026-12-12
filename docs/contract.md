# Supported cleanup contract

The supported operation removes an explicit set of stopped histories while unrelated
Codex work continues. CLI, Textual and MCP use the same selection and native
execution boundary. Age is an operator-supplied filter, never evidence of inactivity.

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

Preview the exact source history. The report identifies observed attachments
that retain it and their work roots. Select and review the chosen attachments
explicitly, then authorize their removal separately. Check the first receipt and
its exact effects before preparing a fresh preview of the original source. A
surviving attachment or another dependency can still retain it. Authorize source
removal separately and use a distinct receipt.

The CLI supplies read-only `plan` commands for resolved histories. Each reads
storage independently. Compare the reported home device and inode and review
work roots before applying. In Textual, enter the chosen observed child IDs in
the source review and choose **Preview chosen children**. After confirmed
attachment removal, choose **Fresh source preview**. In MCP, inspect `attachment_cleanup`, prepare the chosen IDs in a
separate call, then refresh the catalogue and prepare the original source IDs
with the original date policy. Review and authorize each confirmation.

## Protect a history with Keep

Use the matching helper to set or clear a mark for an exact history ID. Status
reads the marks in the selected home.

```sh
codex-session-gc keep set --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native THREAD_UUID
codex-session-gc keep status --home /absolute/codex-home
```

To explicitly remove protection from that history, clear its mark.

```sh
codex-session-gc keep clear --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native THREAD_UUID
```

In Textual, highlight a history and press `k` to set Keep or `u` to clear it.
MCP exposes `keep_status` in both modes and `keep_set` and `keep_clear` in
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

MCP `preview_policy` takes the same JSON object as its `rule` argument. To
refresh a prior evaluation, supply its `prior_ids` and, for an age rule, its
resolved `prior_cutoff`. Review the surviving IDs before separate exact
preparation and authorization. An independent manual preparation makes no
claim about whether those IDs still satisfy a rule. All cleanup uses current
Keep marks in the matched native helper.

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
service calls; reconciliation can append receipt evidence. Default MCP mode keeps
both tools available. This capability prevents application data and evidence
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

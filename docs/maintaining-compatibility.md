# Maintaining compatibility after a Codex change

Use this guide to assess a producer change. To check an installation,
see [compatibility observations](compatibility.md#read-only-compatibility-observations).

[Source comparison](#compare-source-and-prepare-a-scoped-assessment) ·
[Witnesses](#run-a-bounded-witness) · [Support record](#prepare-a-support-record) ·
[Publication](#publish-and-verify-an-assessment) ·
[Build and CI](#package-construction-and-ci-acceptance) ·
[Receipts](#profile-identity-and-receipt-consumers)

## Decide what needs qualification

1. Record `codex --version`, the installed executable identity and the exact storage
   schemas/migrations. Read only the necessary schema and metadata from real
   storage; use disposable homes for mutable experiments.
2. Compare consumed storage/source changes with the qualified contract. Trace
   affected board/state/history schema, serialization, compression/materialization,
   revert/provider identity, writer locks and transaction effects through observation,
   native execution and reconciliation. A read-only `plan` is conditional output,
   not a complete schema or lifecycle qualification certificate.
3. Reuse producer witnesses only when the consumed APIs and serialized fields are
   unchanged. Add behavioral cases for affected boundaries. A new Codex version
   alone does not require rebuilding all native source.
4. Reconstruct and build a separate helper candidate when execution changes require
   it; follow [native build and qualification](../native/README.md). Run the native
   contract/physical cases and affected Python tests, preserving the exact input,
   toolchain, artifact, outcome and scope of each observation.
5. Authorize a new helper digest/schema in the bundled contract only after its
   qualification is complete. Then build a wheel from the source distribution and
   assemble a matched bundle using the documented release command. Validate the
   installed CLI/UI/MCP outside the checkout before publishing the new artifacts.
6. Keep validation of an unchanged execution contract outside its raw JSON profile.
   Follow the byte-identity and receipt transition below whenever the profile changes.

### Compare source and prepare a scoped assessment

The comparison tool reads Git objects from an existing local repository; it does
not fetch source or authenticate an installed Codex executable. Obtain the
baseline and target commits independently, and choose boundaries that describe
the contract and its witnesses. `tools/compatibility/current-boundaries.json`
is bound to the baseline, raw profile and native-input identities it declares;
it is not a general set of exclusions for other baselines. Review and update a
separate declaration when those identities or the consumed boundaries differ.

From this checkout, set `SOURCE_REPOSITORY` and `TRUSTED_GIT` to absolute paths,
`BASELINE_COMMIT` and `TARGET_COMMIT` to full commit IDs, and `BOUNDARIES` to an
absolute declaration path. Set `PROFILE_SHA256`, `NATIVE_INPUTS_SHA256` and
`HELPER_SHA256` to the exact qualified execution identities. The following
example uses the current six source roots and explicit finite limits; revisit
the roots and bounds for the source being assessed:

```sh
compare_source() {
  PYTHONPATH=src .venv/bin/python -m tools.compatibility \
    --git "$TRUSTED_GIT" --repository "$SOURCE_REPOSITORY" \
    --baseline "$BASELINE_COMMIT" --target "$TARGET_COMMIT" \
    --boundaries "$BOUNDARIES" --profile-sha256 "$PROFILE_SHA256" \
    --native-inputs-sha256 "$NATIVE_INPUTS_SHA256" --helper-sha256 "$HELPER_SHA256" \
    --workspace codex-rs/Cargo.toml \
    --cargo-root codex-rs/state/Cargo.toml \
    --cargo-root codex-rs/thread-store/Cargo.toml \
    --cargo-root codex-rs/rollout/Cargo.toml \
    --cargo-root codex-rs/protocol/Cargo.toml \
    --cargo-root codex-rs/message-board/Cargo.toml \
    --cargo-root codex-rs/core/Cargo.toml \
    --max-cargo-nodes 12000 --max-cargo-edges 30000 --max-cargo-reads 12000 \
    --max-cargo-bytes 268435456 --cargo-seconds 180 \
    --max-objects 12000 --max-object-bytes 268435456 --object-seconds 180 \
    "$@"
}
compare_source > "$REPORT"
sha256sum "$REPORT"
```

Use a new, controlled output path for `REPORT`. The report records exact changed
objects and observed Cargo inputs, and remains conservative when a bound, input,
caller, generated source or dependency cannot be established. Review the actual
consumers and effects, including creation, fork, resume, publication and database
ownership. Give every changed object and each reported gap an evidence-backed
disposition within the stated scope; do not infer irrelevance solely from a path,
file type or a missing search hit. Keep the report, evidence and their identities
together. A successful comparison does not prove an installed binary's source.

Prepare the strict `codex-session-gc-impact-assessment-v1` JSON described by
`tools/compatibility/decision.py`, binding the exact report, commit pair, observed
source closures, helper, profile and native-input identities. Its scope, review
source, changed-object and boundary dispositions, gap dispositions and evidence
are supplied claims. Evaluate it using the same inputs and limits:

```sh
compare_source --assessment "$ASSESSMENT" > "$DECISION"
```

Use a new controlled path for `DECISION` and retain both outputs. The tool
reobserves the source and returns `unknown` if bindings or required coverage do
not match. `reviewed_same_execution` means the supplied scoped assessment says
the existing execution contract remains applicable; it does not authenticate
that review, verify the running producer, or authorize cleanup. The raw source
report can remain `UNKNOWN` while a separately reviewed scoped assessment
reaches that result. An unresolved relevant effect remains unknown or requires
review; an execution change requires the corresponding implementation and new
qualification.

### Run a bounded witness

There is no witness command-line wrapper. The maintainer API in
`tools/compatibility/witness.py` accepts a strict `WitnessSpec` and an explicit
helper and optional fixture. Declare the selected cases and report format, the
exact source-file envelope with digest and size, helper/profile/native-input
identities, script arguments, and finite `seconds`, `output_bytes`,
`scratch_bytes` and `free_floor_bytes`. The parser checks the declaration and
the runner checks its declared inputs before and after execution. The source
envelope describes the supplied files; it does not prove complete dependency
coverage or authenticate the supplied review. See
`tools/tests/test_compatibility_witness.py` for the declaration shape.

The following invokes one already prepared declaration. Set all paths to absolute
paths, `HELPER_BYTES` to the qualified helper size, and `FIXTURE` to the declared
fixture path or `-` when the declaration has no fixture. `RECEIPT` must not exist.
`SOURCE_ROOT` is this project's checkout, and `TRUSTED_PYTHON` is the Python
executable for its prepared environment:

```sh
PYTHONPATH=src .venv/bin/python - "$SPEC" "$SOURCE_ROOT" "$HELPER" \
  "$HELPER_BYTES" "$FIXTURE" "$TRUSTED_PYTHON" "$RECEIPT" <<'PY'
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import sys

from codex_session_gc.artifacts import ArtifactIdentity
from tools.compatibility.witness import WitnessInputs, parse_spec, run_witness

spec_path, root, helper, helper_bytes, fixture, python, receipt = sys.argv[1:]
with Path(spec_path).open("rb") as source:
    spec = parse_spec(source.read(1024 * 1024 + 1))
inputs = WitnessInputs(
    Path(helper), ArtifactIdentity(spec.execution.helper_sha256, int(helper_bytes)),
    None if fixture == "-" else Path(fixture),
)
result = asyncio.run(run_witness(spec, Path(root), inputs, Path(python)))
with Path(receipt).open("x", encoding="utf-8") as output:
    json.dump(asdict(result), output, sort_keys=True)
    output.write("\n")
PY
```

The runner uses an owned disposable home and checks the expected terminal cases;
failed, missing, skipped, truncated or over-budget cases do not become positive
evidence. A receipt records the observed input and report identities, not an
authenticated source review or permission to delete. Resource and deadline
limits are cooperative around filesystem and process operations.

### Prepare a support record

Use the source comparison and relevant witnesses to document the exact target
source, report digest, execution identities, evidence, conditions and remaining
gaps. If the execution contract changes, qualify the affected implementation
and build a matched release before claiming support for the new contract.

#### Add an assessment for a published release

When the qualified execution contract still applies, publish a separate
catalog record. Leave the released bundle, its raw profile and the source
tree's bundled `support.json` unchanged. For example, [GC 0.9.0](compatibility.md#090-behavior)
bundles an assessment for Codex 0.177.1. Catalog revision 3 also lists
Codex 0.177.3 under that same GC manifest with its own record and qualification.

1. Find the exact distribution by `manifest_sha256` in
   `compatibility/catalog.json`. Check its GC source and helper, profile and
   native input digests against the release. Use those execution identities in
   the new record. Set its target to the assessed repository, ref and commit.
2. Compute the SHA-256 and byte length of the final JSON. Store those exact
   bytes at `compatibility/records/<sha256>.json`. Preserve existing files
   under their original digests. Add the new digest and size to `records`
   in the catalog.
3. Add the decision under that distribution's `decisions`. Bind the exact
   target and `record_sha256`. A positive decision uses `state: "supported"`,
   `reason: null` and a complete `supported_within_scope` record. Supply the
   qualification report digest and scope in `qualification`. Check this
   evidence separately from the record's own `report_sha256`. The two digests
   can differ.
4. Increase the catalog revision. Preserve earlier distribution identities
   and target decisions. For a changed decision, follow the
   [correction or withdrawal procedure](#correct-or-withdraw-a-decision).

From the checkout root, set `PREVIOUS_CATALOG` to the absolute path of the
independently authenticated preceding published catalog. Check the candidate
against that snapshot with the same input reader used by publication.

```sh
PYTHONPATH=src .venv/bin/python - "$PREVIOUS_CATALOG" <<'PYTHON'
from pathlib import Path
import sys

from codex_session_gc.compatibility.catalog import parse_catalog
from tools.compatibility.publication_candidate import load_candidate

previous = parse_catalog(Path(sys.argv[1]).read_bytes())
candidate, records = load_candidate(Path.cwd(), previous)
print("revision", candidate.revision, "records", len(records))
PYTHON
```

This checks the transition, listed record bytes, targets, execution identities
and supported claims. Review the intended decision in the diff as well.
The reader cannot authenticate the preceding snapshot, establish the truth
of a qualification or authorize publication.

#### Change the bundled assessment for a future build

For a new bundle, author `src/codex_session_gc/compatibility/support.json`
against that build's qualified execution identities. Set `RECORD` to a new
absolute output path in an existing directory. Validate and copy the bundled
source bytes with the release tool.

```sh
PYTHONPATH=src .venv/bin/python -m tools.support_record --output "$RECORD"
```

Retain its reported SHA-256 and size. This command reads only the bundled
record. It leaves the catalog and post-release records unchanged. Follow
[package construction and CI acceptance](#package-construction-and-ci-acceptance)
for the new build.

Earlier individually verified release assets remain available for
[explicit import](compatibility.md#inspect-an-individual-release-asset).
A saved verification receipt cannot authenticate a signature afresh or
establish the origin of an installed Codex binary.

## Publish and verify an assessment

Use the repository's `compatibility.yml` workflow on the main branch. Check
preparation against the release and publication history, verification of the
staged digest, attestation of the catalog, predeployment validation and
readback of the deployed generation. If deployment or readback fails,
establish which revision is actually live before preparing another change.
Verify the [installed client's exact-version lookup](compatibility.md#selecting-an-assessment)
and compare the displayed distribution and target with the signed decision.

### Resume a pending publication

A push that introduces one unreleased build can finish preparation with
**Admission pending**. The job exits unsuccessfully so the skipped signing
and publishing jobs cannot be counted as delivery. Dispatch the main
workflow with both `assembly_run_id` and `assembly_run_attempt` from the
successful main push that qualified and attested that exact build. Check
the candidate source, manifest and execution identities. A conflicting
release, digest, workflow or signer attempt ends the attempt immediately.

Retrieve evidence promptly. Preparation waits up to three minutes for a
missing named artifact. The three-day retention policy limits the available
time. The publisher uses the attempt start plus three days as a conservative
cutoff and respects an earlier reported expiration. The stage preserves
that deadline and the artifact ID. Before deployment the publisher checks
the same artifact again. A later observation cannot extend the deadline.
Retry with the same
inputs only while the exact files and evidence are available. If either is
lost, or build or verification inputs change, qualify a fresh assembly and
obtain a new attestation. Never substitute another attempt's signature.

### Check a Pages switch

The workflow serializes switches. It checks the upload ID, name, run and
source for up to three minutes. The same-run artifact client must then
find the archive by its exact name. Each lookup has a one-minute limit.
An empty result allows two more lookups after waits of 10 and 20 seconds.
The downloaded archive must match the uploaded tar file byte for byte.
The workflow rechecks main, release tags, the latest release and authenticated
publication history immediately before a single deployment. A newer
main commit supersedes the prepared source. Check the replacement run for
delivery. Missing or contradictory metadata requires investigation.
A successful lookup cannot guarantee the deployment action's next lookup.
If deployment is ambiguous, inspect the actual site before retrying.

Each deployment includes the last successful generation at its original
paths. The publisher also retains earlier generations for 30 minutes after
the **successor's** readback job completed. It retrieves the successor's
attempt-specific stage while needed and verifies the retained catalogs and
their signatures. Equal catalog revisions can share a snapshot but each
signing attempt has its own signature. Records stay at their immutable
source commits. Missing history or more than twelve required predecessors
stops publication. Wait for the interval to pass and recheck the site.
Spacing every switch by the full interval would delay rapid corrections.

One observed cache lifetime was 600 seconds. The default client acquisition
deadline is 120 seconds. The supported interval allows 20 minutes of
pointer skew, two minutes for an outstanding default fetch and eight minutes
of margin. This is an operating bound. A single edge observation cannot
guarantee propagation across all caches or cover arbitrary client timeouts.
One local rehearsal took 14.98 seconds for three switches, cached client
checks, an explicit update and refusal cases. It used an installed wheel,
synthetic releases, local verifier responses and simulated waits. Two
signatures covered one revision. This observation tests the client path
within the default budget. It cannot establish live CDN behavior.

Readback allows up to 15 minutes for missing Pages objects, a retained
pointer or a known previous badge or compatibility page. An authenticated
pointer from a failed attempt can also signal a delayed switch. Only the
exact new pointer and views can complete readback. Check the snapshots,
signatures and records for every retained generation. A mixed signature
or unknown bytes fail immediately. A signed failed attempt can raise the minimum revision, but
only a successful publication admits consumers. Clients can report pending
until the publishing job succeeds. After success, run the installed client's
check, update and restart with the intended version. An unavailable check
must leave the previous explicit selection intact.

### Correct or withdraw a decision

To correct an assessment, qualify the revised claim and reference its new
record in a higher catalog revision. To withdraw one, set its state to
`withdrawn`, give the reason and retain the preceding published record digest
for that target and distribution. Verify the new publication and the observed
status of a client with an older selection. Clients can retain an old
selection after a withdrawal or replacement. Never roll the channel back
to an older revision to restore a display.

### Compatibility badge and matrix

The README badge shows the latest supported stable Codex version for the latest
GC release. The compatibility matrix lists all assessed versions and withdrawals.
A dash indicates that the latest GC release has no matching positive assessment.
Inspect the catalog and its observation time when freshness matters because
cached displays can lag publication. Cleanup still requires its own confirmation.

## Current validation boundaries

Historical native storage qualification tests used disposable LocalThreadStore producers and
independent SQL/file oracles. Positive revert cases preserve distinct logical and
immutable physical IDs; retained providers must remain readable. Compression
witnesses identify their actual stock producer and plain SQL pointer. Separate
CLI/Textual/MCP integration cases run the exact qualified helper against synthetic
homes, including mixed plain/zstd, legacy/paginated and historical representations.
They verify selected effects, retained readability and observation after restart.
Admission and effect cases using synthetic frames or mutated headers do not
establish stock producer evidence or a complete Core lifecycle guarantee.

Nonempty `.rollout-materialize-*` objects must refuse observation/cleanup rather
than become selected histories. Unrelated empty regular objects remain untouched.
Changed stat/inode/pointer identities and competing representations must refuse
without cleanup effects. Held maintenance/writer locks and busy SQL transactions
exercise ownership/refusal boundaries. Controlled scheduling tests establish only
their named helper/storage invariants, not the whole upstream cancellation lifecycle.

Installed 0.164 protocol schema export confirms `thread/start`, `thread/read`,
`thread/fork`, `thread/revert`, `thread/unsubscribe` and experimental
`rollout/compress` (null parameters). Schema presence is not a producer/lifecycle
witness. Background compression replies do not prove worker drain. Short-lived
materialization files require deterministic controlled tests or source exclusion;
missing them in polling is not proof of absence. Those historical results cover
their named storage/ownership boundaries and exact schema identities; they do not
certify every lifecycle behavior of an installed Codex process.

## Development checks

Use the project's Python 3.14 environment with the default development dependencies
and pinned build group (`uv sync --locked --group build`). Source packaging tests
import the pinned Hatch backend. Node must also be on PATH for the ordinary
JavaScript confirmation regression; it is not an application runtime dependency.
Run `python -m pytest` for the Python suite, Ruff for lint/format and mypy under the
declared project configuration.
Native scripts require explicit `GC_NATIVE_BINARY` and `GC_NATIVE_FIXTURE` paths
for the matching candidate; fixture-feature executables never enter the release.
Use an explicit disposable `--basetemp` for pytest. Schema/digest admission and
native ownership/effect validation remain enforced execution boundaries.

## Package construction and CI acceptance

The Python build backend is pinned in `pyproject.toml`; the `build` dependency
group and `uv.lock` fix its environment. Prepare it with
`uv sync --locked --group build --no-install-project --no-build --no-python-downloads`,
then build the sdist and build the wheel from that sdist using
`uv build --no-build-isolation`. The complete commands are in
[native/README.md](../native/README.md#build-a-matched-python-release).
Build dependencies are excluded from the bundle's runtime requirements.

The release structure checker (`python -m tools.ci_release` from a checkout)
derives selected files from the pinned Hatch configuration and compares complete
source-distribution and wheel membership and bytes, including explicitly generated
metadata. The assembler uses the same wheel source map. Checks also bind wheel
RECORD entries, the raw profile, legal files, bundle payloads and hash-locked
requirements to their declared source. The source-map companion is included in the
source distribution; CI entrypoints remain checkout tools.

Adding `--installed-site-packages /absolute/site-packages` compares installed
project package and metadata files with the verified wheel. Named installer
records and source-derived bytecode are classified separately; their bytes are
not claimed to equal source bytes. Generated command wrappers and other installed
distributions are outside this file comparison. These checks do not execute the
helper or qualify installed behavior; CLI, Textual and MCP require separate
behavioral gates. The complete artifact checker command is in the linked native
build instructions.

Native reuse is admitted only when the checkout's complete declared native input
set, raw profile and downloaded qualified release artifact match their pinned
identities. A changed native input or profile refuses reuse; it requires separate
candidate qualification rather than a newly calculated digest being accepted
automatically. Package structure, native execution and installed interface checks
remain separate acceptance boundaries.

The workflows use the managed `ubuntu-26.04` x86-64 runner with pinned actions,
uv 0.12.8 and Python 3.14.7. They check runner identity and git/curl availability
before source acquisition, and record the actual image version, kernel, libc,
Python, uv, checkout commit and lock identity. The hosted image label is mutable;
these records identify a run rather than promise an immutable operating system.
The artifact lane refuses an unsupported ABI instead of selecting another helper.

The source lane imports from the checkout's `src` directory and evaluates Ruff,
mypy and the Python test partition. The required native lane supplies the exact
qualified helper to `test_mcp_native.py`, `test_mcp_disconnect.py` and
`test_mixed_native.py`; those modules are explicitly excluded from the source
lane. The CI pytest observer makes skipped cases fail their declared partition.
Rust qualification fixtures are not rebuilt or rerun for Python-only changes.

Every pull request covered by the artifact workflow runs **Staged native
source checks**. This checks the source, qualification evidence and format
of any declared locator. It never requests a release asset, even if that
asset is public. A malformed locator fails the check. A passing source
check leaves availability, component identity, native execution, installed
interfaces and attestations unverified.

An eligible push to main without a locator also runs staged source checks.
The artifact workflow skips main pushes limited to the bundled support record
or `compatibility/**`. Catalog publication has its own workflow. With a locator,
a push to main or a candidate dispatch checks the asset size and digest
before transferring the component. The isolated acquisition job on main has
contents write permission to read an asset from a draft release. A support
dispatch checks availability with a HEAD request and attests the support
record separately. Both dispatch modes require a locator. If acquisition
fails, restore the reviewed input and rerun the affected checks. A failed
download never switches to staged checks.

To qualify a reviewed commit before integration, dispatch
`artifacts.yml` on the canonical `main` branch with `mode=candidate`.
Supply the complete reviewed `candidate_sha`, plus the independently checked
`candidate_archive_sha256` and `candidate_archive_bytes`. The acquisition job
compares these values with the selected source's locator before download and
checks the fetched bytes before transfer. Keep candidate material and any
test outputs suitable for the repository's artifact readership. The draft
release's access rules do not make transferred Actions artifacts private.

For the stock cases, also supply `fixture_asset_id`, `fixture_sha256` and
`fixture_bytes` together. The verifier requires the fixture digest from the
candidate's qualification and the exact downloaded bytes. With no fixture the
stock lane is skipped. The candidate lane reports the actual checked-out
source separately from the workflow run's main-branch identity. Match that
source to the reviewed PR head before accepting the result, and recheck
after a changed head. Candidate runs do not attest an assembly or support
record. A staged source-only success remains insufficient for native or
installed acceptance.

The artifact lane builds the sdist, builds its wheel, checks the matched bundle,
and installs that bundle into a separate environment outside the checkout.
The installed-file gate compares project bytes against the selected source and
wheel before behavioral tests. Installed tests remove the source import path,
verify the installed module origin, and exercise doctor, CLI, Textual, MCP and
receipt observation without replay.
Each run uses disposable test homes and temporary caches, bounded job timeouts,
and short-lived result artifacts. Build and test jobs have read-only repository permissions. It does not
publish a release. A successful hosted run qualifies only its recorded source,
artifacts and named interfaces; local container compatibility probes do not
substitute for that run or establish the full upstream application lifecycle.

## Profile identity and receipt consumers

The saved qualified profile is the entire Payload, including the raw contract JSON
bytes. Editing `qualification_evidence`, `source_identity` or JSON formatting can
prevent fresh observation of older unresolved receipts even when helper bytes,
schemas and wire version remain unchanged. Keep new-version validation evidence
outside an unchanged raw profile when no execution-contract change is required.
For any raw profile byte change, follow the
[receipt consumer transition](recovery.md#upgrade-an-installed-release).
Semantic JSON equivalence is insufficient. There is no profile rewrite or migrator.

### Source impact from 0.177.3 through 0.180.0

The candidate workflow checks the peeled commits of four annotated tags.

| Tag | Commit |
| --- | --- |
| rust-v0.177.3 | `58a34cdec07973026e933ce8ee6d436df11d22b9` |
| rust-v0.178.0 | `1009efd55b938f3e7c7e04d2ca19e4e54b2d389d` |
| rust-v0.179.0 | `def35dcf1e9d26e96d542cbe87d9db15d088cb6b` |
| rust-v0.180.0 | `cc8ab2ea5654c15673ca3095fee461c88429a0c3` |

The full tree comparisons below checked the changed blob contents. A path
can have several consumers. The middle column counts each matching path once.

| Interval | Paths matching declared boundaries | All changes | Impact |
| --- | ---: | ---: | --- |
| 0.177.3 to 0.178.0 | 95 | 1,637 | Unknown |
| 0.178.0 to 0.179.0 | 55 | 1,093 | Unknown |
| 0.179.0 to 0.180.0 | 106 | 1,321 | Unknown |
| 0.177.3 to 0.180.0 | 173 | 2,880 | Unknown |

Each `compatibility-*-*.json` report records old and new object IDs, boundary
names, witness requirements and Cargo observations per changed path. The
workflow projects the union of paths in `tools/compatibility/boundaries-01773.json`
onto each left commit, including additions and deletions. The profile, native
inputs and helper stay fixed at the execution identities in the 0.177.3
support record `d34357f15ad5f5ea94c339a18d51370f098db9147d6c8245145034a7f1916678`.
That comparison measures exposure of the existing GC. It gives neither
intermediate producer an execution qualification.

All four shallow comparisons lack intervening history and leave changed paths
unclassified. Workspace membership and inherited versions, selected features,
external locked sources, build scripts, configuration, generated code, macros,
includes and complete callers remain unresolved. Keep the result unknown even
when individual requirements below have passing observations. A missing or
empty report cannot establish compatibility.

#### Consumers and required observations

- **History storage and recovery.** In 0.178.0, state migration 11 adds
  nullable `items_revision` and `items_revision_byte_offset` to
  `thread_history_projection_state`, backfilling existing rows at
  `next_rollout_byte_offset`. An older writer can advance that checkpoint
  alone. The SQL revision applies to one physical segment. Thread creation,
  original history, paginated forks and attached history can add providers.
  Check the head, every provider and offset, lineage, page continuation and
  returned identities against SQL and the physical files. Change one segment
  between pages and reject a stale or incomplete view. Recheck after revert,
  repacking or replacement, including a partial compressed record.
- **Execution contract.** Python's `validate_database_schema` in
  `closed_work_request.py` checks schema and migration signatures from
  `closed_work_contract.json`. Reconciliation repeats validation.
  Rust's `validate_cleanup_schema` in `existing-cleanup-pool.patch` builds
  in-memory reference schemas from the migrator and checks the retained
  transaction. GC 0.10.0 has history endpoints 9 and 10. Both consumers need
  exact endpoint 11 with ordered versions, successful migrations, checksums
  and DDL. Preserve optional absence and both earlier endpoints. Refuse
  altered columns, unknown versions and incorrect checksums before mutation.
  Verify interrupted operations, old receipts and restart without replay.
  Never migrate user databases to match a reference.
- **Discovery and retention.** Deferred recency updates use the maximum of
  stored and allocated times. Compare ordering and page completeness with
  independently read seconds and milliseconds, including a late older write,
  ties and an older retained provider with a recent child. Check exact and
  normalized working-directory filters separately. Turn metadata, typed
  context IDs, serialized events and hook output can omit or transform
  information. Compare persisted items with decoded responses and retain
  unknown references. Verify reconnect and readback through the installed
  MCP client. A list label, cache entry or idle agent cannot establish writer
  stoppage. Exercise resident observers, queued replies, interrupted parents,
  independent siblings, and publication of metadata and attachment edges.
- **Archive and writer ownership.** Use 0.179.0 only to isolate the transition.
  In both 0.179.0 and 0.180.0 exercise repair before and after validation.
  The moved-archive repair in `rollout/src/state_db.rs` checks the expected
  name and ID, acquires writer ownership, checks both active representations
  and reads archived metadata. The conditional SQL update matches the prior
  path and unarchived state. After an archive and restore those fields may
  match again. Revalidate the root, file identity, SQL pointer, plain and
  compressed alternatives, attachments and providers under ownership. Hold
  a writer, replace the path, and force rollback. A stale operation must
  preserve the replacement and retained histories.
- **Image ownership.** In 0.180.0, `state/src/migrations.rs` registers image
  storage. `images_1.sqlite` follows Codex home independently of SQLite home.
  The `image_owners` key is `(thread_id, session_id, digest)`. Deleting the
  last owner triggers payload deletion. The recorder can commit ownership
  before writing an item, so neither feature settings nor absent JSONL
  references exclude owners. Check all affected dependencies and attachments
  without reading payloads, creating stores or changing owners. Exercise first
  appearance, interrupted writes, shared and last owners, busy and damaged
  stores. Refuse affected or uncertain operations before changes. Verify
  unrelated owners still allow independent work.
- **Build and companion stores.** The lockfile moves SQLx from 0.9.0 to
  0.9.1 and changes dependency sources. Reproduce the actual engine and
  transaction behavior for both builds, WAL snapshots, root selection,
  message board, logs and memories. Check the production helper and distinct
  test fixture against matching inputs. No result here covers Guardian V3,
  live realtime use, rollback migration or remote filesystems.

#### Observed refusal and controls

Disposable scripted stock runs of **each** of 0.178.0 and 0.180.0 used the
0.10.0 native helper. The loaded writer blocked cleanup. After archive and
restore, V1 legacy produced a paginated child and V2 paginated also used
history 11. Both cases refused the schema, reporting no committed databases
or removed rollouts. Read-only checks still found the selected row, open
spawn edge, projection and rollout. Those checks do not prove bytewise
identity. V2 legacy had a legacy child and no history database. Child-only
removal succeeded, the retained parent resumed, and a neighboring turn
completed.

A separate **synthetic** 0.178.0 V2 legacy control added the exact history
11 DDL and migration rows with empty history tables. The direct helper
refused. The installed 0.10.0 client also refused before native dispatch.
A conditional preview did not imply execution. Isolated SQL tests observed
revision invalidation after an older writer advanced the checkpoint and
preserved newer recency after a delayed write. These controls isolate failure
mechanisms. They cannot qualify new helper bytes or a new producer.

#### Candidate evidence

Dispatch from main with the full candidate commit and exact native archive
size and SHA-256. Omitting all fixture fields selects native-only checks and
leaves stock unqualified. For stock, include the fixture asset ID, size and
digest. Retain the workflow revision, run and attempt separately from the
checked-out candidate, native selection and each runner's observed Ubuntu
26.04 LTS, x86_64 and glibc 2.43 identity. Verify the musl archive before
extraction, executable before launch, reported version, fixture and helper.

Require both version jobs and all three mode receipts per version. Skipped,
failed or missing cases provide no positive evidence. Repeat using the same
installable GC distribution with 0.180.0 and separately with 0.178.0. Direct
native observations alone cannot establish installed support.

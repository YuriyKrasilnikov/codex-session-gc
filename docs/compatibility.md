# Compatibility and Codex updates

Support is bound to the bundled qualified helper digest, wire version, exact state
and companion database schemas and consumed storage semantics. A Codex version
string alone neither proves nor disproves cleanup compatibility. The current
resource is `src/codex_session_gc/execution/closed_work_contract.json`; a release
manifest must bind that resource's wheel to the delivered native binary.

The pinned native source is OpenAI Codex commit
`092d3acd6bec3e3a14bdc7e7a2810ab628ab759d` plus the tracked patches. The current
source profile uses wire 7 for dated and exact-ID selections. Its qualification
covers the separate helper and the documented storage boundaries.

[Upgrade](#updating-an-installed-release) · [Observe compatibility](#read-only-compatibility-observations) ·
[Release qualifications](#release-qualifications) · [Maintainer procedure](#maintaining-compatibility-after-a-codex-change)

## Updating an installed release

Use [the side-by-side upgrade procedure](recovery.md#upgrade-an-installed-release),
including when replacing the earlier 0.6.0 package with the reissued package.
Download a matched bundle; changing only the helper or only a profile JSON file
is not an upgrade. Existing receipt consumers must be retained while their
outcomes remain unresolved.

## Read-only compatibility observations

`codex-session-gc --version` identifies the running GC package. MCP reports
that same GC version in `serverInfo.version` and `compatibility_status.gc_version`
in both server modes, whether bundled or imported support is selected. The GC
version identifies the responding package; it is separate from the Codex
version and the scoped producer support assessment below. Source and built
packages use the same package version declaration.

`doctor --home /absolute/codex-home --helper /absolute/release/codex-session-gc-native`
reports the installed raw profile hash and source identity, the supplied helper's
expected/observed digest, and exact schema/migration matches for each database
named by that profile. Add `--json` for structured observations. The schema
comparator is shared with cleanup preparation and reconciliation; the catalogue's
weaker advisory column/foreign-key check remains distinct.

The `coverage` report identifies the `inspected_root` and reports
`producer_root_observation` as `not_observed`: doctor does not discover the
producer's effective root. Its `observations` describe the known path
`message_board_guardian_1.sqlite` under that home as `guardian_v3_board`.
Each observation includes the path, `presence`, `profile_relation`,
`observed_at`, `detail` and `next_action`. The timestamp applies to that
observation alone, not to a consistent snapshot of the home.

`present` means a regular file was observed by name, including an empty file;
its schema and use were not checked by this observation. `absent_at_path`
means only that this named path was absent; other roots were not checked.
`unknown` includes inaccessible paths, other I/O errors, a non-regular final
component, a final symlink or an exhausted deadline. The final symlink is not
followed. `profile_relation` is `declared_in_profile`, `outside_profile`, or
`unknown` when the profile is unavailable. A declared path still requires the
separate database schema result. For a present board outside the profile,
establish its use and support before working with it.

This named-path observation is not an inventory, a global snapshot, proof of
store use or permission to delete. It does not change cleanup admission or
doctor's existing exit codes: 0 for matching checks, 1 for a mismatch and 3
for unknown checks when no mismatch takes precedence. The same coverage is
available in CLI JSON and MCP `compatibility_status`.

A loaded profile describes the installed package's existing qualification; loading
it does not qualify new bytes. The helper must be a regular executable with the
exact declared digest and unchanged observed identity. Missing optional databases
stay absent; missing authoritative state, exact-schema mismatch and unknown
observations have separate results. Unreadable/corrupt storage, unsafe paths,
exceeded observation bounds and a missing helper are unknown, not compatibility
proof. Use `--max-read-bytes` and `--timeout-seconds` for the existing resource
bounds; these do not establish a whole-home snapshot.

Doctor also reports the bundled source-support claim separately from observed
local helper/profile/schema facts. Optional `--producer-repository`,
`--producer-commit`, `--producer-ref` and `--producer-binary-sha256` values are
caller-supplied observations; they do not prove the running binary's origin.
The profile's declared native-input digest is not an independent observation of
the source tree. MCP exposes the same read-only information through
`compatibility_status`, using the home and helper fixed at server startup.

### Selecting an assessment

**Check without changing the selection.** Replace `X.Y.Z` with your exact Codex
version. `check` contacts the signed channel, verifies the catalog and saves the
observation. Run `status` alone to read saved information offline.

```sh
codex-session-gc support check --codex-version X.Y.Z
codex-session-gc support status
```

**Select a verified assessment.** Only run this to change the saved selection.
`update` verifies the catalog and the exact record before saving it for this
installation. Both `check` and `update` require a separately trusted verifier.

```sh
codex-session-gc support update --codex-version X.Y.Z
```

**Return to the bundled assessment.** Only run this to replace the saved
selection with the bundled assessment. Imported records and receipts remain.

```sh
codex-session-gc support reset
```

The commands accept `--help` for installation selection and other options.

A selection binds exact record and verification-context identities to the
installation; it is not a moving latest release. The catalog associates an exact
GC distribution with exact assessed Codex targets. A later catalog can withdraw
an assessment or supersede it with another record; neither silently changes the
saved selection. Unassessed does not mean incompatible. Missing or corrupt selected
data is unavailable and does not silently fall back to bundled support. An explicit
bundled observation is distinct from resetting the saved selection.

Offline status reports what was last observed, including known withdrawal; it
cannot prove that no newer publication exists. A failed network check preserves
prior saved information but cannot establish current freshness. Recorded
verification is not fresh authentication. The assessment is advisory and does
not change application code, Codex configuration or cleanup authority. A different
GC distribution or execution contract can require a full installation. Ordinary
compatibility observations do not perform network discovery.

The historical explicit `support import` route can retrieve a specified GitHub release asset and
verify its exact bytes with the trusted installed `gh`. Supply its asset ID,
SHA-256, size and the full GC source commit that signed the support record.
For a historically published post-release assessment this commit can be newer than the assembly commit.
The returned record and
verification-context digests select an explicit later `support show`. A stored
receipt says verification was recorded at import time; offline display does not
reauthenticate the signature or prove the source-support claim. Neither a record
nor a matching observation authorizes cleanup. No lookup happens automatically.

For a completed installation, an explicitly selected asset can be imported and
then inspected offline. Substitute independently obtained exact identities:

```sh
codex-session-gc support import --installation-id INSTALLATION_UUID \
  --asset-id ASSET_ID --sha256 RECORD_SHA256 --size RECORD_BYTES \
  --gc-commit SUPPORT_SOURCE_COMMIT --gh /absolute/path/to/gh
codex-session-gc support show --installation-id INSTALLATION_UUID \
  --sha256 RECORD_SHA256 --context-sha256 CONTEXT_SHA256
```

`CONTEXT_SHA256` is returned by import. Pass the same explicit `--install-dir`
to both commands when the installation uses a non-default directory.
For a separately published support record, obtain its asset ID, digest, size and
attested source commit independently for this command. The download URL is not
an argument to `support import`.

To compare the imported record with the profile and helper observed by doctor,
select it explicitly using the same installation and both digests:

```sh
codex-session-gc doctor --home /absolute/codex-home \
  --helper /absolute/release/codex-session-gc-native --json \
  --support-install-dir /absolute/application-directory \
  --support-installation-id INSTALLATION_UUID \
  --support-record-sha256 RECORD_SHA256 --support-context-sha256 CONTEXT_SHA256
```

The four support options are all required for this explicit override. If the
selected record, its receipt or its installation cannot be read and checked
within the bounds, the selected record is unavailable. There is no
fallback to another record, and local compatibility observations remain visible.
The selected installation identifies where verification was recorded; the
profile and helper compared are those observed by the current doctor call. A
different running package or helper can therefore produce an identity mismatch.

For MCP, set `--support-install-dir` and `--support-installation-id` together
at server startup. Managed installation activation includes them in its
reported `mcp_argv`. Call `compatibility_status` with no arguments for the
configured selection, with `source: "bundled"` for a bundled observation, or
with both `record_sha256` and `context_sha256` for an imported record in that
fixed installation. A later call may select another imported
record without restarting. Clients cannot supply a path or installation ID to
the tool. Saved verification remains an origin record, not fresh authentication;
no record or binding comparison grants cleanup authority.

Doctor opens separate ordinary read-only SQLite transactions. It does not
change user tables or histories, copy storage, create cleanup receipts, launch the helper,
or acquire application maintenance/writer ownership. SQLite may create or update
WAL/SHM files and take normal coordination locks. Concurrent storage may change
after or between observations. Even a matching report does not validate selected
row/file effects, acquire native ownership, certify closure or authorize deletion.
An imported observation also reads the selected installation receipt, manifest,
wheel and executables. The per-file byte bound and shared cooperative deadline
apply to those reads; an interrupted wait does not guarantee that an already
running filesystem operation has stopped immediately.
Follow the qualification procedure below when an execution contract changes.

## Release qualifications

These version-specific assessments preserve the scope and evidence for each release.
For current installed-user checks, start with [compatibility observations](#read-only-compatibility-observations).

## 0.9.0 behavior

The bundled baseline assessment for GC 0.9.0 covers selected stopped persistent
local stock Codex CLI 0.177.1 work on Ubuntu 26.04 LTS x86_64 with glibc 2.43.
The signed catalog can offer later assessments for this GC release. Use
[assessment selection](#selecting-an-assessment) to inspect the selected record
and check for updates. Related selected-thread metadata
updates and history-reference publication must finish before cleanup; acquiring a
writer guard does not establish that they have finished. Unrelated work can
continue on the qualified local filesystem. Guardian V3 board storage, live
realtime transport, actual rollback migration, NFS, cross-host coordination and
concurrent offline replacement are outside this assessment. Bounded observations
do not establish the complete producer lifecycle.

The profile uses wire 7 and admits either exact thread-history schema through
migration 9 or through migration 10 when the optional database is present.
Other declared databases retain their own exact schema requirements. Cleanup
does not migrate storage. A matching schema or version alone does not establish
that a producer or environment is supported; consult the selected assessment
and its conditions as well as the local observations.

The separate derived `turn_metadata_1.sqlite` cache is outside the cleanup
profile. Cached steering text, local image paths and search metadata may remain
after cleanup. A named-path observation does not establish the producer's
effective root or whether the cache is in use. Cleanup is not complete erasure
of all derived data.

The compatibility report distinguishes the configured MCP command from an
actual `compatibility_status` response on the connected server. A configuration
read does not identify the process serving an existing connection. CLI and
terminal observations cannot establish that connected server's version; ask the
server on that connection and reconnect when needed.

## 0.8.0 contract

The bundled `supported_within_scope` assessment covers selected stopped
persistent local stock Codex CLI 0.173.0 work on the qualified Ubuntu 26.04 LTS
x86_64 host. It reuses the wire-7 helper, raw profile and native inputs from
0.7.1. Related selected-thread metadata updates and history-reference
publication must finish before cleanup; guard acquisition does not certify
completion. Unrelated work may continue on the qualified local filesystem.

Stock cases with a scripted local provider exercised V1 legacy, V2 legacy and
V2 paginated histories. They observed live-writer refusal and exact stopped
child cleanup with retained and unrelated work. An installed CLI Keep case used
stock-created storage. Retained parent and fork bytes and fresh stock reads were
observed; a revert produced a distinct physical identity. These are bounded
observations, not proof of the complete lifecycle or producer build provenance.
The full automated source comparison remains UNKNOWN.

After selected-child cleanup and cold resume, a separate fixture retained the
parent and fork settings fields under their explicit configurations. It did not
measure full rollout byte equality or exercise implicit storage-sender fallback.
Stock compression and reading were observed after cleanup; cleanup of a
compressed rollout was not established by that case.

The separate Guardian V3 file-backed board, specialized Guardian owner policy,
actual rollback materialization and migration, and live realtime transport remain
outside this assessment. Doctor reports a named-path observation under its
selected home, but does not establish the producer's effective root, the file's
use or permission to clean it. NFS, cross-host behavior and concurrent offline
cutover are also outside the assessment. Retain earlier consumers as long as
unresolved receipts require them.

## 0.6.1 contract

The bundled `supported_within_scope` record covers selected stopped persistent
local work produced by stock Codex CLI 0.172.0. This release reuses the qualified
wire-7 helper, raw profile and execution schemas from 0.6.0. Related metadata
updates and history-reference publication must finish before cleanup. Unrelated
work can continue on the same qualified local filesystem.

Disposable stock cases exercised live-writer refusal and one-child removal in V1
legacy, V2 legacy and V2 paginated trees. Retained parents and branches remained
readable. An excluded paginated fork kept its provider. After removing only
the selected child, stock Codex read and resumed both retained histories. A
separate revert produced distinct logical and physical identities. A stock process projected seeded realtime
items and re-read the retained projection after exact cleanup. A separate
stock interruption check observed the accepted test reply in the retained
parent's next turn. These cases identify the observed storage effects. The
automated upstream comparison has unresolved source-coverage gaps.

The profile covers the ordinary `agent_message_board_1.sqlite` representation.
Homes using the additional file-backed Guardian V3 board
`message_board_guardian_1.sqlite` under the effective SQLite home are outside
this cleanup assessment. Check the producer's storage and configuration before
cleanup in such a home. The named file is outside the profile's database list,
so an apparently matching `doctor` result does not establish its coverage.

The installed CLI, Textual and MCP exercise the shared cleanup path. Stock
Codex can call the compatibility tool once MCP discovery reports it ready.
The tool catalogue cache belongs to the running Codex process. After switching
registrations, a fresh Codex process discovers the newly installed server.

## 0.6.0 contract

The wire-7 helper and profile are qualified against bounded disposable native
fixtures, including cleanup and Keep. The reissued package bundles a support
record assessing selected stopped local stock Codex 0.171.0 work as
`supported_within_scope` under the conditions below. The earlier 0.6.0 package
bundled `review_required`; its installed record is unchanged. The reissued
package retains the published helper. The exact helper, profile and
qualification identity remain bound by the bundled contract.

Observations made after the initial publication and before reissue used the
published helper SHA-256
`8f8cc413182bd9e3fd0f66a052493a496f2e816718474937caa670d8a27a0273`
and stock producer SHA-256
`b76a027d6b210f9a8da7aaf321dd235c700f0ef7a794d4a5314b9af6c134f0f0`,
with target source commit `ccf9be8cc458bd6b8336fe84d68d8893f2691a5e`.
Observed cases include V1 legacy parent, V2 paginated and legacy histories,
a retained fork provider, and installed CLI, Textual and MCP cleanup. These
are bounded observations, not proof of producer source equivalence or a
complete live lifecycle. The full automated source comparison remains UNKNOWN.
Related selected-thread metadata updates and dependency-reference publication
must finish before cleanup; writer acquisition does not certify their completion.
Each affected rollout, SQLite and log location must use a qualified local
filesystem. NFS, cross-host coordination and concurrent offline replacement are
outside the scope. The tested host is Ubuntu 26.04 LTS x86_64 with glibc 2.43;
other environments require qualification.

## 0.5.2 contract

The locally verified 0.5.2 package supports selected stopped local stock Codex
0.171.0 work within the stated ownership and publication boundaries. The scoped
source assessment is `supported_within_scope`; the full automated comparison
remains UNKNOWN and producer source equivalence is not established. The target
source is commit `ccf9be8cc458bd6b8336fe84d68d8893f2691a5e`; the native helper
still derives from the pinned `092d3acd` archive and tracked patches.

The contract uses wire 6, exact state migration 64, thread history migration 9
and the bundled companion schemas. Both the Python application and native
helper use SQLite 3.54.1. Installed stock witnesses observed clean selected-work
cases for V1 legacy parent with paginated child, V2 paginated and V2 legacy;
the V2 parent and child both used the named mode. A retained stock paginated
fork case excluded its provider from the plan before effects. These observations
are bounded to the tested cases and do not prove a complete lifecycle guarantee.
Related selected-thread metadata updates and dependency-reference publication
must finish before cleanup; writer acquisition does not certify their completion.
Unknown Guardian sources, including `Internal`, remain protected.

For 0.5.2, cleanup refuses before effects when a selected `session_model_ids`
namespace is nonempty and a retained consumer uses it or relevant ownership
cannot be resolved. Selecting a worker alone does not delete its parent’s
namespace.

Preserve the consumer named
by any unresolved older receipt; changing profiles does not migrate receipts.

## 0.5.0 and 0.5.1 contract

The 0.5.1 bundled scoped support claim addresses Codex 0.166.0 commit
`6ff1e1ca3b30fc8b914720681fcf5fe62e95f856` for selected stopped work under the
conditions in [the cleanup contract](contract.md). The underlying automated
source comparison remains UNKNOWN; the scoped assessment is a supplied review
claim, not a general Rust or whole-Core equivalence proof. The installed Codex
binary has not been independently bound to that source commit.


The 0.5.0 and 0.5.1 contract uses wire 6 and exact state/companion schemas through state
migration 62. Its native source is pinned above with tracked storage changes:
board templates, nullable channel descriptions and attachment metadata are
included in the qualified schema. The
qualified cleanup host is Linux x86_64 on Ubuntu 26.04 LTS with glibc 2.43 and
Python 3.14.7 test oracles. This is a tested deployment, not a minimum-libc or
cross-platform guarantee. The authoritative artifact identities are in the release
manifest and the wheel's unchanged `closed_work_contract.json`.

## Maintaining compatibility after a Codex change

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

Once the source assessment and relevant witnesses justify a scoped decision,
maintainers author `src/codex_session_gc/compatibility/support.json` with the
exact target source, report digest, execution identities, evidence, conditions
and any remaining gaps. The record is a separate claim: unchanged consumed
contracts can use a new support record with the existing qualified helper and
unchanged profile bytes. A changed execution contract instead needs the affected
implementation, qualification and, when necessary, a new matched release.

Validate and copy the exact source record to a new absolute output path:

```sh
PYTHONPATH=src .venv/bin/python -m tools.support_record --output "$RECORD"
```

Retain its reported SHA-256 and size. The compatibility catalog binds the exact
record to a qualified GC distribution and exact Codex target. A new assessment
for an unchanged execution contract can be distributed through the signed channel
without publishing a new GC release. Earlier individually verified release
assets remain historical records and can still be imported explicitly. A saved
receipt records an earlier verification; it does not reauthenticate a signature
or prove that an installed Codex binary came from the stated upstream commit.

The scope requires the actual producer and helper to use qualified matching
storage locations. For 0.5.1, runtime admission covers local stock Codex 0.166.0
persistent public CLI and app-server workflows, with MAv1 and MAv2 qualified
separately.
The helper holds maintenance and complete root and spawn-descendant writer/lifecycle
ownership through fresh closure and effect checks. `Open` and `Closed` spawn
markers describe relationships rather than prove inactivity. Custom internal host
controllers and arbitrary direct ephemeral-library access are outside this scope.
Related selected-thread metadata updates and dependency-reference publication
(for example, a new fork history reference) must finish before cleanup; writer
acquisition does not independently certify their completion.
Unknown source variants stay protected. In particular, an Internal
Guardian source is not the qualified `SubAgentSource::Other("guardian")` case and
remains unknown/protected; this does not claim a complete Guardian lifecycle.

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

When the source declares no native transport locator, hosted artifact runs for
PRs and eligible main pushes take a staged source-only route. Main pushes that
change only the support record still skip the artifact workflow. Staged runs
validate the source qualification but neither acquire nor upload a native component, assemble release outputs, or
attest an assembly or support record. This route does not qualify native or
installed interfaces. A declared locator must identify an available release asset in this repository.
Pull requests acquire it anonymously. An isolated acquisition job on the
canonical main branch can read an asset from a draft release using a repository
token with contents write permission. Push and pull request jobs check the
downloaded size and digest before transferring the component. Manual support
runs on main check asset availability with a HEAD request. A malformed locator
or failed acquisition fails the run.

For a native change with a staged component, a maintainer can dispatch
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
Any raw profile byte change requires the named-receipt consumer transition above;
semantic JSON equivalence is insufficient. There is no profile rewrite or migrator.

# Native helper build

[Installation boundary](#installation-boundary) · [Validate a helper](#validate-a-changed-native-helper) ·
[Build a release](#build-a-matched-python-release) · [Compatibility maintenance](../docs/maintaining-compatibility.md)

The helper links a patched Codex ThreadStore as a separate executable. It does
not replace the running Codex executable or install a background service. Its
intended operation is bounded cleanup of a selected stopped MAIN thread and its
agents while unrelated Codex work continues.

The source inputs are `helper/` (including `Cargo.lock`), the patch files in
`patches/`, and the upstream archive obtained using `build-inputs/provenance.json`.
The archive is cached locally as `build-inputs/codex-092d3acd.tar.gz` and is
not included in the tracked delivery inputs. It contains upstream
Codex commit `092d3acd6bec3e3a14bdc7e7a2810ab628ab759d`, from
<https://github.com/openai/codex>. Its SHA-256 is
`79c8ea8547e1dd9969f63ef6b76a4fb0d1a024ef36c0c627fbcd2ffb658d9312`.
`build-inputs/provenance.json` records upstream source hashes before patch
application, the exact current helper and patch inputs, compiler settings and
artifact-bound qualification. The build uses Rust and C/C++ source-path remapping.
The source base remains that commit. `patches/board-schema-0164.patch` carries the
narrow official Codex 0.164 board SQL changes into its existing board extension;
associated pool/lifecycle access preserves the bounded cleanup transaction path.

Run the following from the repository root in a fresh checkout. GNU tar,
GNU patch, SHA-256 tools, Python 3.14, curl, Rust 1.99.1 with Cargo, and a native C/C++ build
toolchain are required. Cargo dependencies include Git sources and bundled
SQLite; obtaining a missing archive and the first dependency fetch need network access.
The pinned upstream declares Rust 1.95.0; this release uses the explicit Rust
1.99.1 toolchain. This recipe reconstructs source and
build settings; it does not establish byte-for-byte reproducible binaries
across machines or toolchains.

```sh
set -eu
if [ ! -e native/build-inputs/codex-092d3acd.tar.gz ]; then
  native_archive_url="$(python3 -c 'import json; from pathlib import Path; print(json.loads(Path("native/build-inputs/provenance.json").read_text())["archive_url"])')"
  curl --fail --location --output native/build-inputs/codex-092d3acd.tar.gz \
    -- "$native_archive_url"
fi
printf '%s  %s\n' \
  79c8ea8547e1dd9969f63ef6b76a4fb0d1a024ef36c0c627fbcd2ffb658d9312 \
  native/build-inputs/codex-092d3acd.tar.gz | sha256sum --check --strict
# Refuse to overwrite an existing source tree.
test ! -e native/upstream
mkdir native/upstream
tar -xzf native/build-inputs/codex-092d3acd.tar.gz \
  --strip-components=1 -C native/upstream
for native_patch in native/patches/*.patch; do
  patch --batch --forward --fuzz=0 -p1 -d native/upstream < "$native_patch"
done
```

If the host dependency cache is missing, prepare it explicitly after source
reconstruction. This separate step needs network access; reuse an existing
verified cache when available:

```sh
CARGO_HOME="$PWD/native/cargo-home" cargo +1.99.1 fetch \
  --manifest-path native/helper/Cargo.toml --locked \
  --target x86_64-unknown-linux-gnu
```

Then build offline with controlled compiler inputs. An offline failure does not
automatically fetch dependencies:

```sh
python3 - <<'PY'
from pathlib import Path
import hashlib
import os
import shlex
import subprocess
import tempfile

source = Path.cwd().resolve()
cache = source / "native/cargo-home"
# Keep this build directory until the binary has been copied and qualified.
build_root = Path(tempfile.mkdtemp(prefix="codex-session-gc-build-"))
target = build_root / "target"
binary_name = "codex-session-gc-native"
features = []
mappings = sorted([
    (source, "/usr/src/codex-session-gc"),
    (cache, "/usr/src/codex-session-gc/cargo-home"),
    (build_root, "/usr/src/codex-session-gc/build-root"),
    (target, "/usr/src/codex-session-gc/build"),
], key=lambda pair: len(str(pair[0])))
# Preserve the existing home and toolchain selection; discard ambient build flags,
# wrappers, target overrides and optional build metadata.
environment = {key: os.environ[key] for key in ("PATH", "HOME", "RUSTUP_HOME")
               if key in os.environ}
environment.update(
    CARGO_HOME=str(cache), CARGO_TARGET_DIR=str(target),
    CARGO_PROFILE_DEV_DEBUG="0", CARGO_PROFILE_DEV_INCREMENTAL="false",
    CARGO_INCREMENTAL="0", CC="cc", CXX="c++",
    CARGO_ENCODED_RUSTFLAGS="\x1f".join(
        f"--remap-path-prefix={old}={new}" for old, new in mappings),
    CFLAGS=shlex.join(f"-ffile-prefix-map={old}={new}" for old, new in mappings),
    CXXFLAGS=shlex.join(f"-ffile-prefix-map={old}={new}" for old, new in mappings),
)
subprocess.run([
    "cargo", "+1.99.1", "build", "--manifest-path",
    str(source / "native/helper/Cargo.toml"), "--locked", "--offline",
    "--jobs", "2", "--no-default-features",
    *(["--features", ",".join(features)] if features else []), "--bin", binary_name,
], cwd=source / "native/helper", env=environment, check=True)
binary = target / "debug" / binary_name
with binary.open("rb") as stream:
    print(hashlib.file_digest(stream, "sha256").hexdigest(), binary)
PY
```

The recipe maps source, dependency-cache and generated-output roots to stable
`/usr/src/codex-session-gc` paths. Rust source locations and C/C++ `__FILE__`
locations require their respective compiler flags. Explicit environment strings
are separate inputs: the build preserves the existing home and toolchain lookup
but discards ambient compiler flags, wrappers and optional build metadata.
Inspect the resulting ELF as well as the source; remapping is not a substitute
for artifact qualification.

Keep the default development profile and the explicit environment above when
following this recipe. Additional compiler flags, wrappers, target overrides,
or Cargo configuration can change the artifact. The `fixtures` feature and
`gc-native-fixture` executable are for isolated test data only; a build with
that feature is not a delivery artifact. Tests live in `tests/` and
`helper/tests/` and must use disposable homes, never a production Codex home.

Building the helper alone does not qualify it for cleanup. The Python adapter
loads `src/codex_session_gc/execution/closed_work_contract.json` and accepts only
its qualified production binary SHA-256, wire version, and exact schema and
migration identities. The supported production helper uses Rust 1.99.1, edition
2024 and wire 7. The matching fixture-qualified binary identity is recorded in the
bundled contract. Stock lifecycle and installed-client evidence for this helper
remain separate qualification steps. The release bundle names the executable
`codex-session-gc-native`; supply its absolute path with `--helper`.
A digest becomes selectable
only when the Python contract resource records its qualification. Source profile
qualification and installation are separate operations.

The validator admits the exact state schema through migration 64 and the
pinned companion database schemas. The optional thread-history database can
match either complete qualified signature, including its migration ledger,
through migration 9 or 10. The source also includes the exact history migration
11 and validates all three signatures; a newly built helper and matching profile
must be qualified before that additional signature can be selected. The helper
validates those signatures on the existing cleanup transactions. Reference migrations run in memory. Cleanup
never migrates an observed database. The helper and application use SQLite
3.54.1. Extra schema objects, changed table definitions and altered migration
identities refuse before destructive effects.
The updated source also checks the optional rollout image store under the Codex
home before cleanup. It retains an observation transaction through the operation
and refuses affected image ownership or uncertain storage. A healthy private
WAL and shared-memory pair can remain present with an idle peer; an active writer
that prevents the retained transaction causes refusal. It does not delete image
owners or read image bodies. The absent-store case still requires stopped writers
and completed publication. These changes require a newly qualified helper.
The exact board schema includes `board_templates` and nullable
`channels.description`. Only a selected root's template rows enter its declared
board effects; selecting a child preserves its parent's template. Opaque retained
templates remain unchanged. The old board layout refuses without migration, and
an absent optional board database remains absent. Fresh and official
known-predecessor-upgraded board inputs have the same qualified schema.

A logical target saves the exact raw SQL current pointer and immutable current
rollout ID separately from its complete observed physical rollout manifest.
Each physical member binds its native filename owner and immutable ID, plain or
zstd representation, path, device/inode/size/nanosecond timestamps, decoded
first-line SHA-256, history mode, immutable history prefix and logical fork
provenance. Execution checks exactly that saved set; namespace discovery cannot
add deletion targets. Current SQL origin, provider, role, history mode and archive
state must match the current member. Historical members retain their separately
bound metadata and may have older provider or role values. A plain SQL pointer
may identify the same saved physical rollout's compressed representation.

The exhaustive tagged `parent_relation` distinguishes roots, ordinary spawn
ownership and Guardian historical association. Ordinary spawn ownership requires
exactly one expected SQL parent with a recognized `Open` or `Closed` status;
embedded source/header parents must agree. A status-only change is not authority
and does not itself refuse cleanup. Unknown status and missing, multiple or wrong
parents refuse.
A selected Guardian requires exact SQL/header `SubAgentSource::Other("guardian")`,
a valid association and no incoming spawn edge. Its associated parent may be
absent, unowned or active; selecting the Guardian does not acquire that parent's
writer ownership. Selecting an ordinary parent does not select its associated
Guardian.

The selected-owner row bounds include `guardian_review_feedback` and
`thread_read_receipts` for every selected ordinary or Guardian owner. Native
validation checks exact row IDs and ownership under retained transactions,
deletes only admitted rows, and preserves opaque unselected values. Unapproved
late rows refuse before effects. History-cache effects use the union of selected
logical initial IDs and exact observed selected immutable rollout IDs. Other SQL
effects remain keyed by selected logical owners. The existing four-table history
deletion API uses the retained transaction; unattributed cache keys remain
untouched. Observed retained ownership collisions and retained immutable history
prefix references protect affected keys, even when the referenced provider file
is absent. Logical fork provenance alone is not a provider dependency in either
history mode. Guardian association and spawn ownership are separate relations.

Both plain and compressed first lines have a decoded limit of 1 MiB including
the newline. Standard concatenated zstd streams use the existing native decoder
with window log maximum 21. A borrowed-descriptor adapter clamps physical reads
to 4 KiB before buffering and limits physical input to 2 MiB. Header admission
does not establish body readability, tail validity or whole-file integrity.
Cleanup does not materialize bodies or compress files. Duplicate representations,
conflicting immutable IDs and unresolved nonempty entries refuse. Definitely
empty unrelated regular files remain preserved under the existing empty-file
rules. Selected descriptors remain open through final pre-unlink checks.

A retained Guardian may keep its historical association after its ordinary
parent's deletion. Its history prefix must not require a selected provider.
Logical writer ownership is acquired once per retained owner, while every
physical member keeps its descriptor and full-stat checks through cleanup
commits. The retained state transaction must identify exactly one actual current
physical member and match that member's SQL/header provenance; a missing current
pointer cannot make all members historical. Incoming spawn edges refuse this
exception. Exact declared supplemental writer paths remain mandatory.

The historical 0.5.1 admission boundary covers qualified local stock Codex
0.166.0 persistent public CLI and app-server workflows, with MAv1 and MAv2
qualified separately.
The helper acquires maintenance and writer/lifecycle ownership of the root and
all actual spawn descendants in deterministic order; a busy member refuses that
work before effects. It holds those guards through fresh closure, identity,
provider and exact-effect validation and removal. A label or age is not proof of
inactivity. Custom internal controllers and arbitrary direct ephemeral-library
access are outside this boundary. Related selected-thread metadata updates and
dependency-reference publication
(for example, a new fork history reference) must finish before cleanup; writer
acquisition does not independently certify their completion.
Each affected rollout, SQLite and log location must use a qualified local
filesystem; NFS and concurrent offline replacement are outside qualification.
Maintenance ownership, authoritative activity, exact SQL row effects, descriptor
checks and per-file/per-database outcome evidence remain enforced. Unselected
closure members stay locked; selected state rows and the work root remain
mandatory. Historical names remain untouched. Ambiguous multi-database commit
evidence reports UNKNOWN rather than claiming rollback.

The published 0.6.0 helper has SHA-256
`8f8cc413182bd9e3fd0f66a052493a496f2e816718474937caa670d8a27a0273`.
Stock observations made before reissue and the support conditions are described
in [compatibility](../docs/compatibility.md). The reissued package bundles the
`supported_within_scope` record; a build alone does not qualify a helper.

The locally verified 0.5.2 helper has SHA-256
`cbca2530df13ceabe6dd67e358d1cb5be362e1dc66a1246653456f21fcad3edc`.
Its source inputs and bounded target-runtime observations are described in
[compatibility](../docs/compatibility.md); a build alone does not qualify it.
Unknown Guardian sources, including `Internal`, remain protected.

Historical qualification receipts remain attributed to the actual source and
binary tested. The helper with SHA-256
`7b6c5065a903463e9b58baa0cf525ed2858c97934b6569fb8a5880d4eadb92ff`
and profile SHA-256
`fe850b5f2cefa78ca6c14f2aa74fa7926818819b1d8a76d6b281044d97772867`
passed 151 bounded cases covering native storage, exact effects, retained
providers, attachments, Guardians, writer coordination and stock persistent
lifecycle observations. Related selected-thread metadata and dependency-reference
publication must finish before cleanup, as described above. These observations
retain their exact producer and scope attribution. To run the stock writer witness
against the matching qualified identities, supply explicit absolute
paths to the stock Codex executable, the fixture and the native helper, and an
absent trace path:

```sh
.venv/bin/python native/helper/tests/stock_attached_writer.py \
  --stock /absolute/path/to/codex --fixture /absolute/path/to/gc-native-fixture \
  --native /absolute/path/to/codex-session-gc-native --trace /absolute/new-trace.json
```

The witness checks all three executable digests before starting its disposable
producer. Its trace can contain the disposable JSON-RPC exchange; retain it only
where qualification evidence is intended to be stored. Each qualification receipt
remains bound to the exact test-source digest it records; a later change to the
witness does not change the historical receipt. Record the current source digest
separately when running the witness again.
These are native recorder/storage ownership, retained-history read/resume,
exact-effect and refusal observations. The qualified host is Linux x86_64,
Ubuntu 26.04 LTS, glibc 2.43, with Python 3.14.7 test oracles. Other deployment
environments require validation; these results do not establish a complete live
Core/GuardianPool/app-server lifecycle guarantee.

Producer witnesses retain their actual source/binary attribution. Reuse requires
checking that the consumed APIs and serialized fields are unchanged. A fixture
producer is a test executable and never a production delivery artifact.
An imported support record can be compared with the helper and profile currently
observed by doctor or MCP, but its saved verification receipt is not a native
qualification or proof that a running Codex binary came from a claimed source.
The recorded installation and the running helper may differ; a mismatch remains
visible and does not authorize cleanup.

Use disposable homes only. Native Python test oracles require Python 3.14's
standard `compression.zstd`. Set `GC_NATIVE_BINARY` and `GC_NATIVE_FIXTURE` to
explicit matching artifacts when invoking `native/helper/tests/closed_work_batch.py`
or `physical_rollouts.py`. Fixture-feature builds never enter a release.
See [the compatibility procedure](../docs/maintaining-compatibility.md) for deciding which
checks and producer witnesses a Codex update actually changes.

Native requests use JSON wire 7 and journal request payload version 1. The
current profile and its journal payload both use version 2. Saved lifecycle
metadata remains readable for earlier receipts. Detailed effects requiring an
earlier profile use the original qualified consumer, with its own storage
observation limits. The current helper cannot reinterpret earlier profile evidence. The helper may create
`.tmp` and its maintenance lock without sweeping unrelated writer locks.
Rebuilt binaries require independent qualification before the static resource
authorizes their digest.

Build output, dependency caches, reconstructed upstream sources, logs and
generated diagnostic archives are local artifacts. Keep an existing verified
source archive for reuse. The tracked delivery inputs are provenance, patches,
helper sources, lockfile, tests and this documentation; the archive can be
obtained again from its pinned URL and verified before reconstruction.

## Installation boundary

The Python wheel does not contain this executable. A qualified release supplies
it with its SHA-256 in the same manifest as the Python wheel and runtime
requirements. The installer verifies the release and stages the matched helper;
activation reports the paths used by the installed CLI and MCP server. Direct
source-checkout use must supply the matching helper's absolute path. Arbitrary
rebuilt bytes are refused. Source reconstruction above is for maintainers, not
a user installation prerequisite. Update the qualified resource and release
manifest together whenever an artifact identity changes.

## Validate a changed native helper

Use the same reconstructed source and explicit toolchain settings above. To build
a separate fixture producer, rerun the Python build block with
`binary_name = "gc-native-fixture"` and `features = ["fixtures"]`. Each invocation
uses a separate build directory. Retain the printed absolute executable paths
and run the tests against the chosen production helper and fixture:

```sh
uv sync --locked
GC_NATIVE_BINARY=/absolute/qualified/codex-session-gc-native GC_NATIVE_FIXTURE=/absolute/fixture/gc-native-fixture .venv/bin/python native/helper/tests/current_contract.py
GC_NATIVE_BINARY=/absolute/qualified/codex-session-gc-native GC_NATIVE_FIXTURE=/absolute/fixture/gc-native-fixture .venv/bin/python native/helper/tests/physical_rollouts.py
GC_NATIVE_BINARY=/absolute/qualified/codex-session-gc-native GC_NATIVE_FIXTURE=/absolute/fixture/gc-native-fixture .venv/bin/python native/tests/rollout_images.py
```

The scripts create disposable homes and compare exact effects, retained data and
refusals. They do not authorize or edit a new profile automatically. A changed
storage contract requires corresponding observation/native-bound changes and
artifact-bound qualification evidence before the Python resource is updated.
For a new producer version, use the bounded source comparison, scoped assessment
and witness procedure in [compatibility](../docs/maintaining-compatibility.md)
before deciding whether the existing execution identity can be reused. The
witness API records the exact declared source and case identities; it does not
authenticate the assessment or prove an installed producer's source.
Then run the Python suite against the coherent source/profile/helper combination.
Prepare the full Python suite with `uv sync --locked --group build` and ensure
Node is on PATH for the JavaScript confirmation regression. Node is not an
application runtime dependency. Explicitly supply the qualified helper to the real
MCP and native integration cases using their separate environment variable:

```sh
GC_MCP_NATIVE_HELPER=/absolute/qualified/codex-session-gc-native .venv/bin/python -m pytest --basetemp /absolute/new-disposable-tests
```

`GC_MCP_NATIVE_HELPER` is distinct from `GC_NATIVE_BINARY`, which selects the
helper for the standalone native scripts above. Skipped real integration cases
do not qualify those interfaces. Use a new disposable `--basetemp` directory;
retain the previous qualified consumer while unresolved receipts depend on it.
See [compatibility](../docs/compatibility.md).

## Build a matched Python release

For using the project from a checkout, obtain the matching published qualified
helper from the [release bundle](../README.md#download-and-install); run the
checkout's Python entry point with that absolute helper path. Rebuilding native
source is intended for maintainers changing or validating the native contract.
A digest mismatch remains a refusal, even after a successful build.

Run these commands from the source checkout after the candidate helper and exact
bundled profile have been qualified. The commands derive the version from the
checkout's `src/codex_session_gc/_version.py`.
Synchronize the Python development environment and build the source distribution first. The
commands below assume the already-qualified release helper has been retained at
`/absolute/qualified/codex-session-gc-native` and the output directories are absent:

```sh
set -eu
GC_VERSION="$(PYTHONPATH=src python3 -c 'from codex_session_gc._version import __version__; print(__version__)')"
uv sync --locked --group build --no-install-project --no-build --no-python-downloads
test ! -e "build/release-$GC_VERSION"
mkdir -p build/release-$GC_VERSION
uv build --sdist --no-config --no-python-downloads --no-build-isolation --python .venv/bin/python --out-dir build/release-$GC_VERSION
uv build --wheel build/release-$GC_VERSION/codex_session_gc-$GC_VERSION.tar.gz --no-config --no-python-downloads --no-build-isolation --python .venv/bin/python --out-dir build/release-$GC_VERSION
PYTHONPATH=src .venv/bin/python -m tools.build_release --wheel build/release-$GC_VERSION/codex_session_gc-$GC_VERSION-py3-none-any.whl --helper /absolute/qualified/codex-session-gc-native --output build/release-$GC_VERSION/codex-session-gc-$GC_VERSION-linux-x86_64
PYTHONPATH=src .venv/bin/python -m tools.ci_release --sdist build/release-$GC_VERSION/codex_session_gc-$GC_VERSION.tar.gz --wheel build/release-$GC_VERSION/codex_session_gc-$GC_VERSION-py3-none-any.whl --bundle build/release-$GC_VERSION/codex-session-gc-$GC_VERSION-linux-x86_64 --helper /absolute/qualified/codex-session-gc-native
PYTHONPATH=src .venv/bin/python -m tools.build_installer --output "$PWD/build/release-$GC_VERSION/codex-session-gc-installer-$GC_VERSION.pyz"
```

Keep `GC_VERSION` in the same shell for the archive commands below. The build
group pins the existing Hatchling backend in `pyproject.toml`. Its
transitive dependencies are fixed in `uv.lock`. Synchronizing without installing
the project prepares that environment before either package build. The explicit
`PYTHONPATH=src` supplies the current application modules to checkout tools.
`--no-build-isolation` uses this locked environment instead of resolving a
separate backend environment. A fresh synchronization may download locked wheels;
add `--offline` only when they are cached. The bundle assembler exports runtime
requirements from the existing lock offline, excluding build dependencies.
Record the backend version from the wheel's `WHEEL` metadata; source reconstruction
does not promise identical binary bytes on a different machine.

The assembler uses the pinned Hatch file map to compare every selected Python
file, resource and explicitly generated wheel metadata against the current source.
It also checks the exact raw profile, helper digest and license/notice payload,
and refuses an existing output directory. The checker command above verifies the
complete source distribution, wheel and bundle against that source, including
RECORD integrity and the runtime/install requirements.

After installing the matched bundle outside the checkout, repeat that checker
command with `--installed-site-packages /absolute/site-packages`. It compares
installed project package and metadata bytes, classifying named installer records
and source-derived bytecode separately. Generated command wrappers and other
installed distributions are outside that file comparison. CLI/UI/MCP behavior
still requires separate execution checks. Archive only the verified artifacts. The
shared archiver writes the v2 manifest before the payload and checks the archive
against it; use the same archiver for local and CI releases:

```sh
PYTHONPATH=src .venv/bin/python -m tools.build_release --archive build/release-$GC_VERSION/codex-session-gc-$GC_VERSION-linux-x86_64 --output build/release-$GC_VERSION/codex-session-gc-$GC_VERSION-linux-x86_64.tar.gz
cd build/release-$GC_VERSION
sha256sum codex-session-gc-$GC_VERSION-linux-x86_64.tar.gz codex_session_gc-$GC_VERSION-py3-none-any.whl codex_session_gc-$GC_VERSION.tar.gz codex-session-gc-installer-$GC_VERSION.pyz > SHA256SUMS
```

Ship those four assets and `SHA256SUMS` together with the same version/tag.
The source archive contains helper sources, patches, provenance and tests; it
contains no reconstructed upstream tree, dependency caches or production binary.
The wheel is generic Python; the matched bundle supplies the Linux helper.
The separately qualified native component carries the exact helper, raw profile,
qualification summary and required notices. Its release-asset ID, compressed
size and digest are recorded in `build-inputs/provenance.json`. CI uses that
locator only to obtain the component; it independently checks the component,
helper, profile and native inputs before executing the helper. CI assembles the
release from those bytes and does not compile the helper.

Pull requests check source qualification and validate any declared locator
without downloading the component. Use the trusted candidate run on main to
test a reviewed commit before integration. On the canonical main branch an
isolated job uses a repository token with contents write permission to read
the asset even while its release is a draft. The token stays on the GitHub API
origin. Candidate runs and eligible main pushes with a locator check the
archive size and digest before transferring it to the separate read-only
qualification job. Support runs on main check availability with a HEAD
request. Both manual modes require a locator. Eligible main pushes without
a locator run staged source checks as described
in [the maintainer guide](../docs/maintaining-compatibility.md#package-construction-and-ci-acceptance).

After release, repeat trusted acquisition and qualification before retiring
any component still referenced by a supported build. Check the public
download separately for any component distributed to users.
A maintainer can also check a component in a source
checkout without running it; the output helper path must be absent:

```sh
PYTHONPATH=src .venv/bin/python -m tools.ci_native --describe
PYTHONPATH=src .venv/bin/python -m tools.ci_native --component /absolute/qualified/native-material.tar.gz --helper /absolute/new/codex-session-gc-native
```

The resulting assembly attestation records assembly origin, not native source
recompilation or the correctness of cleanup effects.
Keep [Apache-2.0](../LICENSE), [attribution](../NOTICE) and the dependency notices
with the artifacts that contain their code. Installing the final bundle outside
the checkout and exercising disposable CLI/UI/MCP inputs checks the actual
published installation route.

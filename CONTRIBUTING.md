# Contributing

Start with [Get help](SUPPORT.md) to report a defect, request an assessment
for a Codex build or propose a feature. Link an existing discussion if it
covers the same behavior. [Report suspected vulnerabilities privately](SECURITY.md)
and keep sensitive details out of issues and patches.

## Set up a checkout

Use Python 3.14 and uv from the repository root. Put Node on your PATH for
the JavaScript confirmation test. In a POSIX shell, install the locked
development dependencies and build backend, then check the local entry point.

```sh
uv sync --locked --group build
. .venv/bin/activate
codex-session-gc --version
```

## Test safely

Use synthetic histories, temporary homes and new receipt paths. Never point a
test at a working Codex home or an existing receipt. Pytest clears its base
directory, so create a fresh parent first and stop if creation fails.

```sh
scratch="$(mktemp -d)" && python -m pytest tests/test_recovery.py \
  --basetemp "$scratch/tests" -o "cache_dir=$scratch/cache"
```

Replace the test path with the files relevant to your change. Remove only the
temporary directory you created when you finish inspecting the results.

## Choose checks for the change

| Area | Local checks | Evidence still needed |
| --- | --- | --- |
| Guides and templates | Follow each changed link from the rendered page. Compare commands with local `--help`. For shipped guides, run `tests/test_release.py` and inspect the source archive. | Check the published navigation, issue chooser or installed guide where applicable. |
| Compatibility records and catalog | Run `tests/test_compatibility_record.py`, `tests/test_compatibility_catalog.py` and `tools/tests/test_publication_views.py`. Follow the [maintainer procedure](docs/maintaining-compatibility.md) for an assessment. | A local render cannot verify a signed deployment or its selection by an installed client. |
| Python runtime and storage | Add a regression test for the affected interface and check the [cleanup contract](docs/contract.md). Include refusal and recovery paths if execution can change. | Check the affected installed interface with a matched bundle and disposable data. |
| Native helper | Follow [native validation](native/README.md#validate-a-changed-native-helper) for the matching candidate and fixture. | Qualify the release binary separately from fixture builds and Python tests. |

For Python changes, run these checks and consult the [Python workflow](.github/workflows/python.yml)
for the broader test selection. The [artifact workflow](.github/workflows/artifacts.yml)
covers native and installed qualification when a candidate is available.

```sh
ruff check src tests tools
ruff format --check src tests tools
mypy src tools
```

## Open a pull request

Describe the user impact, proposed behavior, implementation and limits. Identify
changes to compatibility, storage, recovery or upgrades and update the affected
guides. Report what you observed, which checks you skipped and what still needs
verification after merge. See the [architecture](docs/architecture.md) for
component boundaries.

### Synthetic resource workloads

On Linux with Python 3.14, choose two fresh directories on a disposable local
volume. Allow at least 2 GiB and 110,000 free inodes for this pair.

```sh
for layout in large many
do
    python -m tools.resource_workloads "/tmp/case-$layout" --layout "$layout" \
        --objects 100001 --events 1000000 --seed 1 --size 16777216 --lines 1000003
    python -m tools.resource_workloads.trial "/tmp/case-$layout" --samples 20
done
```

The pair contains one file versus 100,000 files. Each has 16 MiB of payload
and exactly 1,000,003 LF bytes (the line metric counts terminators). A separate
unknown-size declaration has no payload. In the large layout, other zero-byte
declarations also have null paths. In the many layout every known object has
a file. Vary one dimension per comparison. Include exactly 100,000 declarations
by setting `--objects 100000`, a history-free case with `--events 0`, and a run
without the concurrent writer when testing the application. Recreate each seed
twice, compare stream SHA-256 digests, count payload files, bytes and LF bytes
independently and keep these values with each result.

#### Correctness before timing

For an initial application measurement, run
`python -m tools.resource_workloads.application --objects 100001 --size 16777216`.
It generates a fresh many-file fixture in a temporary directory. Each known
file is registered in a completed group of at most 256 files. It checks the
first two pages and totals, a version filter and a point lookup. The registration
time sums registration and completion request durations. Fixture generation,
validation and group lookup are outside that sum. Page, repeated first-page,
second-page, filter and lookup request durations are reported separately.
The report contains aggregate values. Unknown-size declarations have no file
and are counted separately. Registration creates registry events. History import
and Keep decisions are not measured. This slice does not qualify cold-cache
performance, the full profile, or its limits.

`manifest.jsonl` is usable alone. Adapt these synthetic inputs to the application
interfaces. `oracle.jsonl` derives declared coverage and decisions separately
from any scanner or importer. Each object belongs to long-run, object zero also
belongs to week, and every eleventh object starting at zero belongs to
active-project. Keep every seventeenth object starting at zero, retain object
two as unknown, and offer the rest for review. With three objects in the large
layout, a shared 4096-byte file, an empty declaration and one unknown total at
least 4096 bytes. Count shared identities once per union and once in each
applicable group. In `tools.resource_workloads.compare`, use `totals(path, groups)`
with a frozenset of group names for distinct totals and decisions. Use
`compare(oracle, observed)` on complete JSONL results in oracle format to catch
missing, duplicate or changed records. Check each stored summary and response
for the excluded text marker from `scenario.json`, including after decoding.

Replay `events.jsonl` unchanged, then add `append.jsonl` once. Event days cycle
through a week. Check no duplicate registrations, exact continuation sequences
and unchanged object totals. Reject the truncated record in `interrupted.jsonl`.
Interrupt during a batch and resume from the last committed checkpoint. Repeat
the same workloads for review and cleanup on separate fresh copies. Verify all
pages against the oracle and reconcile every approved removal and retained
identity, including shared and incomplete cases.

#### Reading the trial report

Each pair times a full directory listing and read after requesting Linux payload
cache eviction with fsync and POSIX_FADV_DONTNEED, then an immediate repeat.
The first pass is a cold-cache approximation. The kernel can ignore the hint
and directory metadata may remain cached. Preparation is outside timed windows.
Report individual seconds and nearest-rank p95 separately. First file completion
is a fixture milestone. Time the first complete useful page separately in the
application. Logical bytes read exclude metadata. Descriptor peak samples
/proc/self/fd with the first file open in each scan, including the observer.
Peak RSS is the process lifetime high-water mark in KiB on Linux.

Divide completed 4096-byte writes inside scans by scan seconds. Compare to
the same writer running alone over a matched interval, using its actual seconds.
A zero count shows no measured progress. Cancellation times run from request
to writer observation before close and to thread join. Disk bytes sum logical
file lengths after scratch removal. Peak adds the writer's maximum extent.
A separate SQLite probe limits database pages to force SQLITE_FULL, verifies
rollback and retries after reopening. It reports database growth and WAL bytes
before and after checkpoint. This exercises a page ceiling only. It cannot
establish behavior on real volume exhaustion.

#### Proposed application limits

Use a reference Linux x86-64 host with four dedicated cores, 8 GiB RAM, local
ext4 SSD and 10 GiB free. Record CPU model, kernel, filesystem, available space,
software versions and cache preparation. Run 20 matched repetitions per case
with tracking disabled, full rescans and incremental tracking. Rotate order and
use identical snapshots. Separate cold runs on a freshly booted disposable VM
from immediate warm repeats. Sample process-tree RSS and descriptor totals and
allocated scratch space every 10 ms, recording sample peaks and any higher
observed lifecycle peaks. Include child processes. Collect logical read counters
and database and journal sizes at each batch and checkpoint.

For the scale pair above, propose p95 time to first page of at most 2 s cold
and 0.5 s warm, full scan within 60 s, unchanged replay and small append within
5 s, acknowledgement within 250 ms and complete stop within 2 s. Target peak
RSS below 512 MiB, at most 128 descriptors, 256 MiB temporary space, 512 MiB
database growth and 64 MiB journal growth. Require at least 80% of unrelated
writer baseline throughput. On unchanged replay target at most 10% of full
rescan logical input bytes. Treat these as proposals pending agreement and
actual application measurements before enabling bulk operations.

Separately constrain the disposable output volume to 8 MiB and the application
to 64 MiB RAM, one at a time. Record whether pressure actually occurred. Require
visible incomplete status, preserved inputs, no unapproved removals or partial
commits, bounded shutdown and exact recovery after restoring capacity. Check
restart even after forced termination. Fixture trials alone cannot establish
application limits or recovery.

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

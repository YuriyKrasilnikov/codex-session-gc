# codex-session-gc

[![Codex](https://img.shields.io/endpoint?url=https%3A%2F%2FYuriyKrasilnikov.github.io%2Fcodex-session-gc%2Fcompatibility%2Fbadge.json)](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)

Browse Codex session storage, find stopped work, and remove selected histories
while unrelated work continues. Review the selection in the terminal interface,
use the CLI for scripted inspection, or connect an MCP client.

[Install](#download-and-install) · [Check compatibility](#diagnose-compatibility) ·
[Terminal interface](#browse-and-select) · [CLI](#cli-preview-and-cleanup) ·
[MCP](#mcp) · [Recovery](#results-after-interruption)

- Explore work groups and individual histories by project, activity and stored size.
- Preview exact selections, see retained dependencies, and protect histories with **Keep**.
- Use saved selection rules for repeatable reviews and receipts to inspect interrupted operations.
- Check signed compatibility assessments for your installed release without changing the selected assessment.

## Compatibility

The Codex badge shows the latest supported Codex CLI version for the latest
stable GC release. The qualified environment is Ubuntu 26.04 LTS x86_64 with
glibc 2.43. The matrix lists assessed versions and their conditions.
[Compatibility matrix](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)

Select stopped local work whose metadata and history references have finished
updating. Cleanup checks ownership, schema and retained dependencies. The
derived turn metadata cache can retain steering text, local image paths and
search metadata after cleanup. [Compatibility conditions](docs/compatibility.md)

## Download and install

The matched installer and bundle require Python 3.14 or newer, `uv`, a trusted GitHub CLI (`gh`) and
network access. See the [release assets](https://github.com/YuriyKrasilnikov/codex-session-gc/releases/latest).

Obtain the full 40-character assembly source commit for the selected release
independently from a trusted release record. Use a trusted `gh` whose
`attestation verify --help` includes `--repo`, `--signer-workflow`,
`--source-digest`, `--source-ref`, `--predicate-type`,
`--deny-self-hosted-runners` and `--format`. Resolve Latest once, download the
matching installer, and verify it before execution:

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

Continue after the verifier confirms the installer's assembly provenance. Keep
the same shell variables for the next commands. Stage the verified release with separately trusted absolute tool paths,
then activate it for your existing Codex home and a receipt directory **outside**
that home. Substitute the installation ID printed by staging:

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

Activation reports the exact `mcp_argv` for registering the server. It does not
change Codex configuration. If activation's result is uncertain, use the
installer's `--action reconcile` with the same installation ID rather than
repeating the switch. For an upgrade, retain the original installation while its
receipts need it. See [recovery and upgrades](docs/recovery.md#upgrade-an-installed-release).

## Diagnose compatibility

Start with a read-only local observation. Substitute the helper from the matched
installation and the Codex home you intend to inspect:

```sh
codex-session-gc --version
codex-session-gc doctor --home /absolute/codex-home \
  --helper /absolute/release/codex-session-gc-native --json
```

Doctor reports the selected support assessment separately from the observed
helper, profile and database schemas. An absent optional database, an exact
mismatch and an unavailable observation are different results. Observations are
not a global snapshot or permission to delete. SQLite may use normal locks and
WAL/SHM coordination files. Details and exit codes are in
[compatibility observations](docs/compatibility.md#read-only-compatibility-observations).

To check the signed compatibility channel explicitly:

```sh
codex-session-gc support check --codex-version 0.177.1
codex-session-gc support status
```

`check` uses the network, authenticates the catalog and saves its observation;
it leaves the selected assessment unchanged. To select an applicable verified
assessment, explicitly run `support update --codex-version 0.177.1`. `support
status` reads the last saved selection and catalog observation offline; `support
reset` selects the bundled assessment. A known withdrawal remains visible. An
offline observation cannot establish that no newer publication exists. These
commands do not install GC or authorize cleanup.

## Inspect disk usage

```sh
codex-session-gc storage --home /absolute/codex-home
codex-session-gc storage --home /absolute/codex-home --objects missing --json
codex-session-gc storage-diagnostics --home /absolute/codex-home --thread THREAD_UUID --providers --json
codex-session-gc catalogue summary --home /absolute/codex-home --rank closed_agent_bytes --json
```

Storage reports logical and filesystem-allocated bytes, including data outside
the session catalogue. Diagnostics explain observed missing objects and
relationships. `--providers` inspects bounded history headers for physical
dependencies. The catalogue summary ranks projects by `stored_bytes` by default
in both CLI and MCP. The example ranks observed closed ordinary agent bytes.
For the same ranking in MCP, pass `rank="closed_agent_bytes"` to
`catalogue_summary`. In the terminal interface, open **Storage** and choose
**Problems**. These views inspect storage; they do not select histories for
removal. Reported stored bytes are not a promise of reclaimed disk space.

## Browse and select

Open the terminal interface in an interactive terminal:

```sh
codex-session-gc ui --home /absolute/codex-home \
  --receipt-dir /absolute/receipt-directory
```

The interface can discover the matched bundled helper. Use `--helper` to select
one explicitly. The receipt directory must be outside the Codex home.

1. Browse work groups or individual histories. Filter by project, activity,
   size, archive state or type. Enter expands a group and Space toggles a history.
2. Choose **Review selection** to inspect all selected IDs, including those hidden
   by filters. A contextual parent is not selected automatically.
3. Choose **Back** or press Esc, then choose **Preview**. Review the fresh preview, exact
   IDs and retention reasons. Type `DELETE` and choose **Execute DELETE** only
   when you authorize that selection. Native checks can still refuse or narrow it.

Highlight a history and press `k` to set **Keep** or `u` to clear it. Keep
protects the exact history across manual and rule-based cleanup. Restart older
cleanup clients on a Keep-capable release before relying on the mark. See
[Keep commands and recovery](docs/contract.md#protect-a-history-with-keep).

Attached histories may retain their source. Review and remove chosen attachments
with their own confirmation and receipt, then preview the source again. See
[attachment cleanup](docs/contract.md#clean-up-an-attachment-and-its-source).
For repeatable selections, [save a cleanup rule](docs/contract.md#saved-selection-rules).

## CLI preview and cleanup

The CLI can preview a stopped work root and an exact selected child. The example
uses no age filter; replace both UUIDs with the IDs you reviewed:

```sh
codex-session-gc plan --online --home /absolute/codex-home \
  --closed-work PARENT_UUID --select-thread CHILD_UUID --json
```

Inspect the complete report, including candidates, retained dependencies and
errors. A preview is conditional and is not an executable saved plan. The
following command performs deletion after fresh checks. **CLI `apply` does not
ask for a second confirmation.** Run it only after authorizing the exact request:

```sh
codex-session-gc apply --online --home /absolute/codex-home \
  --closed-work PARENT_UUID --select-thread CHILD_UUID \
  --helper /absolute/release/codex-session-gc-native \
  --receipt /absolute/new-cleanup.sqlite --json
```

Use a new receipt outside the selected home. To select by age, add an explicit
UTC `--cutoff` to both commands. Without `--select-thread`, a cutoff is required
and the request considers the work's root and descendants subject to eligibility
and retention checks. The preview can differ from the eventual outcome. More
about selection, ownership and outcomes is in the [cleanup contract](docs/contract.md).

## MCP

Activation prints an `mcp_argv` array with the installed server, home, helper,
receipt directory and installation context. Use those exact arguments when
registering the server with `codex mcp add`. For example, with the paths and ID
from activation substituted:

```sh
codex mcp add codex-session-gc -- /absolute/release/venv/bin/codex-session-gc \
  mcp --home /absolute/codex-home \
  --helper /absolute/release/codex-session-gc-native \
  --receipt-dir /absolute/receipt-directory \
  --support-install-dir /absolute/application-directory \
  --support-installation-id INSTALLATION_UUID
codex mcp get codex-session-gc --json
```

Reconnect the client after changing registration. A configuration read describes
the configured command, not the server already answering an existing connection.
Call `compatibility_status` on that connection to observe the responding server.

Use `query_catalogue`, `catalogue_summary` and `session_details` to inspect
histories. `storage_overview`, `storage_objects`, `storage_diagnostics`,
`storage_diagnostic_subjects` and `storage_explain` inspect storage. To clean up,
call `prepare_cleanup` with explicit thread IDs, review its conditional report,
and explicitly authorize `apply_cleanup` with the returned confirmation fields.
The digest binds the selection to its confirmation. Apply requires explicit consent.
Keep the operation UUID for status and recovery. `keep_status` inspects marks, while `keep_set` and
`keep_clear` change them in cleanup-enabled mode. Add `--read-only` to the server arguments for observation
without MCP apply or reconciliation. See [observation and confirmation](docs/contract.md#observation-and-confirmation).

## Results after interruption

Keep the original receipt after cancellation, disconnect, a partial or unknown
result, or a lost response. Do not repeat deletion to discover the outcome:

```sh
codex-session-gc reconcile --online --receipt /absolute/cleanup.sqlite --json
```

Reconciliation observes the saved attempt and never redispatches deletion or
continues work that was not dispatched. In MCP, use the original operation UUID
with `cleanup_status` or `reconcile_cleanup`. Missing evidence can remain unknown.
Keep the original consumer for older receipts that require it. See
[recovery receipts](docs/recovery.md).

## Metadata and AI clients

Reports can contain session titles, working directories, IDs, timestamps, sizes
and relationships. MCP sends these to its client, which may include them in
requests to its configured model provider. Read-only mode limits changes and can still expose this metadata. Share only the minimum redacted diagnostic information
needed and do not publish raw receipts or conversation transcripts.

## Source checkout

From the root of a source checkout, install the locked dependencies.

```sh
uv sync --locked
```

Use `.venv/bin/python -m codex_session_gc` in place of `codex-session-gc`
in the examples. Cleanup requires the qualified helper from the matching release
bundle and its absolute path passed with `--helper`. A rebuilt helper with a
different digest needs separate qualification. See the [native build guide](native/README.md).

## More information

- [Compatibility and support assessments](docs/compatibility.md)
- [Cleanup contract](docs/contract.md)
- [Architecture](docs/architecture.md)
- [Recovery and upgrades](docs/recovery.md)
- [Releases](https://github.com/YuriyKrasilnikov/codex-session-gc/releases)

## License

Licensed under [Apache-2.0](LICENSE). [NOTICE](NOTICE) and `third_party` retain
upstream attribution and dependency notices.

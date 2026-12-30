# Install a verified release

Use the matched installer, Python package and native helper for **Ubuntu
26.04 LTS x86_64 with glibc 2.43**. Check the [compatibility matrix](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)
for the build and Codex version you use. If replacing an installation, start
with [upgrade and receipt recovery](recovery.md#upgrade-an-installed-release).

## Verify the installer

You need network access and independently trusted copies of Python 3.14 or
newer, `uv` and GitHub CLI (`gh`). Check that `gh attestation verify --help`
lists all the options in the verification command below. Use the same shell
throughout and stop if any command fails.

Use a GitHub CLI account signed in to `github.com` under your normal home
directory. Staging verifies the bundle in a separate process with prompts
disabled. It receives neither environment tokens (`GH_TOKEN`, `GITHUB_TOKEN`)
nor custom `GH_CONFIG_DIR` or `XDG_CONFIG_HOME` settings.

Pick a stable tag from the [release assets](https://github.com/YuriyKrasilnikov/codex-session-gc/releases/latest).
Independently obtain the full 40-character commit of the **GC assembly**
on `main` from a trusted release record. This identifies the source used to
build that release. Do not infer it from the current branch head or the
download itself. If you cannot establish it, stop here.

Replace the example tag and commit below. Use the absolute paths of your
trusted executables. Check sign-in privately with the default configuration.
Keep the account details and command output private.

```sh
GC_RELEASE=v0.10.0
GC_ASSEMBLY_COMMIT=FULL_40_CHARACTER_ASSEMBLY_COMMIT
GH=/absolute/path/to/gh
UV=/absolute/path/to/uv
PYTHON=/absolute/path/to/python3.14
GC_INSTALLER="codex-session-gc-installer-${GC_RELEASE#v}.pyz"
env -u GH_TOKEN -u GITHUB_TOKEN -u GH_CONFIG_DIR -u XDG_CONFIG_HOME \
  "$GH" auth status --hostname github.com
```

Once sign-in succeeds, download into a new directory you control.

```sh
mkdir -m 700 codex-session-gc-download &&
  cd codex-session-gc-download &&
  "$GH" release download "$GC_RELEASE" --repo YuriyKrasilnikov/codex-session-gc \
    --pattern "$GC_INSTALLER"
```

Verify the downloaded file **before running it**.

```sh
"$GH" attestation verify "$GC_INSTALLER" \
  --repo YuriyKrasilnikov/codex-session-gc \
  --signer-workflow YuriyKrasilnikov/codex-session-gc/.github/workflows/artifacts.yml \
  --source-digest "$GC_ASSEMBLY_COMMIT" --source-ref refs/heads/main \
  --predicate-type https://slsa.dev/provenance/v1 --deny-self-hosted-runners \
  --format json
```

Continue only if verification succeeds for the expected workflow and commit.
Keep the verified file unchanged.

## Stage the matched bundle

```sh
"$PYTHON" -I "$GC_INSTALLER" --release "$GC_RELEASE" \
  --action stage --gh "$GH" --uv "$UV" --python "$PYTHON"
```

If staging reports `verifier_failed` after the installer passed verification,
[check sign-in again](#verify-the-installer). The first check may have used
credentials unavailable during staging. Stop if verification still fails.

Check for `staged` and the expected version. Save the returned `installation_id`
and `release` directory. Staging leaves the current launcher in place.

## Activate the release

Use the saved ID, the existing Codex home you intend to inspect and a private
receipt directory **outside** that home. Adjust the example paths first.

```sh
GC_ID=INSTALLATION_UUID
GC_HOME="$HOME/.codex"
GC_RECEIPTS="$HOME/.local/state/codex-session-gc/receipts"
"$PYTHON" -I "$GC_INSTALLER" --action activate \
  --installation-id "$GC_ID" --home "$GC_HOME" --receipt-dir "$GC_RECEIPTS"
```

Activation switches the launcher. Keep the returned `mcp_argv` array for the
exact executable and helper paths. Check the switch and the version at the
default launcher path.

```sh
"$PYTHON" -I "$GC_INSTALLER" --action status --installation-id "$GC_ID"
"$HOME/.local/bin/codex-session-gc" --version
```

Look for `active` and the version in the tag without its leading `v`.
If activation was interrupted, check status with the same ID. For an unsettled
activation intent, use `--action reconcile` in place of `--action status`.
Do not repeat the switch. [Recovery and upgrades](recovery.md#upgrade-an-installed-release)
covers ambiguous results, unmanaged launchers and custom directories.

**Next, [review a project](getting-started.md).** No client configuration is
needed. [Registering an MCP server](mcp.md#register-the-installed-server) and
[selecting a support assessment](compatibility.md#selecting-an-assessment)
are separate actions.

## Source checkout

From the root of a source checkout, install the locked dependencies.

```sh
uv sync --locked
```

Use `.venv/bin/python -m codex_session_gc` in place of `codex-session-gc`
in the examples. Cleanup requires the qualified helper from the matching release
bundle and its absolute path passed with `--helper`. A rebuilt helper with a
different digest needs separate qualification. See the [native build guide](../native/README.md).

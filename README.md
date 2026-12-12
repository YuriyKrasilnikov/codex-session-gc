# codex-session-gc

[![Codex](https://img.shields.io/endpoint?url=https%3A%2F%2FYuriyKrasilnikov.github.io%2Fcodex-session-gc%2Fcompatibility%2Fbadge.json)](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)

Find which projects use the most Codex session storage. Preview exactly which
histories you could remove, see what needs to stay, and protect conversations
with **Keep**. Clean up stopped local work while unrelated work continues.

**[Review your first project](docs/getting-started.md)** ·
[Install](#download-and-install) · [Versioned guides](docs/index.md) ·
[Online guides](https://YuriyKrasilnikov.github.io/codex-session-gc/guides/) ·
[Recover a lost result](docs/recovery.md) ·
[Get help](https://github.com/YuriyKrasilnikov/codex-session-gc/blob/main/SUPPORT.md) ·
[Report a vulnerability privately](https://github.com/YuriyKrasilnikov/codex-session-gc/security/advisories/new)

## Compatibility

Qualified on **Ubuntu 26.04 LTS x86_64 with glibc 2.43**. The badge shows the
latest supported Codex CLI for the latest stable GC release. Check your exact
build and Codex version in the [compatibility matrix](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/).
[Compatibility conditions](docs/compatibility.md) explain what the checks cover
and which cached metadata can remain after cleanup.

## Download and install

[Verify the installer and activate a matched release](docs/install.md).
You’ll need Python 3.14 or newer, `uv`, GitHub CLI and network access.
Already installed? [Upgrade without losing recovery options](docs/recovery.md#upgrade-an-installed-release).

## Diagnose compatibility

[Check the local helper and databases](docs/getting-started.md#diagnose-compatibility)
separately from the [selected support assessment](docs/compatibility.md#selecting-an-assessment).

## Inspect disk usage

[Rank projects by stored bytes](docs/getting-started.md#inspect-disk-usage)
or [investigate missing files](docs/cleanup.md#inspect-disk-usage).

## Browse and select

[Open the terminal interface](docs/getting-started.md#browse-and-select)
to review a selection without deleting it. [Protect a history](docs/cleanup.md#protect-a-history-with-keep)
or [save a rule](docs/cleanup.md#saved-selection-rules) for later reviews.

Press **F1** in the terminal interface for help with the current view.
In the CLI, run `codex-session-gc explain` to list offline topics or
`codex-session-gc explain keep` to understand a protection mark.
MCP clients can ask `explain` about the same topics.

## CLI preview and cleanup

[Preview exact IDs](docs/getting-started.md#preview-with-the-cli).
[CLI cleanup](docs/cleanup.md#cli-preview-and-cleanup) deletes without a second prompt.

## MCP

[Register the server](docs/mcp.md#register-the-installed-server) and
[verify which version answers your client](docs/mcp.md#verify-the-actual-connection).

## Results after interruption

**Do not repeat deletion.** [Recover with the original receipt or operation ID](docs/recovery.md).

## Metadata and AI clients

[Check what the client can share](docs/mcp.md#metadata-and-ai-clients) before connecting.

## Source checkout

[Run from source](docs/install.md#source-checkout) · [Build the native helper](native/README.md) ·
[Contribute](https://github.com/YuriyKrasilnikov/codex-session-gc/blob/main/CONTRIBUTING.md)

## More information

[Help and workflows](docs/index.md) · [Cleanup contract](docs/contract.md) ·
[Architecture](docs/architecture.md) · [Releases](https://github.com/YuriyKrasilnikov/codex-session-gc/releases)

## License

Licensed under [Apache-2.0](LICENSE). [NOTICE](NOTICE) and `third_party` retain
upstream attribution and dependency notices.

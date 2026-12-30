# codex-session-gc

[![Codex](https://img.shields.io/endpoint?url=https%3A%2F%2FYuriyKrasilnikov.github.io%2Fcodex-session-gc%2Fcompatibility%2Fbadge.json)](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)

Find which projects use the most space in your local Codex history.
Preview a whole work group or remove selected agent histories while
keeping the parent conversation. The preview shows **what you
selected, what must stay and why**.

## Download and install

One installer sets up the CLI, terminal interface, MCP server and matching
native helper. You need Python 3.14+, `uv`, GitHub CLI and network access.
Choose a [stable release](https://github.com/YuriyKrasilnikov/codex-session-gc/releases)
and [verify the installer before running it](docs/install.md).

### Compatibility

The badge shows the newest supported Codex CLI for the latest stable release.
Check your exact versions in the [compatibility matrix](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/).
The tested platform is Ubuntu 26.04 LTS on x86_64 with glibc 2.43.
After a Codex update, [check the new version](docs/compatibility.md#selecting-an-assessment)
before cleaning up.

## Review your first project

Try a preview without deleting anything. The terminal interface opens
`CODEX_HOME` if set, otherwise `~/.codex`. Press **F1** for help.

```sh
codex-session-gc ui
```

1. In **Project summary**, choose **Closed ordinary agent bytes** to rank
   projects by the combined size of their closed agents’ histories.
   Press **Enter** on a project to filter the list.
2. In **Works**, press **Enter** to expand a group. Press **Space** on
   one agent's row. Selecting the group can include multiple histories.
3. Open **Review selection**. Check every selected ID, including those
   hidden by filters. Make sure the parent conversation is unselected.
4. Press **Esc**, then choose **Preview**. Read the candidates and retention
   reasons. Leave confirmation empty and choose **Cancel / Back**.

Rankings use known bytes. A `+` in the terminal or `>=` in the CLI marks
a lower bound.
Even a complete total cannot predict how much space cleanup will free.
[Read the storage report](docs/cleanup.md#inspect-disk-usage).

## Review project files

The v0.10.0 release does not include the project file tools described below.
Use the session review above with that release.

Track build outputs separately from Codex histories. A project can
[register a group of files](docs/getting-started.md#register-project-files),
see which tasks use them and protect a shared report. Start with
[read-only review](docs/getting-started.md#review-registered-files).
This works without a Codex home or native helper.

The project decides which outputs it can release. Only consider
[removing finished outputs](docs/cleanup.md#finished-build-outputs)
when the project controls writes and name reuse through completion.
Deleting a session never authorizes removal of its outputs.

## What stays and why

If a conversation needs an earlier history, the preview identifies the
dependency and keeps that history.
Press **k** on an important history to mark it [Keep](docs/cleanup.md#protect-a-history-with-keep).
Manual selections and [saved rules](docs/cleanup.md#saved-selection-rules)
respect that mark until you clear it with **u**.

Stop the selected work and let metadata and history updates finish.
A **closed** label alone cannot rule out an active writer. Unrelated work
can continue. To delete in the terminal, review a fresh preview, type
`DELETE` and choose **Execute DELETE**. Final checks can still
narrow or refuse the request. [Review the procedure](docs/cleanup.md#browse-and-select).

## CLI and MCP

List the top five projects by known size, then look up a retention code offline.

```sh
codex-session-gc catalogue summary --home "${CODEX_HOME:-$HOME/.codex}" --limit 5
codex-session-gc explain required_by_retained_consumer
```

Use `plan` to [preview one agent](docs/getting-started.md#preview-with-the-cli).
**CLI `apply` permanently deletes histories without a second prompt.**

With MCP, start the server with `--read-only` to inspect histories, preview
cleanup and ask `explain` about a retention code. Without that flag, clients
can also change Keep marks, delete histories and append recovery evidence.
Your client may send titles, paths and IDs to its model provider.
[Connect and verify the server](docs/mcp.md).

## Results after interruption

**If a reply goes missing, do not repeat deletion.** Keep the original
installation and receipt. Use the receipt path printed by the terminal or
call `cleanup_status` in MCP with the original operation ID. A receipt can help
verify the outcome. It cannot restore deleted histories.
[Recover a result or upgrade safely](docs/recovery.md).

## Help and development

Use the [packaged guides](docs/index.md) for this version and the
[online guides](https://YuriyKrasilnikov.github.io/codex-session-gc/guides/) for current documentation.
[Get help](https://github.com/YuriyKrasilnikov/codex-session-gc/blob/main/SUPPORT.md)
without posting session data. [Report vulnerabilities privately](https://github.com/YuriyKrasilnikov/codex-session-gc/security/advisories/new).

All three interfaces share one [cleanup contract](docs/contract.md).
To [run from source](docs/install.md#source-checkout), install the locked
dependencies. Session cleanup also needs a [matching native helper](native/README.md).
See the [architecture](docs/architecture.md) for how the components fit
together and the [contributor guide](https://github.com/YuriyKrasilnikov/codex-session-gc/blob/main/CONTRIBUTING.md) for testing.

## License

Licensed under [Apache-2.0](LICENSE). [NOTICE](NOTICE) and `third_party`
retain upstream attribution and dependency notices.

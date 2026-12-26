# Review your first project

Find a directory with large session histories, inspect one history and leave
without deleting anything. [Install a verified release](install.md) first.
Keep reports local because titles, paths and IDs can identify private work.

For project files without a Codex home or session helper, skip to
[register project files](#register-project-files).

## Diagnose compatibility

Set these shell variables to the first item in activation’s `mcp_argv` and the
values following `--home`, `--helper` and `--receipt-dir`. Use the same shell
for the rest of this guide.

```sh
GC=/absolute/release/venv/bin/codex-session-gc
GC_HOME=/absolute/codex-home
GC_HELPER=/absolute/release/codex-session-gc-native
GC_RECEIPTS=/absolute/receipt-directory
"$GC" --version
"$GC" doctor --home "$GC_HOME" --helper "$GC_HELPER" --json
```

Check the GC version, helper digest and database schemas. An absent optional
database is allowed. If a check fails or the helper is unavailable, verify the
paths against the same installation and check file access. You can still try
the catalogue below. Stop before cleanup until you understand the result.

[Doctor](compatibility.md#read-only-compatibility-observations) reports local
facts separately from the selected support assessment. The checks observe
different moments and do not authorize deletion. SQLite may use normal locks
and WAL/SHM coordination files.

## Inspect disk usage

```sh
"$GC" catalogue summary --home "$GC_HOME" --limit 5
```

Read the `total` for each project, grouped by the working directory recorded
in each history. The default ranking uses stored bytes. Imagine these excerpts
from two projects.

| Directory | Total | What you know |
| --- | --- | --- |
| `/demo/web` | `3 histories, 9437184 B, 0 incomplete` | 9 MiB observed |
| `/demo/api` | `2 histories, >=4194304 B, 1 incomplete` | At least 4 MiB, possibly more than web |

In JSON, an incomplete total has `stored_bytes: null` and a lower bound in
`known_stored_bytes`. Even an exact total cannot predict reclaimed space.

- **No matches** (for example, `0 histories, 0 B, 0 incomplete` with no
  diagnostics). Clear filters and confirm that Codex uses this home. A new
  home may have nothing to review.
- **Unavailable or changing data**. Read the diagnostics, check access and
  retry after writes settle. A failed read cannot establish an empty catalogue.
  [Inspect storage](cleanup.md#inspect-disk-usage) to investigate missing files.

## Browse and select

Open the terminal interface. The receipt directory must be outside the home.

```sh
"$GC" ui --home "$GC_HOME" --helper "$GC_HELPER" --receipt-dir "$GC_RECEIPTS"
```

Press **F1** for offline help with the current screen, field or highlighted
row. In Preview, match the reason beside each retained ID to its explanation.
Use the arrow keys or Page Up and Page Down to scroll. **Esc** or **F1**
returns to the same screen. Opening help leaves your selection and typed
confirmation intact. It starts no scan and opens no links. A running task
can still finish while you read.

1. Choose **Project summary**. Highlight a directory, check its full path in
   the details and press Enter to filter the list. This selects no histories.
2. In **Works**, press Enter to expand a stopped work group. Move to an
   individual history and press Space. On a group row, Space can select
   multiple matching histories.
3. Choose **Review selection**. Check every ID, including any hidden by
   filters. A parent shown for context can remain unselected.
4. Press Esc to go back, then choose **Preview**. Compare the candidates with
   your selection and read why any histories must stay. If nothing qualifies,
   leave the selection alone. A protected history or a dependency may need
   to remain even after work stops.
5. **Leave the confirmation field empty.** Choose **Cancel / Back**, then
   **Quit**. The preview makes no deletion request.

## Preview with the CLI

If you already know the stopped work’s root ID and the exact child ID, you
can skip the terminal interface. Replace both placeholders. The project
summary alone cannot identify the child.

```sh
"$GC" plan --online --home "$GC_HOME" \
  --closed-work PARENT_UUID --select-thread CHILD_UUID --json
```

Only the child is requested. Read `deletions`, `retained` and `errors` when
present. A refusal may return only an error report. Stop here. The report
describes current conditions and cannot be
executed as a saved plan.

[All guides](index.md) · [Compatibility](compatibility.md) · [Recovery](recovery.md)

## Register project files

Use this route independently of the session commands. Set `GC` to the
installed `codex-session-gc` executable. Suppose Atlas has generated a report
and a script in `/work/atlas/out`. Choose a private service directory outside
the output tree. Use absolute paths without symlinks or parent traversal.

The trusted local operator initializes the registry once and grants rights.
Repeat `--service-root` for each additional service location, including session
storage, databases, logs, receipts and temporary service files. The registry
directory is already excluded.

```sh
mkdir -m 700 "$HOME/atlas-state"
DB="$HOME/atlas-state/resources.sqlite"
"$GC" resources init --registry "$DB" --service-root /work/service/logs
"$GC" resources grant --registry "$DB" --actor builder --project atlas \
  --root /work/atlas/out --right observe --right register --right protect
"$GC" resources discover --registry "$DB" --actor builder
```

Keep launch arguments and database access under operator control. The actor
name selects an existing grant. Anyone with direct access to the same account
and database can act outside this protocol. To allow observation alone, grant
a separate actor only `--right observe`. Repeat `--root` for additional
directories and `--session` for permitted session identifiers. Running `grant`
again replaces the whole grant. To withdraw it, run
`"$GC" resources revoke --registry "$DB" --actor builder`.

Submit one UTF-8 JSON object on stdin. The CLI reads up to 2,000,000 bytes.
The normalized action and data must also fit 2,000,000 ASCII characters after
JSON escaping. Keep metadata short and omit dialogue, commands, output and
file contents.

```sh
"$GC" resources register --registry "$DB" --actor builder <<'JSON'
{
  "request_key": "build-41-files",
  "group": "build-41",
  "task": "build",
  "producer": "compiler",
  "purpose": "review build output",
  "tags": ["reporting"],
  "review_at": "2027-03-01T00:00:00Z",
  "items": [{"path": "/work/atlas/out/report"}, {"path": "/work/atlas/out/script"}]
}
JSON
```

Save the returned `group_id` and each accepted `resource_id` and `version_id`.
Check accepted and rejected item indexes, rejection reasons, `unchecked` and
`complete`. A complete submission can include rejected files. If a reply is
lost, repeat the identical request, including its key. Use a new project-wide
key for every different write.

For more than 256 items, send chunks of up to 256 each. Set `chunked` to
`true` and report how many items remain in `unchecked`. On each append supply
the returned `group_id`, original group label, remaining count and a fresh
key. When the count reaches zero, send `resources complete` with just
`group_id` and a fresh `request_key`.

Substitute the returned IDs to inspect the group, correct the report's purpose
and record use by another task. Registration alone does not claim active use.

```sh
echo '{"group_id":"GROUP_ID"}' | "$GC" resources lookup --registry "$DB" --actor builder
echo '{"request_key":"edit-41","version_id":"VERSION_ID","decision":"annotate","purpose":"release report"}' |
  "$GC" resources decide --registry "$DB" --actor builder
echo '{"request_key":"use-41","version_id":"VERSION_ID","decision":"use","task":"publish"}' |
  "$GC" resources decide --registry "$DB" --actor builder
echo '{"version_id":"VERSION_ID"}' | "$GC" resources events --registry "$DB" --actor builder
```

See [resource tools](mcp.md#resource-tools) for the shared request fields and
[registry storage](contract.md#shared-resource-registry) for restart behavior.

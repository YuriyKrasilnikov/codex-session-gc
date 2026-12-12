# Review your first project

Find a directory with large session histories, inspect one history and leave
without deleting anything. [Install a verified release](install.md) first.
Keep reports local because titles, paths and IDs can identify private work.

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

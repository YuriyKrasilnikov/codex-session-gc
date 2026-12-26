# Help users decide whether to upgrade

Use this for an identified release when people need to know what changes, whether their current state is supported and how to recover. Prepare it against the actual artifact. Keep candidate observations separate from verified public availability.

## Release starter

```markdown
# [Product and exact version]

[Who benefits, what changed from the previous version and a material limit.]
[Supported environments, artifact identity, how to obtain and verify it,
and the matching guide.]

## Moving from [supported earlier state]
[What stays compatible? What needs conversion, in which order and why?]
[What to preserve before starting and how to tell if a step already ran.]

## Confirm or recover
[Representative action and expected result, including an older input.]
[Failure signal, safe recovery, limits on reversal and how to recheck.]
[Known limitations and any outstanding checks that matter to this audience.]
```

**Example.** “Version 2 still reads version 1 definitions. Old setup records establish only that a definition existed. Run a sample event to confirm the current handler. If it never appears, preserve the old configuration and check the connection before relying on the new display.”

Try a retained definition with no event as well as a fresh connected one. If only the fresh case ran, keep compatibility pending. Do not promise restoration from an untested backup.

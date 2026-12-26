# Teach an operation and a way back

Use this for a person carrying out a task when the README alone would leave a consequential step, condition or failure unexplained. Extend the guide that owns the operation. Put internal details in the appropriate maintainer source when audiences differ.

## Guide starter

```markdown
# [Do a specific task]

Use this with [supported version and conditions] to [result].
Before starting, check [prerequisites, permissions and existing state].

1. [Action on a representative input.]
2. [Observation that distinguishes success from partial completion.]
3. [Next action for the confirmed state.]

## If [recognizable symptom]
Check [evidence] to distinguish [possible causes]. Preserve [existing work].
[Safe recovery and how to verify it.] If [unresolved condition], stop
[affected step] and take [permitted evidence] to [responsible role].

## For maintainers
[Which component owns the state, what it promises its callers, how the
result is obtained, what makes it stale and how to repeat the check.]
```

**Example for version 2.** Select the intended client and check. **Found** means the definition is present. **Enabled** means the client selected it. Run the agreed sample event and match its record to the event and handler version before reporting **Observed**. The event result tells you whether the check passed or refused the action.

If the definition is present but disabled, keep the current configuration and ask its owner to verify the connection. After an authorized repair, use a fresh sample. A record from the previous handler version cannot confirm the new one.

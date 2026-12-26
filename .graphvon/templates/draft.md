# Plan and report a change in one Draft

Use this for contributors and reviewers where a linked Draft pull request carries the plan. Keep the current project template, including any required evidence marker. Use this starter only where a form is missing. Preserve the early plan so later readers can tell what changed.

## Draft starter

```markdown
# [Change and intended effect]

## Issue and scope
[Issue reference, criteria covered and remaining, intended state at merge
and what has been verified about closure for each affected Issue.]
[Original outcome and recipient, current governing sources and independent
inventory of obligations. A partial change leaves the whole outcome open.]
[Current requester choice and scope only where personal acceptance was requested.]

## Implementation plan
1. [Component, change, reason, dependencies and what unblocks this step.]
2. [Where relevant, compatibility, order of transition and recovery.]

## Planned verification
[Criterion and step] — under [version and conditions], try [case].
Expect [observable difference from a plausible failure].
[For required controls, the actual invocation before effect, refusal and valid
retry. Distinguish installed, active and observed. Where relevant, repeat
after update, interruption, return and cleanup with shared or active consumers.]

## Actual changes and results
[What is pending. Later, actual changes, deviations and their reasons.]
[Reviewed revision, check conditions, observations and limits.]
[Per Issue, integrated revision, coordinator's technical conclusion on all
criteria, requested personal decision if any, authorized decision and actual state.]
[Each branch and worktree, verified release or reason for retention.]
[Each outstanding criterion or action, owner, next step and retry condition.]
[Actual recipient handoff, retained recovery inputs and checks still pending.
Only include information these readers may receive.]
```

**Example.** “Covers disconnected checks only. Change the viewer to use the selected handler’s event record because a definition survives disconnection. Disable the handler on a sample, retain its definition and expect Found. The matching event check remains for the client maintainer after the next build. Leave the Issue open.”

Before merge recheck the current criteria, requester choices, links, messages and merge settings. A passing disconnected case leaves successful invocation untested. After merge and on resumption the coordinator compares what landed with each Issue, resolves feasible gaps and verifies tracker and branch outcomes independently. Update this record even if a notification was missed. Keep each remaining criterion visible until accepted.

When the project selects a completion control, run it on current independent obligations before delivery and honor its hold. Record the actual invocation and result. A Stop response can request continuation after the first message is visible; it cannot establish a refusal before that delivery. Partial progress may continue while full completion remains open.

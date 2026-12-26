# Explain a choice that affects other work

Use this when maintainers need to know who owns a decision, why a boundary exists or when to revisit it. Put the answer in the project’s existing decision source. A short reversible choice can stay in its task.

## Decision starter

```markdown
# [Question or choice]

[Proposed, accepted or superseded] by [responsible role] for [scope].
[Source and revision, current constraints and related decisions.]

[Consumers] need [contract] when [conditions]. [Owner] controls [state].
[Parts] change together because [reason]. [Other parts] may depend on
[interface]. Keep [shared constraint] intact across them.

Choose [option] over [credible alternative] because [observable difference
under these constraints]. Transition by [steps, cost, compatibility and way
back]. Update [affected callers, guidance and checks].

Verify [normal case and a case that exposes a wrong boundary].
[Observed result, limits, acceptance owner and outstanding work.]
Revisit when [trigger]. [Replacement and remaining users if superseded.]
```

**Example.** A viewer and an exporter must agree on which runs count. The run recorder owns event identity. Both readers use its verdict so a change in matching rules has one home. Inferring a run from a local definition would work on a connected example and fail on a disconnected one. Compare both readers on each case before switching. Keep the prior interface until the exporter migrates.

A project with disconnected readers might instead require a versioned snapshot and an explicit expiry rule. Check that choice against its own freshness requirement. Packaging both readers together settles neither question.

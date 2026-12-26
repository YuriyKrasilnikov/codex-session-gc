# Describe a result someone can accept

Use this when the project tracks requirements in Issues. Start with its current form and place the answers there. Use the starter below only for a missing form. A project with local task records can keep using them.

## Issue starter

```markdown
# [Outcome and affected workflow]

## Current problem and impact
[Who encounters what, under which conditions, and why does it matter?]

## Expected behavior
[What should they be able to do or tell?]
[Name the intended recipient and original outcome independently of a proposed
implementation or split. How will that recipient verify the delivered result?]

## Scope and constraints
[Supported cases, existing behavior to preserve and material boundaries.]
[Where relevant, shared or active consumers, required controls, update,
interruption, return and cleanup conditions that must hold together.]
[If the requester explicitly chose personal acceptance, identify the outcome
and the current decision. Otherwise omit this prompt.]

## Acceptance criteria
- [ ] Given [condition], [action] produces [observable result].
- [ ] Under [confusable failure or edge condition], [distinguishing result].

## Examples, relationships and open questions
[What is agreed, what depends on another decision, who can make it and
what would let the affected work proceed? What can continue now?]
```

**Example.** A maintainer sees a definition after disconnecting a check and assumes it ran. With the definition present and the handler disabled, the viewer should report **Found**. With a matching event from the current version, it should report **Observed**. A check for the presence of a status label would pass both cases with the wrong result.

Keep an agreed clarification in the same Issue. Use the linked Draft for the approach and its checks. Include only information that Issue readers may receive.

At delivery the coordinator checks every criterion across all contributing changes, even if the Issue already closed. Record the technical conclusion, revision and evidence, any requested personal decision, authorized acceptance and actual tracker state. For partial work identify the remaining criterion, reason, next action, responsible role and retry condition. Correct premature closure when authorized. A plan or silence creates no personal review requirement.

Recover the current obligations independently of the delivery's submitted list. A passing child task or matching incomplete inventories cannot establish the original outcome. Preserve adequate local practices; a new template does not replace the project's decisions.

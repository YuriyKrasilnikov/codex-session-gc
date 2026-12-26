---
name: graphvon-adopt
description: Use when adopting Graphvon for a first task or revising a project’s engineering practice. Find the current decision, start missing work and choose, adapt or create the skills and checks the project needs.
---

# Start with the work

For a request like “$graphvon-adopt Help analysts open reports saved before the upgrade without losing filters”, return a usable task, the decisions you can reuse, work started for each gap and the next observable check.

## Find the project’s answers

Start read-only in the intended project. A preview leaves it unchanged. A Git repository with no commits is enough. If Git has yet to be initialized, explain that prerequisite for connecting the project. A local task can be prepared without a remote, credentials, an Issue or a running hook. Follow the project’s existing authoring, review and assignment procedures wherever they apply.

1. Read the request, applicable instructions and specifications, current decisions, task and review records, and the actual work in progress. Include inherited and shared constraints, pending proposals, local changes and existing checks. Determine who can change each rule, who implements it and who accepts the result.
2. Use the project’s declared sources and locations. Read the project’s accepted selection and decision records. In Graphvon version 1, `method` names the project TOML file, by default `.graphvon/method.toml`. Treat a profile as data. Check format support, scope, precedence and references against the originals. A narrower decision needs authority to change a broader obligation.
3. For each needed input, follow the project’s binding or the selected distribution’s inventory to its provider, role, exact revision and location. Check the contents, dependencies and right to use them as the recipient. Match the intended skill to the actual source loaded in the session. Resolve competing copies with the owner if the choice is unclear. A nearby file with the same name, even a readable `README.md`, cannot establish that identity.
4. For each action match its requirements, conditions and joint constraints to current evidence. Keep equivalent local solutions, including differently named ones. Explain justified omissions. Distinguish a confirmed gap from a conflict, inaccessible source, unsupported version or unknown result. In the latter cases name the affected action, owner and evidence or decision needed to resume. Continue independent work.

### Find each input by role

For Graphvon version 1, use the project’s retained setup selection (the `--profile` input and applicable defaults). With `handlers` set to `{}` and `codex` set to `false`, preparation can proceed without a generated hook profile. Check any active bindings against the selection.

- Look up each skill in `skills` and each form in `templates` by its own key. Each value gives the exact path from the project root. An omitted map uses its defaults. An explicit map selects only its entries, even when empty.
- The default skills are `graphvon-adopt` and `graphvon-documentation`, each at `.agents/skills/<name>/SKILL.md`. The default forms under `.graphvon/templates/` are `README.md` for `readme`, `commit.txt` for `commit` and the matching `.md` file for each of `task`, `decision`, `guide`, `release`, `site`, `issue` and `draft`. The bundle supplies the starter forms under `templates/`.
- The forms are inputs. `documents` identifies project files and headings to check. `message` sets requirements for the actual commit message. Selecting a form alone decides neither the output nor the check. Even when the default forms include `site`, a project without a site checks its own reader entry and skips site publication.

For example, if `templates` maps `task` to `cards/intake.md` and `guide` to `manual/howto.md`, read those two paths independently. Reject a neighboring `manual/guide.md`. For an unselected role, keep an adequate local procedure or propose a starter for an actual gap. If a selected input disappears, hold its dependent action and ask its owner to restore it or review a replacement. Verify the effective selection again before resuming.

### When the project uses a Graphvon version 1 method

Use the matching `graphvon.method` provider. Read the exact selected file with `load_method(path)` or validate proposed text with `parse_method(text)`. A `MethodError` holds use of that mapping. Report its kind to the maintainer. Never fall back silently to the starter.

- Trace each requirement to its source and revision. Check prerequisites, shared conditions and state ownership. For each required condition the project selects one adequate practice. The starter’s manual practices begin as proposals. Record local choices under their own source and revision, preserving the original starter.
- Run `resolve(method, scope, facts)` for each concrete scope. Supply `Facts` with observed source revisions, verified mechanism versions in the intended mode, the subject and conditions for each check, and evidence on its original basis. A declaration cannot prove availability.
- That call checks the working file alone. For comparison, obtain the rule owners’ independent v1 requirements for the scope, including operations, prerequisites, shared rules and authorized exclusions. Use `resolve(method, scope, facts, expected=expected, assessments=assessments)`. The project decides what evidence suffices and who can assess it. Obtain independent assessments of the exact subject and observation, then recheck affected dependents in order.
- Use the selected practice and its check. Follow each hold to its reference, owner and next step. For covered operations require positive membership in `available` before relying on that result. An unlisted operation has no decision. Assessment, authority and acceptance still belong to the project.

Follow the saved-report example in the matching distribution’s `docs/method/README.md` with `docs/method/base.toml`. Check both preview and export, retain the failed run and the independent formatting result, then give the maintainer the corrected observations for a new decision.

**Before the first binding**, prepare the project’s TOML in memory. Copying `docs/method/base.toml` selects no practice. For example, if the maintainer chooses a local intake review for `task`, add these tables to a working copy of the starter. Leave the starter’s `brief` proposal intact.

```toml
[sources.handbook]
revision = "12"
owner = "Reports team"

[practices.intake]
requirement = "task"
source = "handbook"
decision = "selected"
view = "Intake card"
consumer = "Report developer"
owner = "Reports lead"
mechanism = "card-review"
version = "2"
mode = "manual"
check = "Compare the card with the request. Ask the analyst which saved rows must appear in both views."
```

Use the project’s actual values and keep exactly one selected practice for each condition the project adopts. Validate the complete proposal with `parse_method(text)` and check the resolution for the task. Confirm the decision, scope and revision with the owner. Obtain separate authority to save the project file at the chosen `method` path before setup. In the setup selection’s `sources` map, supply each referenced project source’s reviewed path from the project root, revision and SHA-256. Check the preview against that decision. Verify the selected review on a real card before relying on it.

**After binding**, a change to the method file or a referenced source can block dependent operations. Preserve the bound state and local edits. Give the method owner and setup maintainer the current and proposed inputs, affected operations, observed holds and checks to repeat. Validate the complete proposal separately with `parse_method(text)`, record the project’s decision and reassess affected evidence. Keep unrelated results. Obtain fresh admission for the affected change. Resume dependent work only after the maintainer confirms a supported transition, verifies the effective binding and repeats the affected checks. Parsing the proposal leaves the existing binding unchanged. Never edit recorded digests or disable a control to clear a hold.

## Check an existing handoff on request

Compare the selected procedure with “Finish each Issue and account for branches” in the matching bundle’s `docs/method/README.md`. The starter gives `delivery` its own source revision 2 and leaves `handoff` proposed. Identify who coordinates the work, which checks run, who can accept it and how the next contributor finds unfinished actions. Keep the project’s chosen records, equivalent procedures and working checks. Propose only the missing obligations through the existing decision route.

Try a change covering two Issues. The requester wants personal acceptance only for the first. The second closed without its older-client test. Have the coordinator personally verify every criterion, resolve feasible gaps and record both technical conclusions. A missing reply or a plan cannot add a personal wait. Recheck changes to criteria and choices before merge. After integration and on resumption inspect the actual revision, tracker outcomes and each branch, including any still in use. Give every outstanding action its own reason, owner and retry condition.

Where selected, run `graphvon-evidence completion` explicitly with the guide’s example, then omit the older-client observation. Confirm the gap appears while the first result stands. Repeat with the project’s current obligations and actual observations kept separate. Verify the retained project checks still work after any approved update. The comparison runs on demand and gives no authority to change a tracker, remove a branch or replace installed inputs.

## Start or join the decision

Look up the same question, scope, source revisions and intended effect in the project’s working records. Apply a decision or independent assessment that still covers them. Join a matching active effort through its existing request. Keep its owner and way to retrieve the result. After a timeout, check the original request, actual work and surviving result before retrying. An empty summary leaves the outcome unknown.

For a genuine gap, **begin the permitted preparation now**. Draft a concrete proposal from the task, including any alternative that would change the result. The request can authorize preparation while the rule is still undecided. If an independent assessment is required and missing, start it through the authorized project route with the original requirement, candidate, exact effect and a case that could expose a wrong result. Retain the reviewer’s identity, basis, conclusion and limits. An author cannot supply an independent verdict on their own work. If a step needs someone else, give that person the specific question, material and condition for continuing.

After confirming there is no existing practice, offer the selected starter version for this task. In an established project fill only the uncovered part. Follow the selected path for each form below. An equivalent project record works directly.

- **Task.** In the existing record or a short `task` form, give the user, problem, desired result, scope, constraints, priority if known, open choice and observable example. Connect each step to a check. Keep joint obligations across a split.
- **Architecture.** For a material choice use the existing decision record or the `decision` form. Identify the owner of state, its contract, consumers, allowed dependencies, what changes together and why, a viable alternative, transition cost and when to revisit. Let the project define component boundaries.
- **Trial.** Here, propose that the report reader interpret saved filters once for both preview and export. Compare an older filtered report in both views with the original selected rows. A new report opening successfully misses data loss on upgrade. Keep the old-format check open until observed and accepted.
- **Choice.** Obtain the responsible person’s choice, reason, scope, source revision and review trigger. Record it once in the chosen source when authorized. If deciding the rule was the whole request, finish there. Otherwise carry its implications into the plan and checks. For each substantive change, use the project’s documentation procedure or select and invoke `$graphvon-documentation` to follow the change through its reader materials.

## Make the choice usable

Try the existing procedure on the task first. When it covers the requirement, keep it and identify the evidence. For a close fit, specialize the smallest part that differs and exercise previous users too. Bind each procedure to the source it reads, its version, who maintains it, when to invoke it and the check for the consuming action.

**Skills.** For a recurring unmet need, try a suitable supplied skill. If none fits, create the missing skill when authorized or start that work with the project’s designated author. In the chosen skill directory give it a distinct folder and a `SKILL.md` with a matching name, specific trigger, source lookup, action, result and handling for missing input. Adapt this example to a project that has chosen a saved report policy.

```markdown
---
name: check-saved-reports
description: Check compatibility when a change affects stored reports or how they are read.
---

Read the project’s accepted report policy and name its revision. For each supported
format, identify a saved sample, its expected rows and the readers that must agree.
Compare their output with those rows. Report differences and missing samples per
format. If policy coverage is unclear, ask its owner and leave that claim open.
```

Check the package structure and every required resource from the recipient’s location. Explicitly invoke the selected skill on the task and observe which revision ran and what decision it produced. For instance, if policy 3 covers the current format and policy 4 adds its predecessor, repeat the same request after adopting 4. Expect a comparison with the older sample or a visible gap. A current-only pass would now be stale. Verify the original case still works. Discovery alone leaves use unconfirmed.

**Other controls.** When the project selects a check, match the action to an existing or supplied mechanism and its integrator. Confirm who may configure it. Preserve the working chain until any replacement is verified. Leave unsupported cases visible.

- For Git, check required templates and structure against the index at `pre-commit` and the supplied message file at `commit-msg`. Test a valid change, a required template missing only from the index and an invalid message. Observe actual Git results and that earlier handlers still run as intended.
- For a Codex patch check, confirm the trusted `PreToolUse` definition for `apply_patch` in the intended client. Check the proposed result, including removals. In authorized trials observe the handler version, a permitted edit, an explicit refusal with an unchanged target and continued read access.
- Check the effective connection separately so a disconnected handler is detectable. Record skips, timeouts and unknown outcomes. Keep dependent work pending if a mandatory check cannot be confirmed.

## Apply and resume safely

Before **any** write, including the first decision, check authority and existing controls for the exact change. Preview the target, owner, required inputs, current and expected state and recovery. Preparation, adoption, activation, product edits and publication each need their own basis.

Keep preparation private until its intended use is authorized. A preview leaves the project unchanged. Recheck inputs before acting. Apply only the approved part with ready dependencies. Read back the effect. After interruption compare prior, intended and actual state. Reuse a completed result, retry an unchanged step only while still authorized, and preserve any intervening edit for its owner to reconcile. Never replace local work on a guess.

Leave the requirement, selected source and provider revisions, decision, actual change, checks and limits, acceptance status and next check with its owner and trigger in the existing records. Keep restricted details with their audience. On return, reread those records and current sources without reinstalling. Reopen only conclusions affected by changed rules, providers or evidence, even at the same commit.

When practice fails, distinguish a wrong rule, selection, invocation, implementation or inadequate check. Record the observation and owner’s decision to keep, change or retire the procedure. Repeat the failing case and a valid neighboring case. Before combining or withdrawing skills, account for all consumers, preserve unique decisions and recovery, verify the replacement or agreed end of use, and confirm work can continue. Removal needs its own authority.

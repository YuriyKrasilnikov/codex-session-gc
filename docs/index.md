# User guides

**New here?** [Install a verified release](install.md) and
[review one project without deleting anything](getting-started.md).

**Lost a cleanup response?** Keep the original receipt or operation ID.
[Inspect the saved attempt](recovery.md#cleanup) or
[recover an MCP response](mcp.md#recover-a-lost-response) before making any new request.

## Get help in the application

Press **F1** while [browsing histories](getting-started.md#browse-and-select)
or [ask an MCP client to explain a code](mcp.md#explain-a-code).

Run `codex-session-gc explain` to list offline topics. Use the exact topic name,
for example `codex-session-gc explain lost_response` for a missing cleanup reply.
This command explains the next steps without checking or changing the attempt.
Each answer points to a section in the matching release archive and to the live
guide, which may describe a newer version.

## Check support for a Codex version

- [Check published support](https://YuriyKrasilnikov.github.io/codex-session-gc/compatibility/)
  for your GC build and exact Codex version before comparing local results.
- [Check an exact version](compatibility.md#selecting-an-assessment) without changing the selected assessment.
- [Inspect saved status offline](compatibility.md#inspect-saved-status),
  [select a verified replacement](compatibility.md#select-a-verified-replacement)
  or [return to the bundled assessment](compatibility.md#return-to-the-bundled-assessment).
- [Check the local helper and schemas](compatibility.md#read-only-compatibility-observations)
  against the [conditions for your release](compatibility.md#release-qualifications).

## Inspect disk usage

- [Find large projects and rank closed ordinary agents](cleanup.md#read-a-project-ranking).
- [Investigate missing files and storage dependencies](cleanup.md#inspect-disk-usage).

## Project files

Project file tools are not included in v0.10.0. Check the guides for your
installed version before using these commands.

- [Register build outputs](getting-started.md#register-project-files) and
  [review a group by keyboard or CLI](getting-started.md#review-registered-files).
- [Inspect current files](cleanup.md#reviewing-project-files) or
  [import selected history](getting-started.md#optional-history-evidence).
- [Choose resource tools and permissions](mcp.md#resource-tools).
- [Check the conditions for removal](cleanup.md#before-granting-removal),
  [review a plan](cleanup.md#review-and-confirm) or
  [recover a project operation](recovery.md#project-resource-attempts).
- [Measure registry storage and manage descriptions](cleanup.md#registry-maintenance).

## Before cleanup

- [Protect a history with Keep](cleanup.md#protect-a-history-with-keep).
- [Choose an activity cutoff](cleanup.md#choose-an-age-boundary) or [save a reusable selection rule](cleanup.md#saved-selection-rules).
- [Check why a history must stay](contract.md#selection-and-retention) or
  [review an attachment separately from its source](cleanup.md#clean-up-an-attachment-and-its-source).

## Terminal cleanup

[Review selected histories, including hidden IDs](cleanup.md#browse-and-select),
then [verify the result](cleanup.md#verify-the-result).

## CLI preview and cleanup

[Preview one child](getting-started.md#preview-with-the-cli) or
[authorize an exact request](cleanup.md#cli-preview-and-cleanup).
CLI `apply` deletes without a second prompt.

## MCP

[Choose access](mcp.md#choose-access), [register the server](mcp.md#register-the-installed-server)
and [verify which instance answered](mcp.md#verify-the-actual-connection).
[Inspect a project](mcp.md#inspect-a-project) or [review an operation](mcp.md#review-an-operation).

## Metadata and AI clients

[Check what clients can share](mcp.md#metadata-and-ai-clients) before connecting.

## Recovery and upgrades

- [Interpret partial or unknown cleanup results](recovery.md#interpreting-outcomes-and-changing-versions).
- [Upgrade alongside the original installation](recovery.md#upgrade-an-installed-release).
- [Check an interrupted launcher switch](recovery.md#installer-activation) or
  [inspect an interrupted assessment update](recovery.md#compatibility-update).

## Get help or contribute

[Report a vulnerability privately to the repository owner](https://github.com/YuriyKrasilnikov/codex-session-gc/security/advisories/new).

[Report a bug, request a Codex assessment or suggest a feature](https://github.com/YuriyKrasilnikov/codex-session-gc/blob/main/SUPPORT.md).
[Set up a checkout and choose tests for a contribution](https://github.com/YuriyKrasilnikov/codex-session-gc/blob/main/CONTRIBUTING.md).

## Reference and development

[Cleanup contract](contract.md) · [Architecture](architecture.md) ·
[Run from source](install.md#source-checkout) ·
[Maintain compatibility](maintaining-compatibility.md) · [Build the native helper](../native/README.md)

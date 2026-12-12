# Get help

**Lost a cleanup response?** [Recover the outcome](docs/recovery.md) before filing a report.
Do not run cleanup again to reproduce the problem. Keep the original GC installation
and receipt. For MCP, use `cleanup_status` with the original operation UUID.
Do not create another UUID to retry. Missing evidence can leave the result unknown.

**Suspect a vulnerability or data exposure?** [Report it privately to the repository owner](https://github.com/YuriyKrasilnikov/codex-session-gc/security/advisories/new).
See [what to include](SECURITY.md#what-to-include). Keep the details out of public issues and pull requests.

## Choose a route

| Situation | Start here |
| --- | --- |
| Staging reports `verifier_failed` | [Check GitHub CLI sign-in privately](docs/install.md#verify-the-installer). Staging cannot use environment-only tokens or custom configuration directories. |
| Installation or upgrade failed | Check the [installation instructions](docs/install.md) and [upgrade procedure](docs/recovery.md#upgrade-an-installed-release) for your release. |
| An MCP client connects to the wrong version | [Check the registration](docs/mcp.md#register-the-installed-server) and [verify the live connection](docs/mcp.md#verify-the-actual-connection). |
| Codex changed or a build is missing | Check [compatibility](docs/compatibility.md) and [request an assessment](https://github.com/YuriyKrasilnikov/codex-session-gc/issues/new?template=compatibility.yml) for the exact build. |
| A preview or result was unexpected | Check the [cleanup contract](docs/contract.md). If the behavior differs, [report a bug](https://github.com/YuriyKrasilnikov/codex-session-gc/issues/new?template=bug.yml). |
| A workflow is missing | [Suggest a feature](https://github.com/YuriyKrasilnikov/codex-session-gc/issues/new?template=feature.yml) or [prepare a contribution](CONTRIBUTING.md). |

A Codex assessment describes what a particular GC build can handle. It does
not authorize cleanup or promise security updates for that GC release.

## Keep private data out of public reports

The issue forms linked here are public. For ordinary reports, give the GC version (`codex-session-gc --version`), exact
Codex version, platform and interface. Summarize the expected and observed
behavior in your own words. Use invented data even in screenshots and examples.
Omit transcripts, raw receipts, logs, credentials, paths, IDs and session titles.

For example, “On Linux x86-64, I marked one of two synthetic histories as
Keep in the terminal interface. I expected one eligible history in the preview.
The preview showed two. I stopped there.” Include both versions with your report.
For a lost response, share only a redacted outcome such as “status unknown
after disconnect.” No new cleanup attempt is needed.

# Report a vulnerability privately

If you suspect a vulnerability or unintended disclosure of data in
codex-session-gc, [send a private report to the repository owner](https://github.com/YuriyKrasilnikov/codex-session-gc/security/advisories/new).
Sign in to GitHub if prompted. You can also open the repository’s
[Security tab](https://github.com/YuriyKrasilnikov/codex-session-gc/security) and choose **Report a vulnerability**.

Keep the details out of public issues, pull requests and comments. If you
cannot access the form, keep the report private.

## What to include

- The GC release you are running (`codex-session-gc --version`), platform
  and affected interface.
- What you expected, what happened and who or what could be affected.
- A minimal example with invented data, if you already have one. Do not
  repeat cleanup to reproduce a problem. For a lost response,
  [inspect the original attempt](docs/recovery.md) first.

Omit credentials, real session histories, raw receipts and full logs.
Remove identifying details such as paths, session titles and operation IDs
even from private reports.

Several builds can share the same GC version. If known, include the public
release asset digest or manifest identifier. Omit local paths.

A Codex compatibility assessment does not establish a security maintenance
period for GC.

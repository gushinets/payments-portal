# DEV-1012 runtime credentials

Keep private settings out of generated development files. Preserve the
existing commands, operator-owned inputs, worktree isolation and database
identity. Track [DEV-1012](https://linear.app/paveldik/issue/DEV-1012).

- [x] Reproduce retention with synthetic settings before changing the writers.
  The development and joint writers persisted the markers. A legacy file
  also supplied stale inputs to Python and Playwright.
- [x] Publish only worktree metadata and validated public origins. Resolve
  private settings at launch, repair legacy files owned by this worktree
  and preserve saved offsets on reuse. Keep the existing CLI and test entry
  points. Never rewrite operator inputs.
- [x] Exercise direct API startup, Compose interpolation, Playwright settings
  and catalog preview. Check missing and changed settings, literal special
  characters, teardown and rejection of foreign runtime metadata.
- [x] Scope disposable joint credentials to each owner and run. Exercise
  database startup, recreation, connection and teardown without env files.

## Verification

The nine affected Python modules passed through the API-fast runner (576
tests, no skips). Four Node runtime tests, three PostgreSQL registration
tests, documentation, lint and harness smoke checks passed. The synthetic
Compose checks covered API and migration settings and a disposable Portal
database. No live peer, provider or browser journey is needed for this
internal configuration change. The PR records broader check results.

## Follow-up after merge

Confirm CodeQL alert #7 against the updated default branch. Review any
retained copies of legacy generated files separately. Runtime process and
Docker inspection still require trusted access.

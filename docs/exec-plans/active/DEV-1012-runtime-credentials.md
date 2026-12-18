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

The initial nine Python modules passed through the API-fast runner (576
tests, no skips). Four Node runtime tests and three PostgreSQL registration
tests passed. A disposable Portal database survived recreation before
teardown. The first PR revision passed the hosted browser tests.

The SonarCloud review prompted a check of database overrides. Three new
regressions failed before the follow-up and passed after it. The standard
local role keeps its existing bootstrap convention. A custom role needs a
matching password. Compose supplies the same encoded worktree URL to the API
and migrations, regardless of a host DATABASE_URL. Real Compose rendering
with synthetic URL delimiters and an unrelated host URL confirmed this.
The PR records the broader checks and their limitations.

## Review regressions

Eight Python checks and one Node check failed on `a18ac106`. Exercise both
documented helpers with live settings, shell conflicts with saved database
coordinates, down and confirmed reset after password removal, and direct
API and migration commands with a complete URL on fresh and saved worktrees.
Verify the real Settings model, Compose rendering and Playwright's selected
database. Keep the existing reset guard and explicit Playwright URL override.

Four follow-up checks reproduced a redundant password field for explicit
development URLs. Remove the placeholder at the Settings boundary. Preserve
password validation for production, test and derived development connections.

## Teardown after an origin change

Four regressions on `cc62166a` reproduced a failure before Compose ran for
both down and confirmed reset with an empty or path-bearing public origin.
Use the saved worktree port for teardown interpolation. Check that invalid
launch inputs still block startup, ownership and reset confirmation still
apply, and protected replacement removes stale private entries. A fifth
regression covers shell overrides of the protected origin during teardown.

## Diagnostics during launch configuration errors

On `6548d97a`, all three observe commands failed before reaching their
collector after clearing the public origin. Test saved non-default ports
with stub collectors, unchanged metadata and rejection of foreign worktrees.

## Effective public origin

Three tests failed on `2355a2e0` with a valid shell origin and empty dotenv
value. Check Compose, direct API and migrations in both precedence directions.
Reject invalid overrides before replacing metadata and keep teardown local.

## Browser origin matching

Three Starlette preflight regressions failed on `d78c6e07`. Preserve the
configured public URL but omit the root path in the derived CORS list.
Check that the effective shell origin passes and the replaced dotenv
origin stays disallowed across Compose, direct API and migration commands.

## Browser authority and host commands

Five regressions on `56bc1cf4` cover DNS case, default and custom ports,
IPv6 compression and host-only public URL overrides. Preserve the web
launch metadata while resolving direct API and migration settings in memory.

## Browser URL parsing and Compose queries

On `f45ea061`, 17 of 19 focused cases failed. Use the web runtime's URL
parser for custom origins and reject hosts that would split the CORS list.
Check exact preflight response headers for international names, numeric IPv4
and encoded hosts, including denial of unrelated origins. Verify that commands
leaving web unchanged scrub old credentials without changing its saved URL.
All 19 cases passed after the fix. Local Compose configuration matched Node
for seven synthetic URLs. The Playwright loader retained the launch origin
after `config --quiet` with a different shell origin.

## Caddy dependencies and existing containers

On `1539bc84`, 18 of 22 focused cases failed. Test both the implicit web
dependency of Caddy and explicit service selection with `--no-deps`.
Commands against existing containers must tolerate missing startup inputs,
scrub legacy fields and preserve the web origin. Keep launch validation
and mock credential requirements on container creation paths.
All 22 cases passed after the fix. Compose 5.6.0 rendered the Caddy dependency
and the Playwright loader read the expected URL in both modes. With an empty
public URL, missing custom role password and no mock credentials, `ps`, `logs`,
`exec` and `restart` reached an intentionally unavailable local Docker pipe.
This checks interpolation and dispatch without operating on running services.

## Web creation before start

All eight new `test_compose_creates_web_after_down` cases failed on
`470b52d7` with the previous harness. Check creation via `up`, `create`
and the Caddy dependency, including a later `start`. The saved public URL
and CORS list must agree with the creation environment. With `--no-recreate`,
distinguish a missing service from an existing or stopped service. Verify
the Docker lookup filters using synthetic output and preserve metadata on
lookup failure. No daemon access is required by these unit tests.

## Launch validation and explicit Compose options

On `e3a88f76`, 16 of 18 new scenarios failed. Six rejected launches replaced
the previous URL. Ten Boolean flag cases selected the wrong URL or skipped
the container lookup. Validate the environment and resolve the executable
before updating metadata. Only the validated public URL from the launch
environment may be passed to the metadata writer.

Check that an invalid launch preserves the file byte for byte and avoids
Docker queries. Cover bare, explicit and repeated options, global dry runs,
Caddy dependencies, previewing teardown and passing arguments through exec.
These checks cover preparation of the command. They do not simulate a
Docker daemon failure after a command starts.

## Global options, scoped teardown and required mock inputs

On `4613b32c`, 19 of 23 added cases failed. Consume option values before
identifying the command and service names. Check launches and inspection
with global options, full and service-scoped teardown, and Caddy selection
in both directions. Verify missing mock inputs separately for `create`,
`up` and `repo:up`. Reject an empty shell override even if dotenv has a
value. Verify that a successful retry passes both synthetic inputs only to
the child process. Rejected launches must preserve both runtime files.

## Confirm the resulting web configuration

On `7dd498f3`, nine of fourteen added cases failed. Another Compose project
could reset the current URL, failed builds replaced active metadata, and
one-off Caddy commands missed web dependency creation. The documented
helpers must return control to the harness without echoing the command or
polluting stdout. Publish the validated URL from a single regular web
container after Compose succeeds. Keep proposed offsets out of the active
runtime files during builds. Check project flag precedence, run payloads,
failed dispatch and filtered Docker inspection with synthetic data.

## Partial Compose outcomes and dotenv precedence

Seven of thirteen regressions failed on `8273ba2d`. Check attached launches
before exit, web replacement followed by a failing service or one-off
command, and failure with an unchanged container. Check that a failed
lookup preserves the original exit status and the existing port offset.
Scrub legacy credentials before staging even if the build fails.
Use a fresh interpreter to import settings alongside temporary dotenv
files for all nine combinations of absent, empty and populated password
inputs. The explicit connection URL remains authoritative.

## Concurrent launches and recovery

The Playwright dollar-escape regression failed on `607f2c48`. After the
loader fix, fourteen Python cases failed on `2aa27488`. Cover JSON-only
ownership, overlapping commands, rejected launches, partial port changes,
repeated origin scrubs and fresh API dotenv discovery. Docker inspection
tests simulate project labels and published ports. Preserve the original
Compose exit status even if bindings cannot be confirmed.

## Publication and diagnostic recovery

Nine cases failed on `4c60cba1`. Exercise fresh startup alongside inspection,
competing offset changes, same-offset updates and concurrent scrubs with
controlled interleavings. Interrupt the JSON replacement on both fresh and
existing worktrees. Verify both spellings of zero web replicas and removal
of private fields when Node is unavailable. The tests use simulated Docker
responses and real temporary files.

## Reconcile observed Compose state and Playwright endpoints

The mixed-port Playwright regression failed on `c089a118`. The loader now
uses the same env snapshot for all three endpoints. On `efb52ac8`, three
Python regressions failed with simulated Docker observations. Exercise
both offset replacement orders, a same-offset recreation following down,
and failed scale-to-zero with either confirmed or ambiguous removal.
Preserve explicit Playwright URLs and the original failed Compose status.

## Compose interpolation and successful offset changes

Seven cases failed on `f1485bae`. Replace shared metadata before the simulated
Compose process reads its input for both launch and inspection. Check that
the staged file is private and removed afterwards. Simulate both possible
binding outcomes after a successful offset switch. Verify confirmed web
removal with create and standalone scale, including inline and separated
option forms and the end-of-options marker.

## Coordinate scoped mutations with offset changes

Nine cases failed on `2236bdd8`. Check stale shell ports and mixed Docker
bindings, scoped web, API and PostgreSQL launches, Caddy scaling with and
without dependencies, and numeric zero replicas. Exercise both command
orders with threaded fixtures, real file locks and simulated Compose.
The CLI status test mocks only the Compose runner so that Windows ACL
setup remains independent of the injected exit status.

## Lifecycle commands and staging cleanup

Eight cases failed on `dd202261`. Exercise both orderings of stop and kill
against an offset change. Check Caddy counts 0 and 00 alongside 1 with
and without dependencies. Inject a directory cleanup error after successful
and failed Compose calls. Assert observed origin publication and exit status
in both cases. File protection and publication errors remain visible.

## Explicit Compose exec forwarding

Five cases failed on `a81ca907`. Exercise short, attached and long environment
options with synthetic shell inputs at the Compose process boundary. Check
that explicit assignments and arguments after the service remain opaque,
that saved metadata stays unchanged and that inspection and teardown
still work without forwarding database credentials.

## Grouped Compose options

Eight new cases failed on `d4a81373`. Compare grouped and separate flags in
exec and run with a simulated Compose process. Cover user, working directory,
environment and published port values. Check both directions of the Caddy
classification, including a variable named caddy, and preserve the original
argument vector and the no-dependencies override.

## TTY flags in exec and run

Six cases failed on `28b774b3`. Check grouped and separated TTY flags
before an environment option or service. A command argument named caddy
after the api service must remain opaque. The existing `down -t 3` case
continues to exercise the separate timeout interpretation.

## Grouped up and down timeouts

The two grouped timeout cases failed on `de86dd18`. Compare `up -dt 5`
and `down -vt 5` with separate flags and attached numeric arguments.
Check project-wide updates and preserve the saved origin for scoped API
teardown. TTY handling for exec and run remains independent.

## Follow-up after merge

Confirm CodeQL alert #7 against the updated default branch. Review any
retained copies of legacy generated files separately. Runtime process and
Docker inspection still require trusted access.

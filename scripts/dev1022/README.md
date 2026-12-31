# Local FitCheck login registration

This disposable Compose project tests the real Portal and FitCheck applications
on loopback. The existing Kernel manifest fixture supplies catalog data only.
It cannot prove production catalog availability, HTTPS routing, a real FitCheck
manifest, paid access or usage. No billing provider is configured.

## Prepare

Use a local Docker Engine with Compose 2.23.1 or later and Python 3.11+.
Keep localhost ports 8000, 31022 and 31023 free. Use clean build contexts
without local credentials. From the parent of the two sibling worktrees,
verify the task image tags are unused, then build:

```sh
docker build -t dev1022-87383-pa -f payments-portal/apps/api/Dockerfile payments-portal
docker build -t dev1022-87383-pw --build-arg APP_PUBLIC_BASE_URL=http://localhost:31022 -f payments-portal/apps/web/Dockerfile payments-portal
git -C fitcheck -c core.autocrlf=false archive HEAD:backend | docker build -t dev1022-87383-fa -
docker build -t dev1022-87383-fw fitcheck
cd payments-portal
python -B -m unittest discover -s scripts/dev1022 -p "test_*.py"
python scripts/dev1022/joint.py validate
python scripts/dev1022/joint.py up
```

The driver generates synthetic keys in memory and refuses to reuse an existing
project. Each startup creates a random Compose project and a separate run
label for containers, the network and both databases. The exclusive marker
at `.harness/dev1022-87383` stores only the project, label, Docker context
and engine ID. Use a local socket or named pipe and leave DOCKER_HOST unset.
Docker administrators can see container environments. Avoid sharing
inspection output, rendered Compose settings, session data or browser traces.

The baseline starts Portal with a simulated Kernel owner for every product
in the checked-in manifest, including disabled products. The driver fetches
the list and each enabled product and reads persisted scope and revision.
Only after those checks does it append FitCheck to both projections, with
no products, V2 exchange and introspection only. It repeats the checks and
requires both policies to have snapshot delivery disabled. Revision 1 is
specific to these fresh local databases.

## Verify and clean up

Use an isolated browser context with FitCheck at `http://127.0.0.1:31023`
and Portal at `http://localhost:31022`. Distinct hosts separate cookies.
The edge routes `/internal/v1/*` directly to the FitCheck API and the fixed
callback to the website. Only the API calls Portal over shared loopback.
The website receives no service keys. The reverse key is reserved on Portal
until the FitCheck receiver is available.

The browser driver uses the Docker CLI at `/usr/bin/docker` or
`C:/Program Files/Docker/Docker/resources/bin/docker.exe` on Windows.
For a different installation set `DEV1022_DOCKER` to the trusted absolute
executable path. Run `node --test scripts/dev1022/journey-checks.test.cjs`
from Portal to check the driver helpers without starting Docker.

After installing the Portal development dependencies and Playwright Chromium,
run `node scripts/dev1022/journey.cjs --outage` from Portal to exercise the
browser flow with a disposable user and local email verification fixture.
The browser driver checks the engine and resolves each running service by
project, run label and service. It targets the database and Portal API by
container ID. The outage check resumes the same container in a finally block.

Run `python scripts/dev1022/joint.py probe` for the Portal-only HTTP controls.
Allow 61 seconds for natural expiry. These controls use a second synthetic
consumer and do not exercise the FitCheck client. See the remaining
[login checks](../../docs/integrations/acceptance-checklist.md).

## Cleanup

Run `python scripts/dev1022/joint.py down` from the original worktree and
Docker context. Cleanup checks the engine and every project resource before
removing owned containers, the network and named volumes. This also supports
partial startup. A missing, empty or stale marker, an engine mismatch or a
foreign resource blocks cleanup. Restore the original context and retry.
If startup created no resources, confirm the recorded project is absent on
the original engine before manually retiring its marker. Never copy a marker
to another environment. Remove only the four local image tags created above.

# Development Environment

Status: authoritative
Last verified: 2026-11-19 (test workflow)

Use `scripts/repo.py` through root npm commands. It derives the worktree ID,
Compose project, and default ports from the checkout path. See the
[test-server lifecycle](TESTING.md#test-environment-and-server-lifecycle)
for the limitation when checkout paths differ only by letter case.

```bash
npm run repo:doctor
npm run repo:setup
npm run repo:up
```

The application harness writes worktree metadata such as ports and database
names to `.harness/runtime.json` and `.harness/runtime.env`. Keep private
settings in your existing local `.env` or shell. The usual commands read
them at launch. After editing settings run `npm run repo:up -- --reuse` or
restart the direct API process. A running container keeps its environment
until recreated. Treat process inspection and Compose diagnostics as sensitive.

The default local database role still works with existing volumes. When using
a custom local role, supply its matching `POSTGRES_USER` and `POSTGRES_PASSWORD`
in the shell. The harness does not rotate an existing database password.
Compose, direct API launches and Playwright use the saved worktree database
name and port even when the shell has unrelated `POSTGRES_DB` or `POSTGRES_PORT`
values. Compose keeps the API and migrations on that database. Direct API
commands accept a complete shell `DATABASE_URL` without a separate role password.
The API still discovers dotenv settings. An explicitly cleared shell password
takes precedence over dotenv and counts as absent with a direct development URL.
Playwright accepts an explicit `PLAYWRIGHT_DATABASE_URL`. Teardown does not need
the startup credentials. If `APP_PUBLIC_BASE_URL` is empty or invalid, teardown
uses the saved worktree's local origin. Correct the value before starting again.

For a custom public URL the harness uses Node.js to derive the same CORS
origin as the web app, including international hostnames and IPv4 aliases.
A temporary shell override reaches the requested Compose command. Commands
such as `dc config --quiet`, `dc logs web` and API-only updates preserve the
saved web origin used by Playwright. Recreate web to change its launch URL.
`dc up -d caddy` includes web as a dependency and refreshes its saved URL.
`dc up -d --no-deps caddy` leaves web and its saved URL unchanged.

Before staging a launch, the harness removes private fields from an owned
legacy runtime file using the saved port offset. During an attached web
launch it checks for the configured public URL while Compose is running.
It checks again when Compose exits, including after a partial failure.
For this check, the harness reads only
`APP_PUBLIC_BASE_URL` from the regular web container of this worktree.
This includes stopped containers created with `dc create web` or
`dc up --no-start web` and the web dependency of `dc run --rm caddy …`.
A one-off web container is never the source. With `--no-recreate`, the
existing container's URL wins. A failed build that leaves web unchanged,
an ambiguous lookup or a different project selected with `-p` preserves
the previous URL. If web was replaced before another service failed, the
observed URL is recorded and Compose's failure status is preserved.
After a failed offset change, the harness adopts the new ports only if
Docker confirms both web and PostgreSQL bindings. If the bindings disagree,
check the running services and rerun the launch with the intended offset.
The harness locks metadata during inspection and publication. Each invocation
gets a temporary file containing public interpolation settings. Worktree ports
override stale shell values. An explicit offset or a launch without `--reuse`
reserves the worktree until publication. If another Compose mutation is running,
finish it and retry. This includes `dc stop` and `dc kill`, which can remove
published port bindings. Inspection commands such as `dc ps` remain available.
If the OS prevents cleanup, a temporary directory containing only public
settings may remain under `.harness`. This does not change the Compose result.
Offset changes check published web and PostgreSQL ports after Compose succeeds.
If the bindings match neither offset, inspect the services before retrying.
A pending JSON file allows the next command to finish an
interrupted metadata update. Leave the lock and pending files in place.
Playwright takes the Caddy, API and database ports from the same runtime.env
snapshot, even if the JSON update is pending. Explicit Playwright URLs win.
Teardown and scaling web to zero reset the saved URL only after Docker
confirms removal, including when another service fails. This applies to
`up --scale web=0`, `create --scale web=0` and `scale web=0`, including
zero counts with leading zeroes. Scaling Caddy observes its web dependency even
at zero replicas unless `--no-deps` is set.
Diagnostics can preserve a saved public URL without Node. Launches still
require Node for browser validation of custom URLs.
Redefine `dc` and `portal_compose` in any open shells using the current
examples. The functions need to return control to the harness after Docker
exits to update Playwright's metadata.

The helper recognizes explicit Boolean options such as `--no-recreate=true`
and `--no-deps=false`. The last assignment wins when an option is repeated.
Help and dry runs preserve the saved web URL. The original arguments are
passed to Compose unchanged. Global options such as `--progress plain` or
`--parallel 2` can precede the command. A scoped `dc down caddy` leaves web
running and preserves its saved URL. Full teardown and `dc down web` reset
the saved URL to the local worktree origin.

Use `dc ps`, `dc logs web` or `dc exec -T web …` to inspect existing
containers even if the public URL is invalid or the local database password
is no longer available. With the optional Kernel mock enabled, launch
requires both `KERNEL_MOCK_TOKEN` and `KERNEL_SERVICE_TOKEN` before the
harness updates the saved URL or ports. Inspection and teardown remain
available without those inputs. These commands interpolate the Compose model
using saved worktree settings. For `dc exec -T -e DATABASE_URL api …`,
export the variable in the calling shell. Bare `-e NAME` and `--env NAME`
forward the requested shell value without saving it in runtime metadata.
Grouped options work the same way. For example, `dc exec -Tu operator -e NAME`
uses the same user and environment as `dc exec -T -u operator -e NAME`.
For `dc run --rm -Te NAME caddy true`, the harness tracks the web dependency
of Caddy and leaves arguments after the service untouched.
Restore valid launch inputs before running
`dc config`, creating containers or applying migrations.

On first use by the harness, a legacy generated env file is replaced from
worktree metadata. Do not rely on it as the only copy of private inputs.
If metadata is missing, follow [worktree recovery](TESTING.md#recovering-worktree-runtime-metadata).
The joint test harness keeps disposable database settings in memory through
recreation and teardown. For older runs, confirm ownership and teardown before
removing only that run's obsolete Portal and Kernel env files.

Use `npm run repo:down` for normal teardown. The
[local database reset procedure](../architecture/deployment.md#one-time-step-4-recreate-and-current-bootstrap)
documents the destructive reset separately.

Lower-level commands are diagnostic interfaces, not substitutes for the
canonical full check:

```bash
npm run dev:web
npm run dev:api
npm run lint:web
```

## API dependency management

The API uses uv `0.12.7`. `apps/api/pyproject.toml` and `apps/api/uv.lock` are
the dependency source of truth. Repository setup and Docker dependency stages
use the locked uv file.

The only canonical local API environment is `<repository>/.venv`. Repository
tooling selects it explicitly, so do not create `apps/api/.venv` or require
shell activation. Stale environments are never deleted automatically.

After changing an API dependency, update and then check the lock file through
the root npm aliases:

```bash
npm run lock:api
npm run lock:check:api
```

To synchronize the development dependencies into the canonical root
environment, run:

```bash
npm run sync:api
```

API runtime, migration, test, and build operations are exposed through the
root aliases `dev:api`, `migrate:api`, `test:api:fast`, `test:api:postgres`,
`test:api`, and `build:api`. Repository checks remain `npm run check:fast` and
`npm run check`; append `-- --coverage` to collect API-fast/component coverage
without duplicate executions. See the [Testing Strategy](TESTING.md) for exact
check scope, standalone coverage and CI behavior.

## Local PostgreSQL tests

`npm run test:api` and `npm run check` need a running PostgreSQL test server.
With an explicitly configured test server, run either command directly.
For the worktree's Compose server, use `make test_db_up` before testing and
`make test_db_stop` after all runs finish (Unix/WSL). The
[Testing Strategy](TESTING.md#test-environment-and-server-lifecycle) lists the
required image, cross-platform commands and explicit connection settings.

## Local Kernel Manifest Mock (ANY-664, development only)

The standalone mock and provisional contract are implemented development/test
tools from ANY-664. Dated manual/browser results are recorded below; they do not
certify every reproduction command or real-producer compatibility. Platform
Kernel owns product identity. Its implemented producer and the remaining
conformance/enablement gates are pinned in the
[integration map](../integrations/platform-kernel.md#observed-implementation).

The [provisional manifest contract](../contracts/kernel-capability-manifest/v1/README.md) records the source pins, complete six-product test deployment, TEST-ONLY metric, provisional bearer/digest conventions, startup scenarios and exact manual commands. Start the standalone server from the Portal root:

```bash
APP_ENV=development KERNEL_MOCK_TOKEN=local-kernel-test-only \
  ./.venv/bin/python -m tools.kernel_manifest_mock --port 8091 --scenario valid
```

The same standalone server serves read-only [Swagger UI](http://127.0.0.1:8091/docs) at `/docs` and OpenAPI 3.1 at `/openapi.json`, without credentials in either document. Its manifest response schema comes directly from the versioned JSON Schema; bearer auth and scope are documented, and the existing manifest restrictions remain unchanged. Swagger UI uses pinned `swagger-ui-dist@5.32.15` CSS/JS from jsDelivr, so rendering the UI requires browser access to that CDN. The local OpenAPI JSON has no CDN dependency.

The mock uses the standard-library `ThreadingHTTPServer`; an actively delayed manifest request does not block `/docs` or `/openapi.json`. Existing service-auth, exact-scope, browser-origin and explicit development/test startup restrictions remain in place.

For local visual development, the [billing runbook](ANY-709-billing-runbook.md#connection-and-deployment)
describes the supported harness mock configuration. The
[Step 7 walkthrough](#step-7-optional-http-mock-walkthrough-historical-any-664)
records the Portal/API/PostgreSQL browser acceptance on 2026-10-21.

- Portal implements **one** typed Kernel HTTP client for configured real or explicit dev/test mock sources. Local mock checks do not establish real-producer conformance or sales approval; see the [current integration map](../integrations/platform-kernel.md#observed-implementation) for the implemented producer and pinned evidence. Runtime must not import mock fixtures or fall back to them, and browsers do not call mock internals.
- Local mock is **disabled by default**; it can be stopped and removed without preventing Portal builds, database migrations, or normal startup. Missing Kernel must fail closed for **new publication and new purchase admission**, with no source-manifest cache fallback; previously confirmed paid subscriptions retain their separate finite trust rules. Mock-derived mapping evidence must be **SIMULATED**, rejected by real admission and excluded from production catalog queries even after changing URLs. No configuration switch upgrades an old simulated revision.
- No mock process/config/image/test data/auth bypass may be enabled or bundled in production Compose, production API/web image, or production deployment. Mock files are excluded from root Docker build inputs, and standalone startup requires explicit development/test configuration.

### Keep the mock aligned with real Kernel

Kernel now implements the versioned, service-authorized Manifest producer; the
[integration map](../integrations/platform-kernel.md) pins the inspected source.
The provisional ANY-664 fixtures remain independent historical test inputs, not
proof of joint compatibility. Their product-identity pin
`079eb03e28d7a50b980795c63c3e4533b785d11f` does not approve a paid registry or sales.

ANY-664 delivers Portal-local schema/client/mock conformance. Check shape/required fields, tenant/region, product/metric relationships, enabled semantics, independent literal digest and auth/HTTP errors. Historical product identity pins remain provenance only. This work must not import a Kernel runtime package, edit Kernel or require a matching checkout.

- Run focused local conformance checks in Portal CI. The owner removed external source monitoring on 2026-10-19, when the real API was not implemented; no replacement monitor is required.
- Distinguish local fixture conformance from actual-producer verification. Never report a local PASS as a joint compatibility result.
- Before real enablement, reconcile endpoint/schema/hash/auth/scope and run conformance against the pinned producer. Production credentials and paid metric approvals remain separate gates; they do not prevent fixture-based development.
- Keep the mechanism small and use existing repository test/CI practices. Real API verification is a separate mandatory task before real publication or sales.

### Required local verification

For Step 1, run the focused source and structural checks from the Portal root:

```bash
./.venv/bin/python -m pytest -q apps/api/tests/test_kernel_manifest_mock.py
npm run architecture:check
npm run docs:check
```

With the standalone mock running, check Swagger/OpenAPI availability in a second terminal:

```bash
curl --fail-with-body -i http://127.0.0.1:8091/docs
curl --fail-with-body -i http://127.0.0.1:8091/openapi.json
```

Open `/docs` in a browser and compare its documented endpoint/auth/scope/schemas with the contract. The focused tests verify OpenAPI/schema reference correspondence and retained manifest restrictions. The contract README includes the remaining HTTP auth/scope/unavailable/timeout commands. These commands have not been run by the implementation agent.

For the concurrent timeout check, restart the mock in the first terminal:

```bash
APP_ENV=development KERNEL_MOCK_TOKEN=local-kernel-test-only \
  ./.venv/bin/python -m tools.kernel_manifest_mock --port 8091 \
  --scenario timeout --delay-seconds 10
```

Start a slow request in a second terminal:

```bash
curl --fail-with-body --max-time 15 \
  -H 'Authorization: Bearer local-kernel-test-only' \
  'http://127.0.0.1:8091/internal/v1/capability-manifest?tenant_id=anytoolai&region=ru'
```

While it is still pending, run the following in a third terminal. Both routes must return `200` before the manifest request finishes:

```bash
curl --fail-with-body --max-time 2 -i http://127.0.0.1:8091/docs
curl --fail-with-body --max-time 2 -i http://127.0.0.1:8091/openapi.json
```

The focused test suite includes an event-synchronized check of this overlap using an actual HTTP manifest request; it holds the request at its delay boundary until both metadata responses have completed.

The ANY-664 walkthrough covers the real Portal UI/backend with the optional mock
for complete, disabled/missing, malformed/partial/version-incompatible and
unavailable/unauthorized sources, refusal of new publication and recovery on a
fresh read. Its dated execution record below retains the actual results. Mock
removal, production exclusion and incompatible local contracts are separate
checks. No retired manifest-LKG rule applies; these mock results do not establish
conformance to the now-implemented real producer.

These are **Portal delivery requirements of ANY-664**, with real producer and production enablement tracked separately. No local demonstration authorizes real sales, payments or paid execution.

## Step 8 local conformance and deferred real Kernel API

The [Step 8 handoff](../contracts/kernel-capability-manifest/v1/step-8-handoff.md)
records the local HTTP/spec/client checker, exact positive/negative manual
commands and the separate real-producer acceptance requirements. Existing CI retains
local conformance and negative cases; the external source monitor is removed.
The handoff records local conformance PASS in
[CI run 39260471356](https://github.com/gushinets/payments-portal/actions/runs/39260471356)
at `15736d6b69c57deb8681e4a951959d78031fb992`, separately from the historical
implementation-agent formatting/lint-only report. This is not a fresh run or
blanket manual acceptance. Its **DEFERRED_NOT_IMPLEMENTED** status describes
that historical checkpoint; current joint conformance remains unverified.
Checking the provisional local contract does not verify the real API.

The handoff also records the CodeQL review of the two operator JSON sinks.
Their output is restricted evidence, including verbatim `reason`, approval
references, account identifiers and OS principal. Run only within the trusted
OS/configuration/DB boundary and protect stdout/redirected files accordingly.
Use credential-free approval/evidence references; never place secrets, signed
access URLs, card data or unnecessary personal data in operator input. Do not
forward full operator results to shared logs, telemetry or public CI artifacts.
This preserves the existing JSON and immutable audit contract.

Operator `dry-run` and `publish` validate the complete selected tariff service
list, including each explicit `enabled_by_default` flag. The selected service
must be the only default-assigned service; optional services (`0`) are excluded.
Missing/ambiguous composition refuses the operation, and the default composition
is pinned in selected evidence/digest. No LBX tariff is mutated.

Historical ANY-664 v1 approval files pinned independent technical/commercial/legal
versions. ANY-709 Step 1 supersedes that operator workflow: a direct product link
contains no price or file approval. Current prices come from LBX without
re-publication; implemented purchase consent freezes the accepted exact terms. The
v1 history reader and test-only fixture harness retain the old evidence format.

### Live catalog list deadlines

Set `CATALOG_SOURCE_TIMEOUT_SECONDS` (default `2.0`) and
`CATALOG_TOTAL_TIMEOUT_SECONDS` (default `3.0`) independently in the environment or
`.env`. The local harness forwards the values to the development and agent API.
Production Compose reads them from the deployment environment. Both parameters
accept finite values from 0.001 through 120 seconds. Source retries and stream
cleanup use the source's remaining budget. Admission wait counts toward the
whole-list budget. The earlier deadline always applies. The cleanup allowance
is capped at half of each catalog budget.

A later request tries the applicable sources again. A slow or unavailable
source leaves the healthy sources' results in the list. Selected-product detail,
purchase, and operator commands use their existing preflight settings.

### Operator publication bounds

Every operator `dry-run`/`publish` requires `MAPPING_OPERATOR_LOCK_FILE`: one
absolute path in a pre-provisioned trusted local directory for the deployment.
The directory must not be writable by group/others. Run all commands under an
OS identity that can open the same file; it is created with mode `0600`, must
remain private and regular, and is never deleted on release. Do not change the
path per proposal, current directory or process. Symlinks, unsafe permissions,
missing configuration, open/lock errors and unsupported platforms fail closed
with `mapping_operator_lock_unavailable` before creating source clients.

Unix `flock(LOCK_EX | LOCK_NB)` permits **one active operator command**. A
contender immediately receives `preflight_saturated` before Kernel/LBX HTTP.
The file lock spans source reads, cleanup and publication/commit; process exit
also releases it. `query` remains DB-only and requires neither this file nor
source settings. Existing `preflight_max_active`/`preflight_max_waiting` control
the process-local `PreflightAdmission`, not cross-process concurrency. There is
no PostgreSQL connection held for this file lock and no distributed protection:
multiple operator hosts without the same local lock require a separate design.

Current link publication keeps the shared monotonic operation deadline across
source cleanup and PostgreSQL lock/CAS. A link is an association, not an accepted
price or calendar lease. Current offer reads need the configured billing calendar.

The remaining dated ANY-664 sections retain reproduction procedures and evidence
for their original revisions. To reproduce those results, use the underlying
source revision from the
[ANY-664 execution record](../exec-plans/completed/ANY-664-implementation-plan.md).
For current setup and publication, use the
[connection/link runbook](ANY-709-billing-runbook.md).

## Step 6 stored catalog acceptance (historical ANY-664)

The following records the completed ANY-664 workflow, not current setup.
ANY-709 Step 1 removes its manual account/files and DB-only public catalog. Use
[the normal connection/link runbook](ANY-709-billing-runbook.md); the old fixture
helpers are retained only under tests and are not deployment entrypoints.

The public catalog reads only immutable published revisions from the configured
`MAPPING_ACCOUNT_ID`. Set it explicitly through the shell or `.env`; `repo:up`
preserves it in the worktree runtime environment and passes it to the API. An
explicit shell value takes precedence, including an empty value. Empty means
`503 catalog_unavailable`; a configured account with no eligible revisions
returns an empty list. There is no automatic account selection or fixture fallback.

The ordinary catalog E2E tests intercept the Portal response. Their success does
not prove that a normal browser can read an offer from the working database.
Use the following separate acceptance path from the repository root on Unix/WSL.
These commands are for the **declared SIMULATED fixture account only**, not real
commercial approval. The existing worktree database must already be initialized;
the setup helper neither creates, resets nor migrates it.

First generate the contracts and run the focused checks manually. Starting the
test database below uses the separate disposable test database, not the working
catalog database.

```bash
source .venv/bin/activate
npm run generate
npm run generate:check
npm run test:api:fast
./.venv/bin/python scripts/repo.py test-db up
npm run test:api:postgres
npm --workspace @anytoolai/web run test:components -- tests/components/CatalogTransport.test.ts tests/components/CatalogPreview.test.tsx tests/components/RequestFailures.test.ts
npm run test:boundaries:web
npm run typecheck:web
./.venv/bin/python scripts/repo.py test-db stop
```

The former preview shortcuts were retired in ANY-709. The dated reproduction
commands remain in the history of this document at commit `e7d12a24`. The
original helper required the declared simulated account and an explicit UID
allowlist for the local publisher. The helper used
the existing Step 5 independently declared approval and isolated Kernel/LBX HTTP
recordings through the real clients, normalizer, evaluator and PostgreSQL
publisher. It records the actual authorized OS principal and SIMULATED evidence,
then closes its database engine. It never imports fixtures into the API/browser
runtime, sends a live provider request, inserts a hand-built mapping row, or
starts another mock service. Standalone HTTP-mock wiring/removal uses the Step 7
procedure below; real-source conformance remains a separate handoff.

The helper refuses a production/test environment, another account, another
database naming scope, a mismatched runtime scope, or an unauthorized OS
principal. Publication retains existing revision/CAS, idempotency and append-only
guards. If an existing different revision causes `mapping_revision_conflict`,
inspect it with the existing Step 5 scoped query before choosing an expected
revision; do not delete or rewrite history.

The explicit acceptance test does **not** intercept API responses. It requires
`proposal_ai` to be present in the real Portal API with the fixture's `200.02 RUB`
recurring charge, separate `14.06 RUB` connection charge and fixed allowance `25`.
It opens the list, follows the canonical product-ID route, reloads it, compares
the served revision, checks simulation disclosure, anonymous requests,
accessibility and overflow, and captures desktop/mobile evidence. Without
`CATALOG_PREVIEW_ACCEPTANCE=1` this manual acceptance test is skipped, which is
**not a PASS** for Step 6.

Also open `/ru/products` and `/ru/products/proposal_ai` in the ordinary browser
at the harness origin printed by `repo:up`. The account's older editorial cards
remain presentation placeholders and are not the source of this catalog.
The API must continue to serve the stored preview after the setup process has
exited; browsing performs no Kernel/LBX calls. Existing API tests cover source
admission saturation and production exclusion of persisted simulated evidence.

The joined Step 7 procedure below passed on 2026-10-21 after explicit owner
authorization, including the real API/DB/browser checks. Its exact revision and
saved artifacts are recorded in the completed ANY-664 plan.

## Step 7 optional HTTP mock walkthrough (historical ANY-664)

The recorded joined walkthrough below is historical. The normal technical mock
now has no billing mounts, approval files or publisher-UID startup requirement.
Current source-backed catalog setup follows the [normal runbook](ANY-709-billing-runbook.md).

**Status: the positive joined P1 acceptance passed on 2026-10-21, with 2 Chromium
projects passed and zero skips.** See the [execution record](../exec-plans/completed/ANY-664-implementation-plan.md#p1-joined-browser-acceptance--pass-2026-10-21)
for the exact revision, artifacts and verification limits. Fault/removal and
production-image checks below were not rerun in that session. All commands
below run manually from the Portal repository root on Unix/WSL. No command in
this procedure contacts live LBX. Real provider reads need separate explicit
authorization; real publication, sales and paid access remain gated on G1–G5.

`KERNEL_MOCK_ENABLED=1` makes `scripts/repo.py` append
`docker-compose.kernel-mock.dev.yml` to the existing base/agent Compose files,
using the same project and backend network. It adds one port at
`runtime.api_port + 9000`, respecting `repo:up --port-offset`. With the opt-in
absent (or `0`), the override and its source settings are omitted. Keep the flag
in the same shell for `repo:up`/`repo:down`, or set it explicitly in local `.env`.

The service reuses the API **development** Docker stage. Its only source inputs
are read-only mounts of `tools/kernel_manifest_mock/` and the versioned
`docs/contracts/kernel-capability-manifest/v1/` directory at their original
`/app/` paths. It runs the unchanged `python -m tools.kernel_manifest_mock
--host 0.0.0.0 --port 8091` entrypoint. The host port binds only `127.0.0.1`;
the service joins only `backend`, without Caddy ingress, CORS or an API
`depends_on` relationship. Existing production Docker exclusions/copy rules and
production Compose remain unchanged.

The API container receives `KERNEL_BASE_URL`, `KERNEL_SERVICE_TOKEN`, its existing
instance scope and the explicit execution-UID allowlist. The existing source
composition assigns SIMULATED provenance independently of URL/credentials.
The opt-in API also mounts `.harness/kernel-walkthrough/` for independent
simulated proposal/approval/input files. Only the explicitly invoked
`apps.api.tests.support.kernel_walkthrough` helper imports recordings; normal
`app/` runtime never imports it. The helper calls the existing
`fresh_mapping_evaluation`, real `LbxServerClient` with isolated selected-read
transport, normalizer and `publish_mapping`; Kernel always uses real HTTP.
There is no fallback on source failure. `prepare` writes the named test approval
separately; neither `dry-run` nor `publish` creates or refreshes approval.

### Opt in, inspect and publish

Generate the Step 6 wire artifacts before building its consumer. These commands
are manual prerequisites, not evidence already obtained:

```bash
export PATH="$PWD/.venv/bin:$PATH"
npm run repo:setup
npm run generate
npm run generate:check
export APP_ENV=development
export KERNEL_MOCK_ENABLED=1
export MAPPING_ACCOUNT_ID=simulated-ru-lbx-account
export KERNEL_MOCK_TOKEN="$(./.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
export KERNEL_SERVICE_TOKEN="$KERNEL_MOCK_TOKEN"
export MAPPING_OPERATOR_UIDS='[]'
export KERNEL_MOCK_SCENARIO=valid
mkdir -p .harness/kernel-walkthrough
chmod 700 .harness/kernel-walkthrough
npm run repo:up -- --reuse

dc() {
  ./.venv/bin/python -c '
import sys
from scripts import repo

raise SystemExit(repo.development_compose_cli(sys.argv[1:]))
' "$@"
}
dc config --quiet
dc config --format json | ./.venv/bin/python -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps({n:{k:s.get(k) for k in ("build","networks","volumes","ports","depends_on")} for n,s in d["services"].items()},indent=2))'
operator_uid="$(dc exec -T api id -u)"
export MAPPING_OPERATOR_UIDS="[$operator_uid]"
dc up -d --no-deps --force-recreate api

operator() {
  dc exec -T -e PYTHONPATH=.:apps/api \
    -e MAPPING_OPERATOR_LOCK_FILE=/app/.kernel-walkthrough/operator.lock api python \
    -m apps.api.tests.support.kernel_walkthrough "$@"
}
# prepare is an explicit independent SIMULATED review, using the configured
# account calendar's current date. dry-run/publish never rewrite that date.
operator prepare --output-dir /app/.kernel-walkthrough
operator dry-run --proposal /app/.kernel-walkthrough/proposal.json \
  > .harness/kernel-walkthrough/dry-run.json
operator publish --proposal /app/.kernel-walkthrough/proposal.json \
  --expected-previous-revision 0 > .harness/kernel-walkthrough/publish.json
offer_id="$(./.venv/bin/python -c 'import json; print(json.load(open(".harness/kernel-walkthrough/publish.json"))["billing_offer_id"])')"
operator query --offer-id "$offer_id" > .harness/kernel-walkthrough/query.json
./.venv/bin/python -c 'import json; a=json.load(open(".harness/kernel-walkthrough/dry-run.json")); b=json.load(open(".harness/kernel-walkthrough/publish.json")); assert a["evaluation"]["evaluated_at"] != b["evaluation"]["evaluated_at"]; q=json.load(open(".harness/kernel-walkthrough/query.json")); assert b["stored_document"]["evidence_mode"] == "SIMULATED"; assert q["mapping_revision_id"] == b["mapping_revision_id"]; assert q["document"] == b["stored_document"]; print(b["mapping_revision_id"], b["revision_number"], b["inserted"])'
```

Inspect the rendered mounts/networks/ports, including the absence of mock
dependencies on API/migrate. The whitelist above omits environment values so
credentials are not printed. Keep full `dc config` output private. The initial
empty allowlist cannot run the operator; `id -u` selects the actual container
process UID, which currently is root in the development stage. This authorizes
local CLI execution only. Repeated identical publication returns the existing
immutable row; if different prior material conflicts, query its history and
choose the reviewed expected revision explicitly. Never reset history to make
the walkthrough pass.

Print the actual worktree URLs, then open the list and canonical product URL,
follow the detail link and hard reload. Confirm exact `200.02 RUB` recurring,
`14.06 RUB` connection, allowance `25`, visible simulation and no purchase CTA.
Browser network traffic must contain only Portal catalog calls, with no
manifest calls or service credential. `/docs` is the developer-only exception:

```bash
./.venv/bin/python -c 'import json; r=json.load(open(".harness/runtime.json")); p=r["otlp_http_port"]+1000; print("http://localhost:{}/ru/products\nhttp://localhost:{}/ru/products/proposal_ai\nhttp://127.0.0.1:{}/docs".format(p,p,r["api_port"]+9000))'
mock_port="$(./.venv/bin/python -c 'import json; print(json.load(open(".harness/runtime.json"))["api_port"]+9000)')"
api_origin="$(./.venv/bin/python -c 'import json; print("http://127.0.0.1:"+str(json.load(open(".harness/runtime.json"))["api_port"]))')"
curl --fail-with-body "http://127.0.0.1:$mock_port/openapi.json"
curl --fail-with-body "$api_origin/api/catalog/products/proposal_ai"
export CATALOG_PREVIEW_PUBLICATION_FILE="$PWD/.harness/kernel-walkthrough/publish.json"
CATALOG_PREVIEW_ACCEPTANCE=1 npm run test:e2e -- \
  apps/web/e2e/catalog-stored-preview.spec.ts --trace on
# Preserve both projects' success screenshots, JSON assertions and traces
# before another Playwright run overwrites the standard result directories.
evidence_dir=".harness/kernel-walkthrough/evidence-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$evidence_dir"
cp .harness/kernel-walkthrough/{dry-run,publish,query}.json "$evidence_dir/"
cp -a .harness/playwright-results "$evidence_dir/"
cp -a .harness/playwright-report "$evidence_dir/"
dc ps --format json kernel-mock > "$evidence_dir/kernel-mock-service.json"
dc logs --no-color kernel-mock > "$evidence_dir/kernel-mock.log"
```

The browser test requires the exact `publish.json` above. It compares its
PostgreSQL revision ID/number, SIMULATED evidence, 200.02/14.06 RUB and allowance
25 with the initial API list, browser list request, linked detail request and
reload. Each project attaches list/detail/reload screenshots and safe API facts;
`--trace on` retains a trace on success too. Both desktop and mobile Chromium
must pass with zero skips. The report is `.harness/playwright-report/html`, with
machine results in `.harness/playwright-report/results.json` and attachments in
`.harness/playwright-results`. Keep these artifacts private: operator JSON is
privileged audit evidence. A skipped default CI test is not acceptance evidence.
The local QA of 2026-10-20 already proved PostgreSQL → Portal API → Chromium
without interception and the separate source checks; this remaining run joins
those checks through the standalone HTTP mock and the same stored revision.
This exact run passed on 2026-10-21 with revision 2
(`232a5492-1bab-471b-84ee-2a01ed8ac911`); screenshots and machine evidence were
reviewed. Artifacts are preserved locally under
`.harness/kernel-walkthrough/evidence-P1-20261021T023715Z/`.
Run the same acceptance command during the outage below,
preserving that run's artifacts in a separate evidence directory. The existing Step 1 test
`test_documentation_responds_while_manifest_request_is_still_delayed` covers
concurrent Swagger/OpenAPI reads; this wiring does not reimplement that behavior.

### Fail after success, recover and remove

Each failed publication below must return a nonzero status and a safe
`detail.code`; query and preview must retain the previously stored revision.
Disabled/missing cases report `selected_product_*`/`selected_metric_*`, malformed
or wrong-schema responses `kernel_manifest_invalid`, authentication
`kernel_authentication_failed`, forbidden scope `kernel_scope_forbidden`, timeout `kernel_timeout` or the outer
`preflight_deadline_exceeded`, and unavailable/down `kernel_unavailable`.

```bash
for fault in disabled-product missing-product disabled-metric missing-metric malformed-json partial wrong-schema unauthorized forbidden timeout unavailable; do
  export KERNEL_MOCK_SCENARIO="$fault"
  dc up -d --no-deps --force-recreate kernel-mock
  if operator publish --proposal /app/.kernel-walkthrough/proposal.json --expected-previous-revision 0; then
    echo "Unexpected publication success for $fault"
    break
  fi
  operator query --offer-id "$offer_id"
  curl --fail-with-body "$api_origin/api/catalog/products/proposal_ai"
done
export KERNEL_MOCK_SCENARIO=valid
dc up -d --no-deps --force-recreate kernel-mock
operator publish --proposal /app/.kernel-walkthrough/proposal.json --expected-previous-revision 0
dc stop kernel-mock
dc rm -f kernel-mock
dc up -d --no-deps --force-recreate api
dc run --rm migrate
curl --fail-with-body "$api_origin/api/health/live"
curl --fail-with-body "$api_origin/api/health/ready"
operator query --offer-id "$offer_id"
operator publish --proposal /app/.kernel-walkthrough/proposal.json --expected-previous-revision 0
CATALOG_PREVIEW_ACCEPTANCE=1 npm run test:e2e -- apps/web/e2e/catalog-stored-preview.spec.ts
```

The final publication must fail after removal; migrations, API lifespan,
readiness, query and old preview must still work. The helper is never called
at startup. To observe concurrent slow work manually, select `timeout`, start
`operator publish` in one terminal, and execute query/reload in another before
the bounded refusal. The source regression below additionally occupies the
same process-local admission owner with slow HTTP, rejects a second operation
with `preflight_saturated`, and queries/previews the saved row. Operator CLI
processes additionally share the configured local file lock, including the
walkthrough helper above. Its container path maps to the same file under the
host's `.harness/kernel-walkthrough` bind mount; filesystem permissions must
allow the chosen execution identities to open that private file. This is not
distributed saturation or paid-access/reconciliation load evidence.

### Compatible target switch and production exclusion

`test_independent_http_target_switch_changes_only_url_and_credentials` in
`test_kernel_walkthrough_postgres.py` starts an independent, credential-checking
literal HTTP test target, with no mock imports in that handler. It publishes
through the existing mock first, closes it, changes only URL/credential on the
same configured client path, then freshly republishes through the independent
target. It checks retained SIMULATED evidence, genuine-publication refusal and
production catalog exclusion over the same real DB. This proves configuration
replaceability only; it does not establish compatibility with an unbuilt real
producer. It is included in the exact PostgreSQL command below.

For a separately supplied compatible local target reachable on this worktree's
backend network, the manual API-container switch is:

```bash
read -r -p 'Independent local Kernel origin: ' KERNEL_BASE_URL
read -r -s -p 'Independent local service credential: ' KERNEL_SERVICE_TOKEN
export KERNEL_BASE_URL KERNEL_SERVICE_TOKEN
dc up -d --no-deps --force-recreate api
operator dry-run --proposal /app/.kernel-walkthrough/proposal.json
operator publish --proposal /app/.kernel-walkthrough/proposal.json --expected-previous-revision 0
operator query --offer-id "$offer_id"
```

Keep scope, proposal, approval, fixtures and provenance unchanged. Do not point
this procedure at a real producer or reclassify old rows. To restore the accepted
mock use `unset KERNEL_BASE_URL`, set `KERNEL_SERVICE_TOKEN="$KERNEL_MOCK_TOKEN"`,
select `valid` and recreate mock/API. To return to the default harness, remove
the mock as above and run `KERNEL_MOCK_ENABLED=0 npm run repo:up -- --reuse`.
That recreates the API without the dev source settings/mount. Saved simulation
remains saved simulation; genuine historic rows remain subject to ordinary
DB-only selection.

Use the dedicated test server for the canonical check. pytest owns its
disposable databases. The walkthrough uses the separate application DB.

```bash
./.venv/bin/python scripts/repo.py test-db up
npm run check
./.venv/bin/python scripts/repo.py test-db stop
```

The new focused files are `test_kernel_mock_dev.py` (opt-in/UID/config guards)
and `test_kernel_walkthrough_postgres.py` (HTTP/DB/API faults, slow saturation,
restart/removal, retry and independent-target switch). Existing browser,
production-simulation and concurrent-documentation regression sources are reused.

Production Settings already refuse every provisional Kernel URL/token, including
HTTPS test URLs. The production deployment validator now also rejects mock
flags/token/scenario, mock profiles and the dev override in `COMPOSE_FILE`.
For example, this manual command must fail before any deployment:

```bash
KERNEL_MOCK_ENABLED=1 CADDY_DOMAIN=portal.example.com \
  ./.venv/bin/python scripts/repo.py validate-production-env
```

In a separate deployment shell without the dev variables and with its required
production configuration supplied, inspect/build the real production inputs:

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml config --services
docker build --target production -f apps/api/Dockerfile -t portal-step7-api .
docker run --rm --entrypoint sh portal-step7-api -c 'test ! -e /app/tools/kernel_manifest_mock && test ! -e /app/docs/contracts && test ! -e /app/apps/api/tests'
docker build -f apps/web/Dockerfile --build-arg APP_PUBLIC_BASE_URL=https://portal.example.com --build-arg NEXT_PUBLIC_API_BASE_URL=https://portal.example.com -t portal-step7-web .
docker run --rm --entrypoint sh portal-step7-web -c 'test ! -e /app/tools/kernel_manifest_mock && test ! -e /app/docs/contracts && test ! -e /app/apps/api/tests'
```

The production service list must have no `kernel-mock`; inspect images for the
absence of mock code/contracts/recordings and review the unchanged copy rules.
Never combine the dev override with production Compose. Record actual command
statuses, revision IDs, safe failure codes, browser artifacts, mount/port/image
inspection and remaining failures separately. The recorded positive P1 PASS does
not establish real source conformance, paid access or launch approval.

## ANY-664 PR #139 review correction checks (2026-10-21)

Source corrections and lint are distinct from runtime PASS. Run these commands
manually from the repository root. The agent subsequently executed the authorized
P1 Compose/publication/browser scenario above, including its normal development
build and migration startup; the focused pytest/PostgreSQL suites below were not
rerun in that session. Keep the existing 2026-10-20 QA evidence; it does not need
to be repeated separately.

After that session, the owner reported a successful
`RUN_E2E=true npm run check` on the final changes (2026-10-21). See the completed
plan's [final verification record](../exec-plans/completed/ANY-664-implementation-plan.md#final-owner-verification--pass-2026-10-21).

1. Run the targeted quantity/calendar/approval regressions without PostgreSQL:

   ```bash
   export PATH="$PWD/.venv/bin:$PATH"
   mkdir -p .harness/any-664-review
   PYTHONPATH=.:apps/api .venv/bin/python - <<'PYTEST_FAST'
   import subprocess
   import sys
   from scripts import repo
   subprocess.run([
       sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-m", "not postgres",
       "apps/api/tests/test_lbx_selected_offer_normalization.py",
       "apps/api/tests/test_lbx_selected_offer_failures.py",
       "apps/api/tests/test_mapping_billing_calendar.py",
       "apps/api/tests/test_commercial_sellability.py",
       "--junitxml=.harness/any-664-review/targeted.xml",
   ], env=repo.canonical_check_environment(), check=True)
   PYTEST_FAST
   ```

   PASS: integral bounds accepted; 1.5 refused even at 100.00; old/future dates,
   expired/not-yet-valid policy and missing/foreign/unproven calendar refused;
   account date at UTC midnight offset accepted; crossing account midnight
   refused; both dry-run and publish protected. No real source requests.

2. Start the existing test PostgreSQL server and run persistence/HTTP regressions:

   ```bash
   .venv/bin/python scripts/repo.py test-db up
   PYTHONPATH=.:apps/api .venv/bin/python - <<'PYTEST_POSTGRES'
   import subprocess
   import sys
   from scripts import repo
   environment = repo.api_test_environment("api-postgres", repo.canonical_check_environment())
   subprocess.run([
       sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-m", "postgres",
       "apps/api/tests/test_commercial_mapping_postgres.py",
       "apps/api/tests/test_kernel_walkthrough_postgres.py",
       "apps/api/tests/test_catalog_api.py",
       "--junitxml=.harness/any-664-review/postgres.xml",
   ], env=environment, check=True)
   PYTEST_POSTGRES
   ```

   PASS: v1 → v2 → reused v1 rejects changed material/hash independently for
   technical/commercial/legal pins; unchanged historical approval is reusable;
   concurrent publishers retain one valid append; CAS/idempotency, rollback and
   append-only guards remain green. These tests use the disposable `_tests` DB;
   pytest owns its creation/migration/removal, never the working catalog DB.

3. Use the existing **Step 7 optional HTTP mock walkthrough → Opt in, inspect
   and publish** procedure above, followed by the existing `npm run test:e2e`
   command with its acceptance flag and publication artifact. No additional npm
   command or orchestration layer is required. Keep the mock enabled in the same
   shell used for startup and teardown.

   On an existing different head, inspect `operator query` for
   `selected-offer:v1:701:1001:901` and pass its reviewed revision number instead
   of 0. Never reset history. The recorded price remains valid only through
   2026-12-31; beyond that it must fail until separately reviewed fixture
   maintenance.

   PASS: both Chromium projects succeed without skips, every HTTP representation
   equals the exact published revision and material, and screenshots/results/traces
   are retained as described above. Any failed assertion, nonzero command or skip
   is not PASS.

4. After focused checks and browser evidence, run the remaining repository gates:

   ```bash
   npm run lint:web
   npm run typecheck:web
   npm run docs:check
   npm run architecture:check
   npm run generate:check
   npm run check:fast
   npm run check
   .venv/bin/python scripts/repo.py test-db stop
   ```

   PASS requires successful exits and retained results; record any unsupported
   environment check as skipped, not passed. Stop the test server after checks;
   the working stack and its immutable publications remain intact.

## ANY-664 three P2 corrections (2026-10-22)

This correction delivery runs Ruff formatting/lint and static documentation /
architecture checks only. Runtime PASS still requires the manual commands below;
no pytest, Playwright, build or migration was run during this correction.

From the repository root on Unix/WSL:

```bash
export PATH="$PWD/.venv/bin:$PATH"
npm run test:api:fast

# Isolate the independent CLI-process regressions (real local HTTP, no live LBX).
PYTHONPATH=.:apps/api .venv/bin/python - <<'PYTEST_PROCESSES'
import subprocess
import sys
from scripts import repo
subprocess.run([
    sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-m", "not postgres",
    "apps/api/tests/test_operator_preflight_processes.py",
], env=repo.canonical_check_environment(), check=True)
PYTEST_PROCESSES

.venv/bin/python scripts/repo.py test-db up
npm run test:api:postgres
RUN_E2E=true npm run check
.venv/bin/python scripts/repo.py test-db stop
```

The fast suite includes account-calendar/DST bounds, expiry during Kernel/LBX
cleanup, fail-closed lock paths and independent-process saturation/release/crash
recovery. PostgreSQL coverage includes catalog `no-store` on success/404/503,
expiry during actual advisory-lock wait, history reads and after flush, unchanged
row count/latest revision on refusal, commit before expiry, idempotency and
lost-ack recovery. It also runs two independent `publish` processes against real
PostgreSQL, then retries without a duplicate, and executes an independent
DB-only `query` while the operator file lock is held. No source mutation or real
billing operation is part of these regressions.

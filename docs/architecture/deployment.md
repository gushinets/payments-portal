# Deployment Architecture

Status: authoritative current deployment plus target contour isolation
Last source review: 2026-11-12; deployment acceptance remains separate.

## Current `ru` deployment

The AnyToolAI Portal remains pre-production. This topology is the supported
deployment composition, not evidence of a launched billing service. Its web
entry combines public product discovery and the account/auth cabinet.

```mermaid
flowchart LR
  Browser["Browser"] --> Caddy["Caddy"]
  Caddy --> Web["AnyToolAI Portal · Next.js web container"]
  Caddy --> API["Portal backend · FastAPI API container"]
  DB[("PostgreSQL 18")] -->|"healthy"| Migrate["One-shot Alembic service"]
  Migrate -->|"completed successfully"| API
  API --> DB
  API --> OTEL["Optional telemetry backend"]
  API --> Sentry["Optional Sentry error reporting"]
```

Production Compose builds web and API images and runs Alembic through a
one-shot `migrate` service after PostgreSQL becomes healthy. The API depends on
successful migration completion and its container command starts only Uvicorn;
a failed migration therefore blocks API startup. Only Caddy publishes host
ports, while PostgreSQL, API, and web remain internal. Production must provide
HTTPS termination, `ru` data residency, backups, secret storage, and
monitoring outside this repository's local Compose assumptions.

Both the API and migration service require explicit `INSTANCE_TENANT_ID` and
`INSTANCE_REGION` production environment values. `docker-compose.prod.yml`
fails interpolation when either is absent. The settings are normalized to
lowercase and are the implemented server authority for registration, login,
password reset, required legal-document discovery, authenticated session
scope, and legal writes. They are descriptive deployment identity, not
caller-selectable routing inputs. Local repository defaults are explicitly
`anytoolai` / `ru`; production has no silent contour default. The current
bootstrap and legal source support exactly `anytoolai` / `ru`. Settings,
Alembic bootstrap, and runtime legal seeding fail before successful startup or
bootstrap when a different tenant/region pair is configured. Enabling another
scope requires its dedicated contour/legal enablement ticket; the current
deployment variables are not a generic contour bootstrap selector.

The direct-provider and CloudPayments runtime has been physically removed.
The API implements configured External Billing source reads, purchase/Widget
flows, embedded polling/recovery and local paid projection/cabinet reads. Its
worker runs inside the API process; there is no separate worker service.
Production source conformance, metered vocabulary and launch retain their
acceptance gates. ANY-766 implements consumer-scoped snapshot V3, delegation V2, durable
recipient delivery, browser launch and usage integration. Step 16 verifies the
main local HTTP/browser journeys with explicitly labelled external substitutes. Remote installation/live acceptance belong to
ANY-767. Configuration and resource limits are in the
[billing runbook](../engineering/ANY-709-billing-runbook.md#connection-and-deployment)
and [worker operations guide](../engineering/billing-background-operations.md#embedded-worker-settings-and-resource-limits).

Production exposes optional `SENTRY_DSN` and `SENTRY_RELEASE` values to the
shared API/migration environment. An empty DSN keeps Sentry disabled; when a
production deployment supplies a DSN, it must use HTTPS and must also supply
the immutable release identifier through `SENTRY_RELEASE`. `APP_ENV` remains
the Sentry environment source and `OTEL_SERVICE_NAME` remains the
service-identity source. The repository does not hardcode a DSN, discover
releases from container git state, or expose separate Sentry enablement,
environment, service, sampling, debug, Spotlight, metrics, or logging switches.

Sentry is an optional outbound backend application-error destination, separate
from the optional OTLP telemetry backend. It does not own or receive tracing,
application logs, metrics, or profiling, and it does not replace persisted
database state as business truth. Project-side data scrubbing, disabled or
policy-compliant IP collection, and notifications for new or regressed
production issues are operator-managed settings; this repository does not
automate Sentry project management or broad monitoring owned by ANY-86.

`GET /api/health/live` reports only whether the API process can serve HTTP and
does not access PostgreSQL. `GET /api/health/ready` requires a successful
`SELECT 1` and readiness of the embedded worker when present. Failure returns
HTTP 503 with `{"status":"not_ready"}` without database or exception details.
Docker uses readiness for API health. `GET /api/health/billing` reports worker
status and counters. Caddy proxies these endpoints under `/api/*`.
`/health`, `/health/live`, and `/health/ready` return HTTP 404.

## Portal API ingress

The standalone dev/production Caddyfiles forward `/api/*` and the implemented
backend service endpoints to API using Compose service DNS `api:8000`:
`/internal/v1/backend-sessions/exchange`,
`/internal/v1/backend-sessions/introspect`, `/internal/v1/access-snapshots/*`
and `/internal/v1/allowance-exhaustions`. `/docs`, `/docs/*` and `/openapi.json`
also reach API. Paths/query strings are preserved; all other paths reach web.
Changing the Compose project name does not change these upstreams.

Service routes retain their receiver-owned Bearer permissions, scope checks,
browser-Origin refusal and no-store responses. Verified HTTPS is required for
production service calls. Swagger documents the protocol; it does not bypass
the browser restriction or make service credentials browser-safe.

On a shared VPS, ANY-164's shared edge owns ports 80/443. Do not start this
stack's standalone `caddy` service there. Attach only API/web to the operator's
edge network and reproduce the path routing above with environment-scoped
aliases (for example `payments-staging-api` and `payments-staging-web`). Keep
databases private and staging aliases/hostnames separate from production.
The infrastructure owner supplies the actual network, aliases and verified
TLS endpoints; ANY-767 verifies them on the installed pair. A direct API
healthcheck does not prove edge routing. Smoke-test service refusals, actual
exchange/snapshot calls, Swagger and ordinary web routes through the edge.

## Scope Creep Guard test registration

The Portal and Scope Creep Guard (SCG) owners confirm each row before the
operator changes the agreed test contour. Record the UTC date and confirmation
source for both owners, then mark each row **confirmed**, **installed**, and
**verified** as evidence becomes available. The examples below are **proposed**.

| Parameter | Direction and owner | Proposed value or source | Verification |
|---|---|---|---|
| `consumer_id`, `technical_source_id` | Portal registry, Portal operator. SCG operator sets `SCOPE_GUARD_PORTAL_CONSUMER_ID`. | Both `scope-creep-guard`. | Each ID is unique in Portal. The consumer ID matches SCG and the public callback pair. |
| `product_id`, `metric_key`, `unit` | SCG publishes V1. Portal assigns the product to its source. | `scope_creep_guard`, `scope_creep_guard.checks`, `check`. | Both owners confirm SCG is the sole execution and usage owner. Check the enabled product and active metric in the V1 response. |
| Tenant and region | Portal operator sets `INSTANCE_TENANT_ID` and `INSTANCE_REGION`. SCG sets `SCOPE_GUARD_PORTAL_TENANT_ID` and `SCOPE_GUARD_PORTAL_REGION`. | `anytoolai` / `ru` for rehearsal. | The instance, private registration, SCG and live responses agree. The web locale selects the language. |
| `backend_base_url`, `callback_url` | SCG operator includes its HTTPS origin in `SCOPE_GUARD_ALLOWED_ORIGINS` and sets `SCOPE_GUARD_PORTAL_CALLBACK_URL`. Portal operator sets the private registry and web pair. | Rehearsal origin `https://scg.example.test` with callback path `/portal-session/callback`. | Verify an origin-only base URL and an exact callback match across all three settings. The callback has the same origin and contains no credentials, query or fragment. |
| Portal API and authorization | Portal operator supplies HTTPS addresses. SCG sets `SCOPE_GUARD_PORTAL_API_URL` and `SCOPE_GUARD_PORTAL_AUTHORIZE_URL`. | Test ingress origin and the page at `/[locale]/backend/authorize`. | Verify that the ingress reaches the API service routes and authorizes through the matching web instance. |
| SCG service credential | SCG → Portal. Portal operator resolves `backend_to_portal_current_secret`. SCG operator injects the matching `SCOPE_GUARD_PORTAL_SERVICE_KEY` only into its backend. | First secret-store entry, with `backend-session:exchange` and `backend-session:introspect` in the Portal record. | Confirm SCG can exchange its code and introspect its delegation. |
| Manifest credential | Portal → SCG. Portal operator resolves `portal_to_backend_current_secret`. SCG operator injects the matching `SCOPE_GUARD_PORTAL_BACKEND_SERVICE_KEY` only into its backend. | Second secret-store entry. Set `SCOPE_GUARD_PORTAL_BACKEND_PERMISSIONS=manifest:read` on the DEV-1058 receiver. | Confirm the receiving settings on the deployed version and verify Portal's authenticated V1 request against SCG. |

When configuring the DEV-1058 receiver, the SCG operator must also set
`SCOPE_GUARD_PORTAL_INTROSPECT_TIMEOUT` explicitly. Use a positive timeout
of at most 30 seconds (2 for rehearsal). Confirm that the backend starts
with the supplied settings before activating the product.

### Baseline and sign-in registration

1. Record the test versions, contour, worker mode, consumer and source IDs,
   product scopes, permissions, configured and persisted policy revisions, and
   callback pairs. Save an approved recovery configuration in the operator's
   protected storage. Require HTTP 200 with `status=ready` from
   `GET /api/health/ready` and record `status` from `GET /api/health/billing`.
2. Read `GET /api/catalog/products` and request
   `GET /api/catalog/products/{product_id}` for every existing ID. Require HTTP
   200 for each request and `completeness=complete` for the list. Record each
   card's ID, availability and configured owner. Verify every existing callback.
   Stop if the list is partial, a card is missing, ownership conflicts, or the
   resulting registry would exceed 16 consumers. If SCG is already registered,
   verify its policy, credentials and callback against the confirmed values.
   Preserve its product scope and existing entries in both registries. Resolve
   any mismatch with both owners before proceeding.
3. For a new registration, prepare two independent secret-store entries.
   Check them against all current and previous keys in both directions.
   Resolve the references on the server before Portal loads Settings.
   Send only `consumer_id` and
   `callback_url` pairs to web in `BACKEND_CALLBACKS`, and compare each pair
   exactly with its `BACKEND_CONSUMERS` counterpart.
4. Only if SCG is absent, add one private record with `allowed_products: []`
   and the two session permissions above, plus its public callback pair.
   Use a positive `consumer_policy_revision` and check its
   persisted history. Any change to scope, permissions or source requires a
   revision greater than the stored one. Confirm a tested
   `PAID_ACCESS_CLOCK_SKEW_SECONDS` value in the range 1–299. Keep
   `access-snapshot:read` and `allowance-exhaustion:write` off in Portal and
   `usage:read` off on SCG for this sign-in stage.
5. Preserve every existing consumer. The first nonempty `BACKEND_CONSUMERS`
   registry replaces implicit Kernel discovery. If the registry is empty
   and Kernel serves the catalog, prepare an explicit Kernel entry alongside
   SCG and count both toward the limit.

   - Set Kernel's `consumer_id` and `technical_source_id` to `platform-kernel`
     and use the instance tenant and region. Confirm the full
     `allowed_products` list (including products absent from the current
     catalog), `permissions` and fixed HTTPS `callback_url` with the Kernel
     owner. The callback must share the exact origin of `KERNEL_BASE_URL`.
   - Set `backend_base_url` to `KERNEL_BASE_URL` and keep `KERNEL_SERVICE_TOKEN`
     as `portal_to_backend_current_secret` (Portal → Kernel). Obtain an
     independent `backend_to_portal_current_secret` (Kernel → Portal).
     Check Kernel's policy revision against its stored history as in step 4.
     Add the Kernel callback pair to `BACKEND_CALLBACKS`.

   Before stopping any instance, validate the complete proposed
   `BACKEND_CONSUMERS` with API `Settings` and `BACKEND_CALLBACKS` with web's
   `parseBackendCallbacks`. Require an exact match of all consumer IDs and
   callback URLs across both registries. Stop here if either check fails.
6. Stop the old API instances and embedded workers. Apply the private registry
   to API and the public pairs to web together. After restart compare the
   installed pairs, policy revisions, health and worker mode. Verify that SCG
   snapshot delivery is disabled. Check every original callback and the new
   SCG pair. Repeat the catalog reads from step 2 and require exactly the
   original product IDs with unchanged owners and availability. For a new
   empty SCG scope, its card must return 404 and discovery must make no SCG
   requests.
7. Send the confirmed table, directions, permissions, endpoints, verification
   steps and both protected references to the agreed SCG developers through
   the approved channel. Record the UTC date and the recipient's confirmation
   that both entries are accessible. Keep the handoff open until confirmed.
   Keep private references and credentials out of the acceptance report.

### Manifest activation, recovery and evidence

Run the [SCG sign-in and manifest checks](../contracts/product-backend-api/README.md#scope-creep-guard-verification)
independently. For manifest activation, wait until SCG serves the authenticated
V1 endpoint over HTTPS. If the confirmed product is absent, add it only to
SCG's `allowed_products`, increase its revision and repeat the synchronized
restart. Verify the policy on every API instance. Leave other consumers and
public pairs unchanged. Repeat the health and callback checks. Require a
complete list of exactly the original IDs plus the SCG product, each once.
Read every card again. Require HTTP 200, the requested ID, the confirmed SCG
owner and source, and unchanged original owners and availability.

If a comparison fails, stop expanding the registration. Restore the original
bindings and remove the newly added SCG product from its scope. Increase each
changed policy revision above its stored value on recovery. Preserve policy
history, then repeat health, callback and catalog checks before resuming.

Reconcile all seven acceptance criteria with the rehearsal, installation,
handoff and independent sign-in and manifest results. Local loopback runs
count only as rehearsals. For each stage, record UTC, service revisions,
contour, verified parameter names or safe values, applied revisions,
before/after catalog observations, statuses and reasons for gaps.
Keep incomplete stages open. Exclude real
registry arrays, credentials, protected references, user identifiers, cookies,
headers, codes, state, verifiers, tokens, fragment URLs and raw traces.

## Target contour deployments

Each production contour is its own data plane: web, API, PostgreSQL and configured
External Billing credentials and objects. A `ru` instance
does not serve `eu` or `us`. No user or payment data may be silently replicated
between contour data planes.

Region Resolver is deployed separately. It is not part of this Compose stack.
This portal may later receive the resolver origin as instance configuration.
The conceptual user-facing destination is the AnyToolAI Portal for the selected
contour, with Platform Kernel as a separate API/service boundary; no separate
Application Portal peer frontend is required. The Resolver API schema remains
undefined, and this topology defines no response fields or client behavior.
Contour-local embedded polling remains the default. Compose and the harness
forward credentials for the opt-in LBX first-activation receiver. Its route
returns 404 by default, and live enablement follows the
[receiver operating procedure](../engineering/billing-background-operations.md#lbx-first-activation-webhook).
Keep polling enabled and retain existing receipt history.

The clean baseline validates the configured scope and then bootstraps only the
currently supported `anytoolai` / `ru` contour and its RU country membership.
It never silently substitutes RU data for a different configured scope or
authorizes one production database to operate as two contours.

<a id="one-time-step-4-recreate-and-bootstrap"></a>

## One-time Step-4 recreate and current bootstrap

The Step-4 database is a destructive compatibility boundary. Pre-Step-4
application binaries must never run against it. A database stamped with any
discarded pre-Step-4 migration revision is recreated, not upgraded, downgraded,
stamped or bridged into the clean baseline. Image-only rollback across this boundary
is forbidden: rollback or recovery restores a matching application and
database baseline. Any reset, bootstrap, schema verification, or smoke failure
blocks rollout.

Retired post-Step-4 ANY-709 branch labels use the separately verified
[consolidation transition](../engineering/ANY-709-billing-runbook.md#consolidated-any-709-migration).
They must not be confused with discarded pre-Step-4 databases.

Before starting, identify the exact target application revision/image and
target environment, and record the pre-reset application/database pairing.
Stop every pre-Step-4 API, web, worker, and scheduler process that can access
the database and verify that it cannot restart against the clean database.

For the repository-managed local harness, read `worktree_id` and `compose_project` from
`.harness/runtime.json` or from the JSON previously printed by
`python scripts/repo.py up`. Keep the matching worktree metadata and run
from the repository root, without process-level `DATABASE_URL` or `POSTGRES_*`
overrides from another environment:

```bash
python scripts/repo.py reset --confirm <worktree_id>
python -c '
from scripts import repo
repo.run_development_compose(
    repo.load_worktree_runtime(), "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--wait", "postgres"
)
'
python scripts/repo.py migrate-api
```

`reset` executes the harness-scoped Compose
`down --volumes --remove-orphans`, deleting the application's local volumes and
data while retaining the runtime metadata. This is a destructive local reset,
not a normal upgrade. The harness Compose command starts only the application
PostgreSQL server; `migrate-api` applies `alembic upgrade head` to that harness
database. The healthcheck waits for TCP readiness, excluding the socket-only
temporary server used during cold initialization.
`test-db up` targets a separate disposable test project and port; it
does not start the application server and cannot replace this step. See the
[test-server lifecycle](../engineering/TESTING.md#test-environment-and-server-lifecycle).

The clean baseline migration owns schema creation and configured-contour/legal
bootstrap; subsequent revisions apply through the same `upgrade head`. The
[schema reference](payment-portal-data-model.md#physical-baseline) owns the
current migration chain and table inventory. Do not create a separate
bootstrap CLI. Before starting normal runtime on a fresh database, verify:

- Alembic reports one head and the database is at that head;
- the current head is `20261218_0016` and exactly 30 application tables exist;
- every removed legacy catalog/order/payment/provider/subscription/
  entitlement/trial table is absent;
- all seventeen billing/link/purchase tables are empty before explicit flows;
- only the configured contour/country state is present;
- the expected legal entity and six current legal document rows match the
  canonical legal source.

The [Step 10 consumer cutover](../contracts/product-backend-api/README.md#implemented-step-10-settings-and-cutover)
requires the updated Portal/Kernel/browser together. Migration 0009 preserves
retained delegation credentials; API startup installs the configured P/digest
guard. Old Kernel-only identity binaries are not a supported rollback.

After verification succeeds, start only the matching application stack:

```bash
python scripts/repo.py up --reuse --port-offset <original_port_offset>
```

Use the original `up` port offset (`0` if none was supplied), so runtime metadata
continues to identify the same application server. If needed, recover it as
the saved `postgres_port` minus `runtime_config().postgres_port` from
`scripts.repo` in this checkout.

The Compose `migrate` service runs the same `alembic upgrade head` before API
startup. The API legal seed remains an idempotent, fail-closed runtime check of
canonical legal material, not a second schema authority. Run retained
provider-independent registration, login, session, password-recovery, and
legal smoke checks.

For shared dev/test/pre-production environments, operators must use that
environment's authoritative process-stop and database destroy/recreate
mechanisms. This repository has no canonical shared-environment commands for
those actions, so the runbook does not fabricate them. The required order is
still: stop and fence old consumers; recreate the old-stamped database; apply
the current head/bootstrap from the matching build; perform the same
schema/bootstrap checks; start only the matching runtime; run the
provider-independent auth/legal smoke suite.

On any failure, keep rollout blocked. Recovery restores or recreates a matching
application+database pair. Never roll back only the image while preserving the
Step-4 database.

## Reviewed image installation (ANY-766 Step 17)

The optional `deploy/compose.images.yml` removes application build contexts and
selects `PORTAL_API_IMAGE` (also used by `migrate`) and `PORTAL_WEB_IMAGE` from the
operator's environment file. Use immutable registry digests after publication,
or unique reviewed version tags already present locally; `latest` and untagged
references are refused by `scripts/repo.py image-up`. The override never pulls.
The existing source-build Compose path remains available. These Linux commands
require a matching reviewed control checkout and Docker Compose supporting
`!reset`. No portable installer or additional release service is used.

`.github/workflows/publish-images.yml` is manually dispatched with `backend`,
`frontend` or `all`. Its default is build only; `publish=true` is a separately
authorized post-review GHCR action. Backend builds do not require frontend inputs.
Frontend builds require `APP_PUBLIC_BASE_URL` and `NEXT_PUBLIC_API_BASE_URL`.
Set the optional `NEXT_PUBLIC_KERNEL_WEB_BASE_URL` (workflow input
`kernel_web_base_url`) to the public Kernel launch base URL, including any base
path; empty keeps product launch links unavailable. The local harness forwards
this value from `.env`, with the process environment taking precedence. Compose
source builds pass it into the web builder, alongside the optional public
`NEXT_PUBLIC_SENTRY_DSN`. Runtime environment changes do not rewrite the browser
bundle; changing the launch URL requires rebuilding the web image.
Frontend image tags include the workflow run ID so
builds with different origins cannot silently share a source-only tag.
Never send backend consumer credentials as build arguments.

Prepare a private environment file from `.env.production.example`, with actual
scope, DB, browser origins and consumer credentials, plus the selected image refs.
Retain the existing Compose project/volume names on updates. An operator creates
one private directory and shared lock path for all control checkouts. After
review and explicit installation authorization, parameterized commands are:

```bash
ENV_FILE=/operator/portal/images.env
PROJECT=payments-portal-prod
LOCK=/operator/portal/locks/deployment.lock
# Pull only the reviewed digests, with separately authorized registry access.
# docker pull "$PORTAL_API_IMAGE"
# docker pull "$PORTAL_WEB_IMAGE"
./.venv/bin/python scripts/repo.py image-up --env-file "$ENV_FILE" \
  --project "$PROJECT" --lock-file "$LOCK"
# Frontend-only: existing compatible backend, migration and volumes are untouched.
./.venv/bin/python scripts/repo.py image-up --env-file "$ENV_FILE" \
  --project "$PROJECT" --lock-file "$LOCK" --frontend-only
# Standalone host only: shared VPS installations use their operator-owned edge.
docker compose --project-name "$PROJECT" --env-file "$ENV_FILE" \
  -f docker-compose.prod.yml -f deploy/compose.images.yml \
  up -d --no-deps --no-build --pull never caddy
```

For a shared VPS, the operator supplies a network-only overlay such as
`/operator/portal/network.yml` and sets its environment-scoped names in the same
`ENV_FILE` (`PORTAL_EDGE_NETWORK`, `PORTAL_API_ALIAS`, `PORTAL_WEB_ALIAS`):

```yaml
services:
  api:
    networks:
      edge:
        aliases: ["${PORTAL_API_ALIAS:?set the environment-scoped API alias}"]
  web:
    networks:
      edge:
        aliases: ["${PORTAL_WEB_ALIAS:?set the environment-scoped web alias}"]
networks:
  edge:
    external: true
    name: ${PORTAL_EDGE_NETWORK:?select the existing shared edge network}
```

Only API/web join the existing shared edge; PostgreSQL and `migrate` retain the
private backend network. Do not start standalone Caddy on this path. Supply the
same overlay for the initial installation and **every** full or frontend-only
update, retaining the existing project and lock:

```bash
NETWORK_OVERLAY=/operator/portal/network.yml
./.venv/bin/python scripts/repo.py image-up --env-file "$ENV_FILE" \
  --project "$PROJECT" --lock-file "$LOCK" --network-overlay "$NETWORK_OVERLAY"
./.venv/bin/python scripts/repo.py image-up --env-file "$ENV_FILE" \
  --project "$PROJECT" --lock-file "$LOCK" --network-overlay "$NETWORK_OVERLAY" \
  --frontend-only
```

The optional overlay path is relative to the caller's working directory.
Configuration validation and all update commands use the same file order:
production Compose, operator network overlay, then image selection. Omitting
the flag retains the standalone configuration; `COMPOSE_FILE` does not add
files to this explicit selection. A missing or invalid overlay fails at
`compose config` before any service is stopped.

`image-up` holds the deployment lock throughout. A full update first imports
application settings from the selected backend image using the migration
service's effective Compose environment. The temporary check starts without
dependencies, and a settings error aborts before stopping the existing API.
A successful check is followed by stopping the API (including its embedded
worker), waiting for retained PostgreSQL, running migrations, and starting
the API and web with health checks (`--wait` for both).
The default API stop grace is 75 seconds for the
default 60-second worker I/O budget; increase `PORTAL_API_STOP_GRACE_PERIOD` if
raising that budget, retaining time for cleanup. PostgreSQL readiness uses TCP
and a cold-initialization start period. A migration failure leaves the old API stopped; do
not restart it to bypass the failure. No command deletes volumes. Close public
ingress and disable all other producers/automation for the whole maintenance
window; the per-command lock does not replace that operational ownership. Take
and verify separate application/database backups before updating retained data.
Use the existing backup/recovery procedure and matching reader+database pair;
never repair failure by downgrading, stamping or rewriting purchase history.

#### Audited purchase resolution (ANY-821)

Coordinate the API/worker and web upgrade. Close public ingress, disable
scheduled and one-off billing operations, and stop and drain every old API and
worker producer before migrating the retained PostgreSQL database. Verify the
backup and the current application/database pairing. Upgrade to
`20261218_0016` with producers stopped. This joins the ANY-821 and ANY-937
revisions and applies the missing migration on either upgrade path. Start the compatible API/worker and
web images together and verify their readiness and saved-purchase contract
before resuming ingress. The web image consumes both terminal outcomes in the
generated purchase contract. Follow the
[quiesced procedure](../engineering/ANY-709-billing-runbook.md#resolve-a-held-purchase-or-close-a-late-object-case-any-821)
for each supported nonproduction maintenance operation. Both terminal writers
refuse production. Production authorization and source evidence remain
governed by ANY-767 and ANY-504.

Before activation, roll back only to a verified compatible database/image
pairing after checking the applicable migration guards. Revision `20261130_0015`
refuses downgrade if any `resolved_external_terminal` purchase or
`any821-*` review evidence or resolution document is retained. This includes
audits of a `resolved_no_external_effect` purchase and closed late cases.
Those records require compatible readers and writers even if the database
could otherwise be opened by an older image. Keep compatible images and
correct forward, or use a separately approved recovery of a verified backup
and matching images. Preserve terminal and audit history.

#### Widget activation window (ANY-897)

The Portal image for ANY-897 applies migration `20261123_0014`, which enforces
one Widget activation queue row per billing account and subscription. Any retained
`widget_activation_check` row, including a completed job, blocks downgrade
from that revision. If rollback is required, use the backup/recovery procedure
to restore a verified database and matching application images.

Production Compose and `.env.production.example` use a 780-second Widget
activation window. Before updating an existing installation, set
`BILLING_WIDGET_ACTIVATION_WINDOW_SECONDS=780` in its private environment file
or remove the old setting to inherit the Compose default. Check the effective
API value for shell or overlay overrides before running a full `image-up`.
The setting applies when the API saves a new window. Existing windows retain
their saved deadlines.

### Paired compatibility and synchronized cutover

The locally verified ANY-766 source pair used
Portal migration head `20261113_0013`, Kernel head `0022`, consumer identity V2,
AccessSnapshot V3, manifest/invalidation/usage/exhaustion V1. Source baselines are
Portal `2e328bb59af690ec3a4599da0ce4556f9bedce76` and Kernel
`c153aaa200770ee156537e30fea1ebb3d085b434`, plus their review corrections.
Earlier image rehearsals do not verify this corrected pair.
Record final reviewed source SHAs, actual image IDs/digests and all frontend
build inputs with the selected environment. Equal source labels or Alembic heads
alone do not establish application/peer compatibility.

The Portal reader floor includes the ANY-765 selected-consent digest fix and
ANY-766 Step 11: new product-link-v4 / purchased-technical-terms:v3 /
accepted-purchase:v4 histories require these readers even if the migration head
has not changed. Pre-selected-digest readers and pre-Step-11 readers are excluded.
No image-only rollback to them is supported. Historical documents/digests,
allowance IDs and quantities remain unchanged. The old Kernel-only delegation
API and snapshot V2 binaries are also excluded; there is no rolling mixed-wire
mode for this cutover.

The earlier correction expanded the policy digest to include permissions and
technical source without a DB migration or wire-version change. When crossing
that digest boundary on an existing installation, stop Portal
API/workers and configure P **above the persisted P for every configured consumer**
before the first corrected startup. A fresh database may use P=1. Do not manually
edit policy rows, decrease P, or restart the old Portal binary against the expanded
digest merely because the migration head is unchanged. This changes P, not R,
purchase ownership, allowance IDs or usage. A consumer-ID change never transfers
historical purchases or delivery history. Keep that ID identical in the Portal
registry, Kernel API/worker environments and Kernel frontend build. The remaining
activation correction requires migration `20261113_0012` with API/workers stopped;
that migration alone does not require changing P.

The Kernel image installer also checks the web image's compiled consumer through
its `io.anytoolai.portal-consumer-id` label before installation or a frontend-only
replacement. Rebuild older unlabelled images; runtime variables cannot repair a
missing or foreign build audience. Compatible frontend/backend source revisions
may still differ.

Before installing this pair over the Step 8 baseline:

1. Close both ingress paths and stop Portal API/embedded workers and all extra
   producers. Use the running Kernel revision's `prod-quiesce` to stop admission,
   drain every `created/running` job, then stop workers. A failed drain keeps the
   worker running and blocks migration. Verify backups of both independent DBs.
2. Configure all consumers, source/owner mappings, directional credentials,
   fixed callbacks, allowed products and monotonic policy versions together.
   Preserve the existing Kernel audience and identity; never transfer retained
   allowance ownership by changing configuration. Enable Kernel invalidation and
   usage receiver permissions before enabling Portal delivery.
3. While both old application sets remain stopped, run Portal's selected
   `migrate` image through its head: 0009 binds retained delegations
   and policy scope; 0010 partitions recipient/outbox/work keys and retires stale
   claims; 0011 adds exhaustion deduplication; 0012 retains allowance activation
   and introduces V2 internal evidence readers/writers; 0013 bounds new code
   issuance while preserving expired-token recovery evidence. Downgrade refuses
   retained V2/allowance activation evidence or issuance budgets. Keep all old
   Portal APIs/workers stopped and start only updated binaries.
   Configure consumers before first API startup installs/verifies P/digest
   and recipient state. Do not run an old worker against migrated delivery keys.
4. Use the selected Kernel images and its existing runner through the head above:
   `0020` retains R floors and usage/reservations while clearing incompatible
   cache metadata and initializing consumer/P; `0021` adds durable exhaustion;
   `0022` binds retained history to one consumer without changing usage/replay keys.
   Ambiguous ownership refuses migration; do not clear history to bypass it.
   Start only compatible API/worker binaries with the retained consumer ID; see
   [Kernel binding rules](https://github.com/gushinets/anytoolai-platform/blob/main/docs/contracts/portal-kernel-paid/README.md#service-requests-and-identity).
   Require profile generation, matching source checks, readiness and activation
   as documented in the Kernel deployment runbook. Retain both DB volumes.
5. Start the matching Portal API/web with `image-up`, verify auth/access and
   independent recipient recovery, then reopen ingress only after the approved
   acceptance. Browser identity V1 requires fresh delegation; preserve same-owner
   pending frozen starts and keys. Policy-only changes advance P, never reset R
   or usage. Restore a matching verified backup pair on incompatible rollback.

### Historical Step 17 image rehearsal — 2026-11-11

Local Linux builds on 2026-11-11 used Docker Engine 28.1.1 / Compose 2.35.1.
Their source baselines were Portal `0b1cbfa310c02aee182a75aaf7608fc587266a67`
and Kernel `88da001f0595a4bc8e4729423acd2340bf7b73ca`, plus the then-local Step 17
diff. These pre-review images do not contain the later PR corrections and are
not the corrected installation selection. Their local IDs (no registry digest) were:

- `any766-step17/portal-api:local` — `sha256:50a2e49078d1c1d4689a4178b67799669eaefa2e0cba493108f506e2ae7450fe`.
- `any766-step17/portal-web:install-verified` — `sha256:b369e48d7c2943603d7d3f7eb428baeaa6c06a002365453d62b048ca354f4bfe`.

Backend target: `apps/api/Dockerfile`, `production`, using its checked-in lock.
Web target: `apps/web/Dockerfile`, `runtime`; build inputs were
`APP_PUBLIC_BASE_URL=https://portal.step17.example.test`,
`NEXT_PUBLIC_API_BASE_URL=https://api.step17.example.test`, empty public Sentry DSN.
These reserved test names are configuration inputs; no public DNS/TLS installation
is claimed. Runtime probes use container HTTP. Source labels carry the baseline
SHA above with `-step17-local`; the controller includes the local Step 17 working
diff. Rebuild and record the final reviewed source/digests after review.
Shell variables override Compose env-file values; clear stale deployment inputs
before selecting an environment.

The disposable image rehearsal passed initial installation, production web HTTP
and compiled-origin checks, frontend-only replacement without changing backend/DB
container identities, backend/container recreation with retained synthetic user
and usage state, and then-current heads `20261111_0011` / `0021`. Both real non-root
Kernel backend users could read the activation marker. An intentionally failing
forward migration in each application's fixture image kept admission closed;
recovery with the selected good images retained data and Kernel's prior
profile/activation state. All nine cases passed; only run-owned containers,
networks and volumes were removed. This packaging rehearsal uses synthetic data
and reuses Step 16's paid HTTP/browser proof for unchanged runtime sources.

Registry publication, remote installation, live LBX/SMTP/provider and the full
real-service journey remain ANY-767 acceptance. The subsequent correction pass
verified the affected joint policy/delivery/usage scenarios and custom-consumer
browser authorization through an isolated Caddy web replacement; see the
[Kernel correction rehearsal](https://github.com/gushinets/anytoolai-platform/blob/main/infra/deployment/README.md#pr-correction-web-update-rehearsal--2026-11-12).

## Local worktree deployment

`scripts/repo.py` creates a Compose project name and ports derived from the Git
worktree. PostgreSQL, the one-shot migration service, web, API, and the optional
observability service are scoped to that project. No fixed container names are
permitted in development Compose.

## Platform Kernel connection

Platform Kernel is a separately deployed service and repository in the **same**
contour. Portal reads its configured Capability Manifest endpoint and serves
authenticated consumer-scoped snapshot V3. Its embedded worker sends invalidations through the
same Portal → Kernel connection automatically when enabled; configure the
Kernel receiver permission before starting the sender. See
[delivery startup and recovery](../engineering/billing-background-operations.md#any-766-step-7--durable-kernel-invalidations).
Focused paired local acceptance passed in ANY-766 Step 16. Follow the
[pinned implementation map](../integrations/platform-kernel.md) and the boundary
defined by [ADR 0005](decisions/0005-external-billing-boundary.md) and the accepted
[Portal <-> Kernel Access Contract Design](../superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md).
This repository must not copy Platform Kernel runtime tables or store its
artifacts and usage events.


The web process receives `BACKEND_CALLBACKS` only, with `consumer_id` and
`callback_url` matching the private API/worker registry. It never receives
`BACKEND_CONSUMERS`. This public registry is read at server runtime; Kernel's
consumer ID remains a frontend build input. Email must be verified before code
issue, exchange or delegated introspection; unverified users can confirm email
and recheck the authorization page without losing the pending PKCE request.

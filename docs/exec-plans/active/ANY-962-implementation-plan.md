# ANY-962 and ANY-961 — Configure Prompt Optimizer on the shared test Portal

## Final Expected Outcome

An operator can deploy Payment Portal and PromptTune to a shared HTTPS test
environment using reviewed, versioned settings and environment-owned secrets.
The extension team receives a usable Portal sign-in URL, the service API base
URL, secret-store references for the two server keys, and a working link to
the selected Prompt Optimizer offer at
`https://<portal-test-web-host>/ru/products/prompt_optimizer`.

A verified user can sign in through Portal, open the offer review, and pay
through test LBX 043. After authoritative billing reconciliation, the user's
cabinet and PromptTune show the same purchased allowance. An unpaid return
and a separate account leave the allowance absent. Reconciliation of the
same paid cycle retains the allowance ID and quantity.

## Baseline and scope

- [ANY-961](https://linear.app/paveldik/issue/ANY-961) owns consumer registration,
  callback, service credentials, delegated identity, and live manifest reads.
  [ANY-962](https://linear.app/paveldik/issue/ANY-962) owns the test offer,
  purchase, allowance, and offer URL handoff. Both were In Review when this
  plan was prepared. Their local results and the shared deployment have
  distinct evidence. See the [Portal rollout instructions](https://linear.app/paveldik/issue/ANY-962#comment-eb2c6b27-5bc0-4f27-ba04-7d94583c381b).
- Start from Portal ANY-947(`6e954619`), or revalidate a reviewed successor.
  The existing consumer registry, dynamic catalog, commercial mapping CLI,
  checkout, billing worker, and AccessSnapshot V3 serve this integration.
  Plan a deployment template and operational instructions. The tested path
  requires no Portal application or schema changes.
- The isolated run used PromptTune ANY-956(`10ab0b63`), PostgreSQL, Redis,
  and migration `010`. Portal read the live manifest and published
  `selected-offer:v1:33:1:1` at product-link revision `1`. The buyer received
  one package of 2 improvements. The control account stayed empty, the
  unpaid path issued no package, and repeat reconciliation retained the same
  allowance ID and quantity. The operator triggered payment twice, so the
  one-payment scenario is still outstanding. The local offer revision
  and local accounts belong to that run's database.
- Select a PromptTune test build containing both the
  [ANY-955 callback](https://linear.app/paveldik/issue/ANY-955) and the
  [ANY-956(#95)](https://github.com/gushinets/PromptTune/pull/95) manifest,
  snapshots, and invalidation support. Use the tested build or record the
  compatible successor. Chrome’s native callback acceptance belongs to
  ANY-955. Spending an allowance and perpetual offers belong to ANY-957 and
  ANY-937, respectively.

## Step 1 — Version the test deployment settings

**Outcome.** An operator can assemble the complete stage configuration from
the repository and the stage's secret store. Select the authoritative place
for versioned settings before implementation. Use the existing stage
configuration repository if one exists. Otherwise add a small, opt-in
  `deploy/prompt-optimizer.stage.env.example` in Portal and a companion
  PromptTune template, with links from the
  [deployment guide](../../architecture/deployment.md#prompt-optimizer-test-stage).
  Build on
[.env.production.example](../../../.env.production.example), keeping only
the settings specific to this integration in the stage template. Keep
credential values and resolved credential-bearing JSON in the private
deployment environment.

### Portal runtime, images and ingress

- Set `INSTANCE_TENANT_ID=anytoolai` and `INSTANCE_REGION=ru`. Select stable
  stage Compose project, database and volume names, with stage-only
  `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. Use the normal
  migration service. Retain existing stage state when updating. The standard
  image Compose uses `APP_ENV=production` with the separate stage resources
  and its HTTPS configuration.
- Set `APP_PUBLIC_BASE_URL` to the stage web HTTPS origin, build or select
  web with the stage `NEXT_PUBLIC_API_BASE_URL`, and allow the stage web
  origin in `CORS_ALLOW_ORIGINS`. Keep existing frontend build settings
  such as `NEXT_PUBLIC_KERNEL_WEB_BASE_URL` wherever the stage uses Kernel.
  Select matching `PORTAL_API_IMAGE` and `PORTAL_WEB_IMAGE` references.
- Set `CADDY_DOMAIN` to the stage hostname in both modes. Compose resolves
  the Caddy service even when a shared edge serves traffic. On a shared VPS, use the
  existing network-only overlay and stage-scoped network aliases for API
  and web. Forward `/api/*` and the [service routes](../../architecture/deployment.md#portal-api-ingress)
  including exchange, introspection, and snapshots to the API. Route
  browser pages to web; keep PostgreSQL on the private network.
- Supply the stage mail settings `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM_EMAIL`,
  `SMTP_USE_TLS=true` and any required SMTP credentials to support verified
  accounts. Existing verified test accounts can be reused for the purchase.

### Consumer registration and directional credentials

Update the `prompt-optimizer` entry in private `BACKEND_CONSUMERS`, or add it
if it is absent:

```json
{
  "consumer_id": "prompt-optimizer",
  "technical_source_id": "prompt-optimizer",
  "tenant_id": "anytoolai",
  "region": "ru",
  "consumer_policy_revision": 1,
  "allowed_products": ["prompt_optimizer"],
  "permissions": [
    "backend-session:exchange",
    "backend-session:introspect",
    "access-snapshot:read"
  ],
  "backend_base_url": "https://<prompttune-test-host>",
  "callback_url": "https://<prompttune-test-host>/v1/auth/callback",
  "backend_to_portal_current_secret": "<prompttune-to-portal-key>",
  "portal_to_backend_current_secret": "<portal-to-prompttune-key>"
}
```

Update or add the same `consumer_id` and `callback_url` in web's
`BACKEND_CALLBACKS`.
The web receives this public projection only. Use `1` on a fresh
registration; compare with the installed policy on an existing stage and
increase the revision when changing the policy. Keep a single owner for
`prompt_optimizer`. A first registry entry switches discovery away from
legacy Kernel settings. Preserve every existing registry entry and migrate
legacy-only Kernel ownership and its callback in the same stage configuration
if that stage already serves Kernel products.

Use the agreed `https://api.anytoolai.store/v1/auth/callback` only after
verifying isolation of the test routes, settings, storage and keys on that
origin. Otherwise agree a separate stage HTTPS origin and a callback on the
same origin. See the [consumer registry contract](../../contracts/product-backend-api/README.md#implemented-step-10-settings-and-cutover).

### PromptTune

Use the [PromptTune stage recipe](../../architecture/prompt-optimizer-stage.md#launch-prompttune)
with a separate Compose project, its own private `.env`, PostgreSQL and
Redis. Use the reviewed local image with the base, release and stage edge
Compose files. Start PostgreSQL and Redis, run `alembic upgrade head`
including migration `010`, then start the API. Route the stage HTTPS origin
to that API and use the stage origin and test extension ID for smoke checks.
Set the following alongside the required PromptTune runtime settings:

```dotenv
PORTAL_API_URL=https://<portal-test-api-host>
PORTAL_AUTHORIZE_URL=https://<portal-test-web-host>/ru/backend/authorize
PORTAL_CALLBACK_URL=https://<prompttune-test-host>/v1/auth/callback
PORTAL_CONSUMER_ID=prompt-optimizer
PORTAL_TENANT_ID=anytoolai
PORTAL_REGION=ru
PORTAL_SERVICE_KEY=<prompttune-to-portal-key>
PORTAL_BACKEND_SERVICE_KEY=<portal-to-prompttune-key>
PORTAL_BACKEND_PERMISSIONS=manifest:read,access:invalidate
PORTAL_PAID_ACCESS_ENABLED=true
```

Use a different service key in each direction. For Chrome sign-in, include
the exact test extension origin in `ALLOWED_ORIGINS` and set
`FORWARDED_ALLOW_IPS` to the actual trusted proxy peers for PromptTune. Follow the
[PromptTune configuration reference](https://github.com/gushinets/PromptTune/blob/10ab0b63b536f1c955e1f9eeeb156238be411cd1/docs/portal-auth.md).

### LBX 043 and the Portal worker

- Configure `LBX_BASE_URL=https://043.lbxbilling.ru`, `LBX_SERVER_USERNAME`,
  `LBX_SERVER_PASSWORD`, `LBX_SELLER_ORGANIZATION_ID`, and
  `LBX_WIDGET_SIGNING_SECRET` for the chosen test merchant. The isolated
  run used seller `21`. Verify the stage merchant, Widget and test payment
  method. Use `LBX_CURRENCY=RUB` and verify its numeric `LBX_CURRENCY_ID`
  on LBX 043.
- Set `BILLING_WORKER_ENABLED=true`, `PAID_ACCESS_CLOCK_SKEW_SECONDS=5` to
  reproduce the tested configuration, `PURCHASE_TEST_TERMS_ENABLED=false`,
  and `KERNEL_MOCK_ENABLED=0` for the real-source scenario. Use the
  existing app-owned `MAPPING_OPERATOR_LOCK_FILE` in the API container.
  See the [billing runbook](../../engineering/ANY-709-billing-runbook.md#connection-and-deployment).
- Record the intended purchase parameters. Product `prompt_optimizer`,
  metric `prompt_optimizer.improvements`, unit `improvement`, tariff `33`,
  service `1`, period `1`, and commercial quantity `1`. Use the agreed
  stage allowance quantity, with `2` as the reproduced local value.
  The local LBX terms were RUB 100 for one month from activation,
  prepaid with zero connection charge; read the current terms before
  publishing.

**Verification.** Check the repository diff for secrets, generic defaults
changed by the template, and copy-paste replacement of existing registries.
With synthetic inputs, resolve the candidate Compose configuration without
printing it and verify private API/worker settings and the web callback
projection. Run `npm run docs:check` and `git diff --check`.

**Proposed commit**
`ANY-962 - Document the Prompt Optimizer staging configuration`

**AI execution prompt**

> Execute Step 1 only for ANY-962 and ANY-961 from Portal main baseline
> `6e954619` or a reviewed successor. Read the root and docs AGENTS.md,
> this plan, the Portal deployment guide and consumer contract, and the
> billing runbook. Identify the owner of the existing stage configuration;
> otherwise add the proposed opt-in template in Portal and link it from
> the existing guide. Reuse the existing settings and Compose path. Keep
> secrets out of version control and preserve existing consumers and Kernel
> products. Validate the template with synthetic input and run the listed
> document and diff checks. Diagnose and fix regressions caused by this
> step; if ownership is unresolved, flag it and continue independent work.
> Report changed files, test outcomes, limitations, and subsequent manual
> checks. This prompt does not authorize Git staging, commits, push, branch
> switches, merge, rebase, peer worktree changes, deployment or external writes.

## Step 2 — Launch the shared stage and verify ANY-961

**Start condition.** Step 1 is ready. The operator has the stage URLs,
reviewed image references, planned registry contents, secret-store
references and authorization to deploy to the selected test environment.

1. Inspect the stage's effective database, origins, existing product
   ownership and policy revision. Retain the Compose project and volumes.
   Deploy the selected PromptTune build via the
   [stage recipe](../../architecture/prompt-optimizer-stage.md#launch-prompttune)
   and verify `/readyz`. Before adding the active product to a shared
   catalog, verify the PromptTune manifest over HTTPS from the Portal
   deployment network. The authorized V1 response must enable
   `prompt_optimizer` and `prompt_optimizer.improvements` with unit
   `improvement`. If only early sign-in is ready, keep its product scope
   empty and continue offer setup when the real manifest is available.
2. Deploy Portal via the [reviewed image path](../../architecture/deployment.md#reviewed-image-installation-any-766-step-17)
   or the stage's existing equivalent. Supply the same
   `--network-overlay "$stage_network_overlay"` on every shared-edge
   update. Use the stage's approved images, protected env file, Compose
   project, and shared deployment lock:

   ```bash
   deploy_args=()
   if [[ -n "$stage_network_overlay" ]]; then
     deploy_args+=(--network-overlay "$stage_network_overlay")
   fi
   ./.venv/bin/python scripts/repo.py image-up \
     --env-file "$stage_env_file" --project "$stage_project" \
     --lock-file "$stage_deploy_lock" "${deploy_args[@]}"
   ```

3. Start standalone Caddy via the deployment guide if this stage owns
   ingress; on a shared VPS use the operator's edge. Verify
   `/api/health/ready` and `/api/health/billing` (`running`) through that
   ingress. Sign in with a verified test identity using the intended consumer
   and fixed callback. With an authorized second test consumer in the same
   tenant and region, attempt exchange of a fresh PromptTune code and its
   correct verifier before PromptTune uses it. Check refusal, then successful
   PromptTune exchange and introspection for the same user, then replay
   refusal. If no second consumer is available on stage, reuse the accepted
   local negative result and record the stage case as unrun. A successful
   stage sign-in and manifest read are enough to proceed to the purchase.
   Verify catalog
   discovery, the unique source/owner and any pre-existing catalog products.
   Send the team the authorization URL, service API URL, scope, IDs, callback
   and secret-store references when handoff is authorized.

**AI execution prompt**

> Execute Step 2 only for ANY-961 as the dependency of ANY-962. Use the
> checked stage settings from Step 1 in
> `docs/exec-plans/active/ANY-962-implementation-plan.md`, Portal main baseline `6e954619` or a
> reviewed successor and a compatible approved PromptTune test build. First
> verify URLs, data isolation, existing policies, revision and catalog
> ownership, and stage rollout authorization. Read the relevant AGENTS.md
> files, Portal deployment runbook and backend contract. Use the existing
> image deployment and approval path, then verify real HTTPS manifest,
> sign-in, scoped code exchange, rejection and retained catalog behavior
> as specified above. Diagnose failures before proceeding and repair only
> authorized, in-scope stage configuration. Report versions, evidence,
> remaining manual checks and failed or unavailable checks. This prompt
> does not authorize a rollout, state changes, external messages, Git
> staging, commits, push, branch switches, merge, rebase or peer worktree edits.

## Step 3 — Publish the offer and verify ANY-962 on the shared stage

**Start condition.** The stage passes Step 2 with the active PromptTune
product, the worker is healthy, and stage billing scope, merchant,
quantity and publication permission are established. Use the same API
container, app user and private mapping lock as the deployed service.

1. Review the current linkage with `query`, then run `dry-run`. Check
   that the intended test offer is free or already belongs to
   `prompt_optimizer` in this resolved billing scope. The CLI's
   `dry-run` verifies live sources and reports `persisted: false`;
   `query` reads current revision and `publish` enforces the owner
   and expected revision under the mapping lock. The operator can
   inspect ownership read-only via `require_offer_product_owner`
   after resolving the active connection with `resolve_connection_scope`.
   On conflict, inspect the active binding and preserve purchase history.

   ```bash
   stage_compose=(docker compose --project-name "$stage_project" --env-file "$stage_env_file"
     -f docker-compose.prod.yml)
   # Add the same network-only overlay on a shared VPS.
   # stage_compose+=(-f "$stage_network_overlay")
   stage_compose+=(-f deploy/compose.images.yml)

   portal_operator() {
     "${stage_compose[@]}" exec -T -e PYTHONPATH=apps/api api \
       python -m app.cli.commercial_mappings "$@"
   }

   portal_operator query --product-id prompt_optimizer
   offer_args=(--product-id prompt_optimizer --tariff-id 33 --tariff-service-id 1
     --period-id 1 --quantity 1 --metric-key prompt_optimizer.improvements
     --unit improvement --allowance-quantity "$stage_allowance_quantity")
   portal_operator dry-run "${offer_args[@]}"
   ```

   Set the actual quantity before dry-run, then use the same
   [operator and lock](../../engineering/ANY-709-billing-runbook.md#cli-execution-and-product-linking)
   for publication. If the current mapping already
   matches the selected terms, reuse it. Otherwise record the current product
   revision as `stage_current_revision` (`0` for a first link), publish once
   in the target DB, and read back the ID and revision:

   ```bash
   portal_operator publish "${offer_args[@]}" --expected-previous-revision "$stage_current_revision"
   portal_operator query --product-id prompt_optimizer
   ```

2. Confirm `CURRENT_OFFER` on the catalog product API. Open the product URL
   from a participant's network and verify its price, period, and improvement
   quantity in the authenticated pre-payment review. Prepare a verified
   buyer and a different verified control account with no Optimizer package.
   For both roles, confirm that the authenticated Portal and PromptTune
   sessions refer to the same `user_id` in `anytoolai/ru`.
3. With authorized test purchase and payment operations, close or return from
   the Widget before payment and confirm that the bound purchase has no
   payment or allowance. Resume the same purchase and make one test payment.
   Record zero, one, and then one posted payment of the expected amount on
   the same LBX agreement before payment, after the worker applies it, and
   after the repeated reconciliation. Confirm one matching `product_id`,
   `allowance_id`, metric, unit and quantity for the same buyer in
   `GET /api/paid-access` and PromptTune `GET /v1/paid-access`. With valid
   sessions, the unpaid buyer and control have no Portal allowance and
   PromptTune returns `403 paid_access_denied`. Wait for a new worker
   observation for the original purchase or use the
   [operator reconciliation command](../../engineering/billing-background-operations.md#privileged-purchase-operations).
   Read the allowance again and check that its ID and quantity stay fixed. See the
   [after-payment procedure](../../engineering/ANY-709-billing-runbook.md#after-test-payment).
4. The authorized stage operator sends the verified URL, `billing_offer_id`
   and current mapping revision to the extension team. Record where the link
   was delivered and that a recipient can open it.

**AI execution prompt**

> Execute Step 3 only for ANY-962, using the verified Step 2 stage from
> `docs/exec-plans/active/ANY-962-implementation-plan.md`, the
> deployed versions and the current protected operator configuration. Read
> AGENTS.md and the billing runbook, and reuse the commercial mapping CLI,
> checkout, worker and consumer-scoped snapshot. Verify target DB, billing
> scope, owner, terms and product revision before publishing. Reuse an
> identical mapping. With explicit operation authorization, confirm the
> unpaid, single-payment, separate-account and repeated-reconciliation
> cases. Record the authorized URL handoff. Diagnose refusal or uncertain
> state before retrying; do not submit a
> second payment to recover a slow verification. Record exact versions,
> offer URL and revision, observed pass/fail/blocked results and redacted
> evidence. Fix only issues caused by work authorized for this step. This
> prompt grants no Git staging, commits, push, branch switches, merge,
> rebase, peer worktree edits, offer publication, purchase, payment, or
> external communication by itself.

## Final Verification & Review

- **ANY-961:** confirm the stage record, matching HTTPS callback, unique
  owner, service key directions and permissions, scoped delegated identity and
  real manifest read. The authorized handoff includes the stage URLs,
  identifiers and secret-store references.
- **ANY-962:** confirm the real source tuple, intended monthly terms and
  allowance quantity, current mapping revision and reachable offer URL
  from the extension team's environment. Record matching paid buyer and
  empty control results, unpaid return, and stable same-cycle allowance.
- Review the config-only diff, stage isolation, preservation of active
  catalog sources and recovery behavior on refusal. Reuse existing
  consumer and deployment tests when applicable. Keep the already completed
  local evidence and the new shared-stage results independently attributable.
  Open items before rollout are the target stage endpoints and config
  location, reviewed PromptTune build, and authorized test billing inputs.
  Report the shared staging and single-payment checks only once observed.

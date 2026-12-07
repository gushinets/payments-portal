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
leaves the buyer without a grant or allowance, and the control account
stays without either. Reconciliation of the same paid cycle retains the
allowance ID and quantity.

## Baseline and scope

- [ANY-961](https://linear.app/paveldik/issue/ANY-961) owns consumer registration,
  callback, service credentials, delegated identity, and live manifest reads.
  [ANY-962](https://linear.app/paveldik/issue/ANY-962) owns the test offer,
  purchase, allowance, and offer URL handoff. See the
  [local test purchase report](https://linear.app/paveldik/issue/ANY-962/opublikovat-testovoe-predlozhenie-prompt-optimizer-i-proverit-vydachu#comment-d06e5bfd-65fc-4a64-8f51-3c0c61573105)
  for checkout results. To deploy PromptTune on the shared stage, follow
  [Launch PromptTune](../../architecture/prompt-optimizer-stage.md#launch-prompttune).
- Start from Portal ANY-947(`6e954619`), or revalidate a reviewed successor.
  The existing consumer registry, dynamic catalog, commercial mapping CLI,
  checkout, billing worker, and AccessSnapshot V3 serve this integration.
  Limit changes to a deployment template and operational instructions.
- Select a PromptTune test build containing both the
  [ANY-955 callback](https://linear.app/paveldik/issue/ANY-955) and the
  [ANY-956(#95)](https://github.com/gushinets/PromptTune/pull/95) manifest,
  snapshots, and invalidation support. Chrome’s native callback acceptance
  belongs to ANY-955. Spending an allowance and perpetual offers belong to
  ANY-957 and ANY-937, respectively.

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
  `LBX_WIDGET_SIGNING_SECRET` for the approved stage merchant. Verify the
  merchant, Widget and test payment method. Use `LBX_CURRENCY=RUB` and
  verify its numeric `LBX_CURRENCY_ID` on LBX 043.
- Set `BILLING_WORKER_ENABLED=true`, `PAID_ACCESS_CLOCK_SKEW_SECONDS=5`,
  `PURCHASE_TEST_TERMS_ENABLED=false`, and `KERNEL_MOCK_ENABLED=0` for the
  real-source scenario. Use the existing app-owned `MAPPING_OPERATOR_LOCK_FILE`
  in the API container.
  See the [billing runbook](../../engineering/ANY-709-billing-runbook.md#connection-and-deployment).
- Record the intended purchase parameters. Product `prompt_optimizer`,
  metric `prompt_optimizer.improvements`, unit `improvement`, tariff `33`,
  service `1`, period `1`, and commercial quantity `1`. The reference
  offer provides `2` improvements for RUB 100 prepaid per month from
  activation, with zero connection charge. Confirm the agreed stage
  allowance quantity and the current LBX terms before publishing.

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
2. Deploy Portal using [Launch Portal](../../architecture/prompt-optimizer-stage.md#launch-portal).
   Use the approved images, protected env file, explicit stage project,
   and shared deployment lock. Reuse the same network overlay on every
   shared-edge update.

3. Start standalone Caddy via [Launch Portal](../../architecture/prompt-optimizer-stage.md#launch-portal)
   if this stage owns ingress. On a shared VPS use the operator's edge. Verify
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

1. Use `query` to read the current product link and revision, then run
   `dry-run` to verify live sources, terms and quantities. Expect
   `persisted: false`. Set the agreed allowance quantity and follow
   [Link the test offer](../../architecture/prompt-optimizer-stage.md#link-the-test-offer)
   for query, dry-run and publication. Reuse the guarded `portal_stage`
   function with the deployed Portal project, env file and overlay.
   In a fresh shell, define that function again using the approved stage
   settings before running the operator commands. If the current mapping
   matches the selected terms, reuse it. Otherwise publish it once and
   read back the offer ID and revision.

   For a new or changed link, `publish` checks the expected product revision
   and offer ownership under the mapping locks. On
   `mapping_offer_product_conflict`, stop and inspect the existing binding.
   Preserve purchase history when resolving the conflict.

2. Confirm `CURRENT_OFFER` on the catalog product API. Open the product URL
   from a participant's network and verify its price, period, and improvement
   quantity in the authenticated pre-payment review. Prepare a verified
   buyer and a different verified control account with no Optimizer package.
   For both roles, confirm that the authenticated Portal and PromptTune
   sessions refer to the same `user_id` in `anytoolai/ru`.
3. With authorized test purchase and payment operations, close or return from
   the Widget before payment and confirm zero posted payments on the bound
   LBX agreement. With valid sessions for the unpaid buyer and the control
   account, confirm that `prompt_optimizer` is absent from both `grants`
   and `allowances` in Portal `GET /api/paid-access`. Check that their
   cabinets show no confirmed Optimizer access and PromptTune
   `GET /v1/paid-access` returns `403 paid_access_denied`.

   Resume the same purchase and make one test payment. Once the worker
   applies it, confirm that the buyer's cabinet shows the purchased
   access and limit. Compare the buyer's `product_id`, `allowance_id`,
   metric, unit and quantity between Portal `GET /api/paid-access` and
   PromptTune `GET /v1/paid-access`. Repeat the negative checks for the
   control account.

   Wait for a new worker observation for the original purchase or run
   operator reconciliation in the stage API container. Set
   `buyer_user_id` to the verified buyer's Portal user ID and
   `purchase_intent_id` to the original Portal purchase intent ID. Use
   the same guarded `portal_stage` function as for publication.

   ```bash
   portal_stage exec -T -e PYTHONPATH=apps/api api \
     python -m app.cli.billing_purchases reconcile \
     --user-id "$buyer_user_id" --purchase-id "$purchase_intent_id"
   ```

   Read the allowance again and check that its ID and quantity stay fixed.
   Record zero, one, and then one posted payment of the expected amount on
   the same LBX agreement before payment, after the worker applies it, and
   after repeat reconciliation. See the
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

On 2026-12-05, a local checkout of Portal ANY-962(`f511e16f`) and
PromptTune ANY-956(`10ab0b63`) used separate test databases and test LBX 043.
Closing the Widget before payment left the buyer without a grant or an
allowance. A single RUB 100 YooKassa test payment activated one package of
two improvements. The Portal cabinet and PromptTune showed the same
buyer's allowance, and the control account had neither a grant nor an
allowance. Repeat reconciliation preserved the allowance ID and quantity.
The LBX agreement showed zero, one, and then one posted payment. Shared
HTTPS stage acceptance and offer URL handoff are pending.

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
  consumer and deployment tests when applicable. Record tested versions and
  verification results in the PR or a separate report, identifying the
  environment for each result.

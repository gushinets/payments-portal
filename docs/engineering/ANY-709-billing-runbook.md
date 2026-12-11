# ANY-709 billing runbook

Status: current operational reference for the ANY-709 implementation.

[ADR 0005](../architecture/decisions/0005-external-billing-boundary.md) points to
accepted contracts and the exact dated C1-C4 decisions in
[ANY-504](https://linear.app/paveldik/issue/ANY-504), and owns the accepted
1 November point-resource identity decision. Implementation results,
review fixes and acceptance evidence belong to
[ANY-709](https://linear.app/paveldik/issue/ANY-709).
The [implementation plan and delivery record](../exec-plans/completed/ANY-709-implementation-plan.md)
tracks completed milestones and review dispositions, with the original proposal
linked as historical input.
This guide supplies commands and recovery procedures, not additional exceptions.

## Connection and deployment

Set `LBX_BASE_URL` to the provider HTTP(S) origin only, plus
`LBX_SERVER_USERNAME` and `LBX_SERVER_PASSWORD` in the protected environment.
Production requires HTTPS. `LBX_WIDGET_SIGNING_SECRET` is additionally required
for the Widget; `LBX_SELLER_ORGANIZATION_ID` is required for purchases. Missing
Widget/seller settings do not block source reads or product linking. All-empty
billing configuration leaves billing unavailable without breaking identity.
Invalid partial configuration produces a safe billing error, with no startup
provider call or automatic publication.

For an LBX deployment that requires an explicit payment delay on new
Portal-created customers, set `LBX_CUSTOMER_PAYMENT_DELAY_DAYS` to a
nonnegative integer. Value `0` sends zero days in the LBX customer create
request. An unset or empty value keeps the provider API default. The setting
applies only when Portal creates a customer and never updates existing cards.

Server API, Client API and SDK paths are `/api/rest/v1`, `/api/rest/v1/client`
and `/lbxwidget.js` on that same validated origin. Do not append them to the
configured origin. Never put credentials in browser settings or CLI arguments.
The normal harness forwards `.env`/process settings to Compose through protected
`.harness/runtime.env`. Matching dotenv quotes/escapes preserve literal secret
bytes; process environment wins. Invalid quoting/control characters fail safely.
Do not print `.env`, the runtime file, `docker compose config` or credentials.

Configure `LBX_CURRENCY_ID` for the supported `LBX_CURRENCY=RUB`, major units,
scale 2 contract. Numeric ID 1 is test configuration, not a universal currency
constant. Current offer selection uses the fixed `Europe/Moscow` price calendar;
there is no `LBX_BILLING_TIMEZONE` setting. Provider calendar/sentinel dates never
establish paid UTC intervals. Unsupported discounts, credit or effective-price
facts cannot be filled with guessed zero/false values.

With `BACKEND_CONSUMERS` configured, Step 11 selects each product's manifest
origin and outgoing credential from its registered backend entry. See the
[source configuration](../contracts/product-backend-api/README.md#implemented-step-11-technical-sources-and-history).
Legacy `KERNEL_BASE_URL`/`KERNEL_SERVICE_TOKEN` still serve technical reads when
the registry is empty. Step 13 invalidation delivery uses only the registered
backend origin and outgoing key, independently for each snapshot consumer.
Follow the [delivery cutover and recipient CLI](billing-background-operations.md#any-766-step-7--durable-kernel-invalidations)
before starting the updated workers.
They do not select another registered backend's manifest. Optional
`KERNEL_MOCK_ENABLED=1` with explicit matching `KERNEL_MOCK_TOKEN` and
`KERNEL_SERVICE_TOKEN` starts the development technical mock at
`http://kernel-mock:8091`; it needs no billing mounts, publisher UID or approval
files. Kernel evidence stays SIMULATED, independently of LBX CONFIGURED_SOURCE.
Ordinary HTTPS connections may be configured in production; CONFIGURED_SOURCE
is not producer conformance or launch approval. Mock mode remains development/
test only, including after changing its URL. It also keeps the registered
`platform-kernel` consumer SIMULATED; the harness mock's token must match that
entry's outgoing credential when it supplies manifest reads. ANY-711's delivered
producer/contract evidence does not approve current deployment conformance or
commercial enablement.

Test and production deployments use the same integration code with separate
DBs, origins, credentials, sellers and provider objects. Do not repoint a
populated test DB to production or copy its customer IDs. Production uses the
normal Compose file plus `docker-compose.prod.yml` and its own launch gates.

## Local purchase through paid access

Use this checklist for a manual test from registration through test payment and
confirmed access in the cabinet.

### Before startup

- Use `APP_ENV=development` or `APP_ENV=test`, an isolated Portal database, and a
  test LBX environment with an approved test payment method. Check the
  [LBX and backend settings](#connection-and-deployment). Before running a host
  migration, confirm that its effective `DATABASE_URL` targets the isolated
  database as well. A shell override can change the host migration target.
- Configure a test SMTP sink such as Mailpit. Set `SMTP_HOST` and `SMTP_PORT` to
  an address and port reachable from the running API, and set `SMTP_FROM_EMAIL`
  to a test sender. For a local sink without STARTTLS, set `SMTP_USE_TLS=false`.
  With an empty `SMTP_HOST`, registration can succeed without sending the
  verification email. Set `APP_PUBLIC_BASE_URL` to the local Portal origin the
  buyer opens so the verification link returns to that origin.
- Set `BILLING_WORKER_ENABLED=true` and explicitly set
  `PAID_ACCESS_CLOCK_SKEW_SECONDS` to a supported value from 1 to 299 seconds.
  The clock budget has no default. Leaving it empty prevents the worker from
  issuing new paid access and allowances. See the
  [worker settings](billing-background-operations.md#embedded-worker-settings-and-resource-limits).
- For a fresh isolated database, select an enabled product and a supported test
  offer. Identify the enabled metric and unit in the configured backend manifest
  and the approved test quantity for publication after startup.
- The [simulated Brief Decoder test](billing-background-operations.md#monthly-lbx-instance-start-calendar-any-864)
  requires a prepared isolated fixture with a supported monthly `instance_start`
  LBX offer already linked to `brief_decoder` without published technical terms.
  The standard `publish` command creates published terms using the configured
  source. For the prepared fixture, set `PURCHASE_TEST_TERMS_ENABLED=true`
  before starting the API. The selected backend manifest must enable
  `brief_decoder` and its `brief_decoder.test_analyses` metric with unit
  `analysis`. The [development Kernel mock](#connection-and-deployment) includes
  this metric and requires `APP_ENV=development` when run by the harness.

### After startup, before purchase

After [startup](#startup-and-restart), verify the environment, database target,
worker, and clock settings in the running API. For the Compose harness, use the
helper in the startup section. Compare the printed database host, port, and
name with the intended isolated target.

```bash
portal_compose exec -T api printenv APP_ENV BILLING_WORKER_ENABLED PAID_ACCESS_CLOCK_SKEW_SECONDS
portal_compose exec -T api python -c '
from os import environ
from sqlalchemy.engine import make_url

db = make_url(environ["DATABASE_URL"])
print(db.host, db.port, db.database)
'
```

Check `/api/health/ready` and verify that `/api/health/billing` reports `running`.
With a fresh database, [publish the product link](#cli-execution-and-product-linking)
using the selected metric, unit, and quantity. Use `--allowance-quantity 300`
for an approved 300-analysis test. With the simulated fixture, use the product-link
CLI's `query --product-id brief_decoder` to check that a current link exists and
its `document` has no `technical_offer`. Confirm the linked product shows the
expected current offer before registering the buyer.

Register the test buyer, confirm the verification email arrives in the test
mailbox, and open its link before starting the purchase. Before accepting a
metered purchase, confirm the review shows the expected metric, unit, and
quantity. The simulated Brief Decoder case should show 300 analyses with
simulated terms.

### After test payment

1. Confirm that LBX recorded the test payment on the agreement shown for the
   selected purchase and that the corresponding subscription is active and unblocked.
2. After the worker reconciles the subscription, read the
   [authenticated `GET /api/paid-access`](#authenticated-cabinet-paid-access-read)
   as the verified buyer. Confirm that `grants` includes the product and that its
   entry in `products` has `status: confirmed`. For a metered purchase, verify one
   matching allowance with the accepted metric, unit, and quantity. For the
   simulated Brief Decoder case, expect one `SIMULATED` allowance of 300 analyses.
3. Refresh paid access in the cabinet and confirm that it shows the same access
   and purchased limit. If the paid read stays empty after LBX activates the
   subscription, check the effective clock setting and worker reconciliation.

## Startup and restart

From the repository root, use the intended environment and root `.venv`:

```bash
export PATH="$PWD/.venv/bin:$PATH"
# Changes the configured application DB; check retired revisions below first:
npm run migrate:api
# Starts/reuses this worktree's containers and refreshes protected configuration:
npm run repo:up -- --reuse
# Host-process alternative, in separate terminals instead of application containers:
npm run dev:api
npm run dev:web
```

The normal harness also runs its migrate service. Application migrations do not
use pytest's disposable `_tests` database. After a code change rebuild the
application; a plain restart does not rebuild images or refresh environment.
Use `repo:up -- --reuse` after changing `.env`.

For an existing harness, this helper resolves its exact Compose project/files
and protected environment without printing them:

```bash
portal_compose() {
  .venv/bin/python - "$@" <<'PYCOMPOSE'
import os
import sys
from scripts import repo
command = [*repo.compose_command(repo.load_runtime()), *sys.argv[1:]]
os.execvpe(command[0], command, os.environ)
PYCOMPOSE
}
portal_compose restart api web
portal_compose up -d --build api web
```

### Consolidated ANY-709 migration

ANY-709 consolidated its migrations into `20261029_0003`, following
`20261001_0002`. It retains all operations from the former branch-local
`20261026_0003` / `0004` / `0005` / `20261027_0006` chain and the later
`20261028_0004` active financial recovery window, including indexes, constraints,
triggers, operation-account backfill and purchase holds. Within the consolidated
revision, upgrade preserves the old `0003` then `0004` operation order;
downgrade reverses those operations.
The consolidation preserved that baseline's schema, legal seed, historical
consent and accepted-purchase meaning. The
[current schema reference](../architecture/payment-portal-data-model.md#physical-baseline)
owns the subsequent forward chain and its current head.
The retained transitions below align old ANY-709 branch labels at `0003` before
the normal forward upgrade; they do not make `0003` the current head.

- Fresh databases and databases at `20261001_0002` use the normal migration
  command above. Conflicting old identities or held scopes abort the transaction;
  the migration never chooses, deletes or relabels those records.
- A database at `20261029_0003`, with the nullable active recovery column and
  its complete expected schema, runs normal `upgrade head` to apply all subsequent
  revisions. The paid migration refuses incompatible history without repairing it.
- A **pre-consolidation** database at `20261027_0003` may lack
  `billing_work_items.active_recovery_deadline_at`. The new distinct revision ID
  makes `upgrade head` refuse this retired label instead of silently skipping
  the missing column. Finish its
  normal upgrade to `20261028_0004` using the old checkout `afb46c5` before
  switching to this checkout. Do not stamp an unapplied column as complete.
- For an old fully applied `20261028_0004`, stop concurrent migration processes,
  retain a protected backup and compare all columns/types/defaults, constraints,
  indexes, functions and triggers with a fresh final `20261029_0003` database.
  After an exact match, use a guarded transaction that requires the single old
  `0004` version row to change only `alembic_version` to `20261029_0003`.
  Preserve/fingerprint all application rows across that label-only transition,
  then run normal `upgrade head` through the current head. Never replay the
  consolidated DDL on that database.
- A fully upgraded database at retired `20261027_0006` has the pre-window schema, but
  its old label is not in the new graph. Verify that its columns, constraints,
  indexes, functions and triggers match the pre-window `0003` in checkout
  `afb46c5`, retain a protected backup, then change only its `alembic_version` label to
  `20261027_0003` in a guarded transaction. Preserve all application rows and
  run old `upgrade head` in `afb46c5` to reach `20261028_0004`. Then perform the
  final verified label transition above. Never rerun the consolidated DDL over
  that schema.
- A database still at retired `20261026_0003`, `0004` or `0005` must first run
  the original chain to `20261027_0006` using the pre-consolidation checkout
  (`db63966`) and the same protected deployment/database configuration. Then
  follow the `0006` route above, including the old upgrade to `0004`, before the
  final label transition and switch to this checkout. Do not stamp over unapplied operations.
  This is an operator action, not an automatic compatibility rewrite.

Fresh/main databases use the ordinary migration command above. A matching
current head is a no-op. Never replay consolidated DDL over an already-upgraded
schema or stamp over missing operations. Recovery must retain matching binaries,
constraints and data; a UI failure does not authorize deleting history/holds.

## CLI execution and product linking

One CLI supplies `dry-run`, `publish` and `query`. It records the actual OS UID
as `os-euid:<uid>`; there is no actor override or UID allowlist. Authorization
uses existing shell, secret, file and database permissions.
All writing operator processes share one private local lock inode and execution
UID. Containers mount `.harness/operator` at `/run/payments-portal`; production
uses an app-owned private lock volume. A host CLI must use the corresponding
host path. Do not alternate root-created locks and an unprivileged operator.
`query` is DB-only and requires no lock/source credentials.

In the already configured host environment, provision the trusted lock directory
for that operator and set `MAPPING_OPERATOR_LOCK_FILE` to its absolute path
(e.g. `$PWD/.harness/operator/operator.lock` for the normal harness). Then:

```bash
PYTHONPATH=apps/api .venv/bin/python -m app.cli.commercial_mappings dry-run \
  --product-id proposal_ai --tariff-id 32 --tariff-service-id 1 --period-id 1 \
  --metric-key proposal_ai.generations --unit generation --allowance-quantity "$APPROVED_ALLOWANCE_QUANTITY"
PYTHONPATH=apps/api .venv/bin/python -m app.cli.commercial_mappings publish \
  --product-id proposal_ai --tariff-id 32 --tariff-service-id 1 --period-id 1 \
  --metric-key proposal_ai.generations --unit generation --allowance-quantity "$APPROVED_ALLOWANCE_QUANTITY" \
  --expected-previous-revision 0
PYTHONPATH=apps/api .venv/bin/python -m app.cli.commercial_mappings query \
  --product-id proposal_ai
```

The IDs are manual test examples, never business defaults. Period 1 is a period
ID, not association 82 or price-row 288. Quantity defaults to one commercial
service subject to source bounds; it is not a Kernel allowance. Non-unit
connection charges without proven quantity semantics remain unsupported.

ANY-766 Step 3 requires all three technical flags for `dry-run` and `publish`.
The operator supplies an owner-approved integer `APPROVED_ALLOWANCE_QUANTITY`;
there is no launch default. Zero is a finite zero allowance. Booleans, floats,
negative values and values above 2^53−1 are rejected. `--quantity` still selects
LBX commercial service quantity; it never determines the technical allowance.
The exact product/metric/unit must be enabled in its freshly read configured
source manifest (Kernel is the first source). The development Kernel mock cannot
publish configured technical terms.
Ordinary production commercial flags remain disabled until sales approval;
these examples authorize neither real associations nor enablement.

ANY-766 Step 11 metered publications use `product-link-v4` in the existing
immutable mapping table.
Its selected identity includes the fixed-per-cycle technical offer, LBX selection
and source provenance. Fresh selected-offer LBX reads, OS principal, product CAS,
history and uncertain-commit recovery remain required. Unrelated manifest/version
changes do not create a new selected identity. New buyer acceptance pins
`purchased-technical-terms:v3` inside `accepted-purchase:v4`, including explicit
source/backend owner, mapping revision/digest, account/selection, commercial
fingerprint and neutral manifest evidence.
The complete source/audit digests remain separate from `confirmation_digest()`.
Review shows quantity/unit before consent; changed selected terms require a new
review. Accepted purchases and their renewal quantities never rebind to a newer
mapping. Existing v1/v2 links and purchases, SIMULATED terms and exact historical
v2 full-digest replay remain readable without rewriting stored documents.
The [Step 11 source/history guide](../contracts/product-backend-api/README.md#implemented-step-11-technical-sources-and-history)
defines registry endpoint/credential selection, source ownership refusal and the
unchanged historical serializers. Existing v3 links, terms v2 and purchases v3
remain readable; their missing owner resolves to Kernel only in memory. Metered
publication refuses changing a retained product's source/backend owner. The
unmetered Kernel development path retains its old format. No migration is needed,
but readers predating Step 11 cannot read newly written formats even at the same
migration head; exclude those binaries from rollback/install combinations.
Legacy links without a published quantity cannot start a new production purchase;
original accepted-operation replay/recovery remains independent of new-sale terms.
ANY-766 Step 5 implements configured-source allowance derivation; Step 12 now
serves consumer-scoped V3 snapshots in place of the original V2 wire.
[Billing operations](billing-background-operations.md#any-766-step-5--production-allowances-and-snapshot-serving)
defines their provenance and serving rules.

For the configured harness, use its shared lock and current host UID:

```bash
portal_operator() {
  portal_compose exec -T --user "$(id -u):$(id -g)" -e PYTHONPATH=apps/api \
    api python -m app.cli.commercial_mappings "$@"
}
portal_operator query --product-id proposal_ai
portal_operator dry-run --product-id proposal_ai --tariff-id 32 --tariff-service-id 1 --period-id 1 \
  --metric-key proposal_ai.generations --unit generation --allowance-quantity "$APPROVED_ALLOWANCE_QUANTITY"
portal_operator publish --product-id proposal_ai --tariff-id 32 --tariff-service-id 1 --period-id 1 \
  --metric-key proposal_ai.generations --unit generation --allowance-quantity "$APPROVED_ALLOWANCE_QUANTITY" \
  --expected-previous-revision 0
```

Use the returned **product** `revision_number` for CAS, including offer retargets;
no current head means expected revision 0. `offer_revision_number` is separate
history numbering. `query --offer-id <returned-billing-offer-id> --revision
<offer_revision_number>` reads exact immutable history offline. Equal link
identities are no-ops across ordinary price changes; publication still requires
live checks. One selected offer has one current product owner; conflicting heads
refuse new admission with `mapping_offer_product_conflict`. Retarget explicitly
through normal publication; never rewrite dependent purchases/consent/history.

### Connection scope and rollout

Fresh scope depends on normalized provider origin plus deployment tenant/region,
not credentials. For a recognized legacy credential-derived head, keep its old
username for one authorized identical `publish` after the current migration.
That records proven origin on the mutable head without replacing immutable
scope/FKs; later credential rotation retains it. A lost old username without
proven origin cannot be reconstructed from its hash. Multiple proven scopes or
unproven/conflicting legacy heads require diagnosis, never guessed aliases.
Account-only opening refuses a competing reservation until legacy provenance is
bound. Customer-only proven scope also governs first product publication.

All writing API/CLI processes must use the shared origin-lock protocol before
rollout; older binaries do not participate. See the exact lock order in the
[concurrency and preparation boundary](#concurrency-and-preparation-boundary). Caller timeouts return temporary
`503 billing_busy` for customer/purchase contention, or `mapping_storage_busy`
for publication, without renewing deadlines. Exact accepted-request replay stays
local. READ COMMITTED is required; provider HTTP stays outside transactions.

Inspect retained scopes read-only before rollout:

```sql
SELECT provider_origin, count(DISTINCT external_billing_account_id) AS account_count
FROM (
    SELECT provider_origin, external_billing_account_id
    FROM commercial_product_heads WHERE provider_origin IS NOT NULL
    UNION
    SELECT provider_origin, external_billing_account_id
    FROM external_billing_customers WHERE provider_origin IS NOT NULL
) AS origin_scopes
GROUP BY provider_origin
HAVING count(DISTINCT external_billing_account_id) > 1;
```

Returned origins need evidence-based reconciliation of retained bindings and
possible-send history. This query cannot prove NULL-origin legacy membership.
The lock prevents new conflicting admissions; it does not repair old ambiguity.

## Human account-Widget checkpoint (Step 2)

Sign in with verified email and explicitly open billing in the cabinet.
Account-only `POST /api/billing/widget-bootstrap` accepts `{}` and no browser
provider IDs/flags. Registration, login and ordinary GETs create no LBX object.
The account opening needs no offer, product link, seller or subscription.
Optional first name, surname and patronymic remain independent; no fake names
or provider password repair is performed.

The shared customer ensure retains one local slot/operation/original key across
products and openings. A known receipt/canonical `user_id` uses paired point
proof with the unchanged original `outer_id`, never another CREATE. Email is
only candidate search, not ownership proof. The Portal never PATCHes that key.
The LBX point endpoint selects the requested customer; Portal does not impose a
separate equality check between the response ID and the ID in the URL. The shared
customer flow checks the decoded proof against the retained binding and original
key.

Customer decision C3 permits bounded discover/create/recover with backoff inside
a nonrenewable opening budget. A later claim requires fresh successful complete
empty discovery and completion/expiry of the previous active-send lease. Failed
reads never prove absence. This C3 retry policy applies only before the durable
deadline pause. Under the [2026-11-09 decision](../architecture/decisions/0005-external-billing-boundary.md#accepted-unknown-recovery-and-lifecycle-metadata-decisions---2026-11-09),
later explicit openings of a `paused` operation are GET-only: an empty listing
or expired send lease cannot authorize CREATE. See the
[two-hour recovery procedure](billing-background-operations.md#unknown-create-after-two-hours).
Email-uniqueness rejection makes the remainder of
that opening GET-only; authorization/permanent errors stop. **Remote duplicate
prevention depends on LBX enforcing email uniqueness across repeated/concurrent
creates.** Local fencing and an unchanged key do not prove an earlier POST had
no effect; this is not native provider idempotency or unconditional exactly-once.

Unresolved discovery ambiguity, an original-key mismatch before binding, a
conflict with the retained customer binding, Client scope mismatch or provider-ID
collision remains blocking across openings. Shorter listings cannot settle it;
merely closing a case does not clear binding
conflict. Only a separately evidenced original-key mismatch for the same proven
ID permits read-only recovery of that original ID/key pair, under the current
fence and with no other blocking cause. Legacy untyped conflicts are not guessed.
No replacement customer/key, force-bind or SQL state reset is part of recovery.
Customer sends, final Widget admission and new financial claims retain strict
locked checks; a new conflict during source I/O prevents a new financial POST.

A successful open checks Client readiness and current session/fence before
returning a fresh no-store type-7 JWT for the canonical user ID. Closing,
refreshing, switching purchase/user or logout disposes the local SDK host.
That does not revoke a copied provider token; flags are presentation, not ACLs.
See [Widget security](../SECURITY.md#account-widget-credentials-any-709-step-2).

## Customer diagnosis CLI

```bash
.venv/bin/python scripts/repo.py billing-customer diagnose --user-id <PORTAL_USER_UUID>
```

Run from this deployment's trusted shell with its normal DB/LBX configuration.
The wrapper does not start containers, migrate or edit `.env`. Inside an already
configured API container use `python -m app.cli.billing_customers diagnose
--user-id <PORTAL_USER_UUID>`. A direct host module invocation also requires
`PYTHONPATH=apps/api` and the intended `DATABASE_URL`/instance settings.

Diagnosis uses read-only local transactions, then provider GETs with
`show_passwords: false`; at most five candidates receive point reads. Output
contains safe state, candidate IDs and allowlisted HTTP/LBX response facts,
never email, outer key, tokens, arbitrary provider text or raw payloads.
Historical CREATE response facts explain an incident but do not prove absence
or authorize another CREATE. No `--apply`, supplied-customer-ID or reset exists.

Exit 0 means `binding_verified` or `not_provisioned`; the latter needs normal
explicit opening. Exit 2 covers actionable unbound, email/identity/connection
conflict, ambiguity, unknown outcome, unverified email or source failure. Inspect
the safe `diagnosis`/`next_action`, resolve its cause and rerun normal diagnosis/
opening; do not force an identity. Exit 1 is configuration, user-scope or DB error.
Client readiness/Widget rendering is not verified by this command.

## Purchase API and financial recovery (Step 3)

Use the session of the purchase owner with a verified email for these requests.

1. `POST /api/purchases/review` with `{"product_id":"<enabled product>"}`
   returns the exact decimal terms, the values needed to confirm them, and
   the legal document versions and text hashes. It creates no consent or provider object.
2. Send `POST /api/purchase-intents` with a stable `Idempotency-Key`. Copy
   `product_id`, `revision_id`, `expected_fingerprint` and
   `expected_technical_terms_digest` from the review. If the technical digest
   is null, send null or omit the field. A missing non-null digest returns
   `409 terms_changed` when a new confirmation reaches the terms check.
   After the buyer accepts all required documents, include each
   `document_version_id` and `acceptance_text_hash` in `documents`.
   The Portal rereads the sources and atomically records acceptance and one
   user/product hold. Do not submit provider IDs, money or permission flags.
   After a lost reply, retry with the same key and confirmation data. A matching
   retry returns the original purchase. Changing the confirmation data for a key
   that already has a purchase, including omitting its original digest, returns
   `409 purchase_idempotency_conflict`. The existing hold still applies to a new
   key. `terms_changed` requires fresh review and explicit consent.
3. Explicit `POST /api/purchase-intents/<id>/advance` ensures the shared customer,
   dedicated non-offer agreement for the configured seller, and selected
   tariff/period/service/quantity. It requests balance-gated activation, omitting
   manual/demo activation and subscription start dates. Original accepted terms
   and customer-wide same-tariff inventory are checked before **each** new
   financial send, including subscription continuation after proven no-send.
   Incomplete inventory stays pending. A competitor blocks unsent admission while
   preserving PENDING/PROVEN_NOT_SENT evidence and explicit continuation after
   correction; it never manufactures a permanent financial review before send.
   Another permanently bound Portal purchase remains its own product even during
   review; its leased reconciliation handles its own commercial conflict.
   If its subscription send is still unresolved, the new purchase waits with its
   existing hold and no financial send. Resume it after the original purchase
   completes. An ambiguous candidate or failed owner/seller/terms proof cannot
   authorize a send. Possible-send and canonical inventory conflicts require the
   audited original operator path after correction.
   Its local snapshot uses the existing bounded user-row lock shared by purchase
   transitions; provider HTTP runs after that transaction closes.
   The number of other held Portal purchases is not a separate admission quota.
4. `GET /api/purchase-intents/current?product_id=<product>` returns the purchase
   currently holding the product scope, or `purchase: null`. After a lost
   confirmation reply, a null result leaves the outcome unknown.
   `GET /api/purchase-intents/<id>` reads the owned purchase by ID, including
   its saved outcome after release. Authenticated `GET /api/purchase-intents`
   lists held purchases with UUID cursor pagination (default 50, maximum 100).
   All three routes read saved Portal records.
5. `POST /api/billing/widget-bootstrap` with `{"purchase_intent_id":"<id>"}`
   requires fresh original customer/agreement/seller and effective subscription
   proof. The payment response identifies the proven agreement and seller and
   enables only the payment action. To open the account view, send the JSON
   body `{}`. The Widget covers the whole customer account. The buyer selects
   the agreement identified by the Portal.

The backend owns Widget presentation, payment target and action flags. The
frontend consumes that successful typed response without rechecking those
business decisions. URL/HTML safety, iframe message source/origin and stale
session checks retain their separate browser responsibilities.

Point proof uses canonical subscription/agreement/customer IDs, accepted seller,
tariff/period, fixed-service effective price and quantity/total. Today's catalog
price, price-row/association IDs and mutable subscription `outer_id` are not
subscription authority. Waiting NULL/1970/3000 calendar values are not paid dates.
A nonzero connection charge without explicit effective readback stays pending.
A newly linked subscription has zero positive trust: a proved source negative
is `blocked`, otherwise financial status is `unverified`. Preparation creates no
access primary, grant, allowance or Kernel call. ANY-765 derives paid access
separately through shared authoritative reconciliation and complete inventory.

### Recovery and safe continuation

```bash
.venv/bin/python scripts/repo.py billing-purchase inspect --user-id <portal-user-uuid> --purchase-id <purchase-intent-uuid>
.venv/bin/python scripts/repo.py billing-purchase recover --user-id <portal-user-uuid> --purchase-id <purchase-intent-uuid>
```

`inspect` is local/read-only. `recover` reads LBX with GET requests and writes
fenced, point-proven bindings and review state in Portal. It preserves the
purchase hold.
First financial sends and Widget credentials require their respective explicit
foreground actions. If another caller binds the subscription during recovery,
the losing attempt uses ordinary subscription reconciliation. That path records
observations and can update the paid-access projection under the standard
source-proof and admission rules. Use request IDs and safe stored HTTP/LBX facts.
Do not publish raw responses or credentials.

The possible-send claim commits the immutable request and key, the send fence,
the original two-hour deadline and coalesced work before the financial POST.
An uncertain agreement CREATE and explicit recovery use GET only. Under
[ADR 0005's ANY-821 decision](../architecture/decisions/0005-external-billing-boundary.md#any-821-subscription-create-recovery-after-timeout-or-connection-loss---2026-12-10),
the automatic worker may repeat `POST /subscriptions` after a recorded timeout
or connection loss for the latest possibly dispatched attempt. It makes two
fresh `GET /subscriptions` searches. The first uses `user_id`, `agreement_id`
and the original `outer_id`. The second uses only `user_id` and `agreement_id`,
so a subscription on the dedicated agreement can be found even if its
`outer_id` differs. Both searches must complete successfully and return no
candidates for the worker to repeat the frozen request. Before sending, the
worker rechecks the held purchase, current LBX terms and inventory, then sends
once under its current lease and a new send fence. The searches and the repeat
omit the start date.
Each further qualifying interruption requires fresh searches in the same active
window. An ambiguous result follows the existing review path. An incomplete
read or an unrecorded send outcome leaves recovery pending.

Advance, worker and operator share the original-operation binder in
`composition/purchase_recovery.py`. First binding requires the saved command,
possible-send history, dedicated agreement, and fresh ownership and applicable
effective-term proof. The purchase stays held while the outcome is unknown.
At expiry, automatic recovery pauses and a Sentry alert provides the local
`inspect-operation` command. Its output gives the purchase's `inspect` and
`recover` commands. Fresh point proof can resolve a deadline-only review.
Known conflicts require the audited resolution path.
The operator collects each required point once and reuses the normalized proof
for the existing authorization/bind/audit transaction.

A proved original ended subscription or closed agreement remains recoverable.
First binding records the immutable relationship and known negative in the same
transaction, with no positive trust or payment admission. A closed agreement is
retained as `prepared-agreement:v1` product-scoped evidence; both advance and the
financial claim reject a new subscription send for that historical closure.
A legitimate waiting subscription needs no fictitious paid cycle dates to prove
its original creation. The recovery pass skips operations already bound when it
reads them, including those placed in review. See the
[recovery guide](billing-background-operations.md#enrollment-cadence-and-recovery)
for concurrent binding and audited resolution.

After completed typed `LbxCreateNotSent` evidence for the original send, a later
explicit advance can send the same operation and request with a fresh fence and
its own fixed two-hour window. Portal stores the current window on
`billing_work_items.active_recovery_deadline_at`. Legacy NULL deadlines use the
original deadline. Reads, scheduling and automatic subscription repeats keep
the existing deadline. Proven non-dispatch of an automatic repeat leaves the
preceding possible send and its uncertainty intact. Caller cancellation leaves
the lease and existing evidence intact. Keep a compatible binary while a
continuation send remains unresolved.

A temporary/incomplete payment recheck refuses that credential while retaining
linked preparation for later fresh proof. Known owner/seller/term conflicts stay
in review. Manage uses original accepted history, independently of current link/
price. Linked unpaid purchases hold scope without TTL. Automatic release occurs
only for changed accepted terms while **all** financial operations are provably
unsent under send-claim locks. For a financially interrupted held purchase or a
held linked purchase with two terminal originals, use the audited procedure below.

Final payment admission rechecks session, ownership, operation fences and the
canonical subscription under the same locks. An ENDED fact committed after
source readback refuses payment opening; a healthy reread or financial block
alone does not invalidate fresh payment proof. Account-only viewing remains
independent of purchase lifecycle.

#### Resolve a held purchase or close a late-object case (ANY-821)

Before closing ingress or stopping workers, verify that the target for
`resolve-purchase` or `close-late-case` is nonproduction PostgreSQL with
`READ COMMITTED` isolation. Both maintenance commands refuse `APP_ENV=production`.

1. Use `inspect` above for the owned purchase UUID. When applicable, attempt
   `recover` first. A uniquely proven payable original can continue on its
   accepted terms. Recovery can also bind the closed original agreement as
   history while leaving the purchase held. If an already bound agreement is
   later found closed during the first subscription preflight, Portal retains
   `purchase_agreement_closed_before_subscription` in the subscription
   operation's inspection evidence and stops before CREATE. A subsequent fresh open
   read can still allow normal preparation in that second scenario. Either
   interruption can qualify for local resolution with fresh terminal proof
   for the agreement and durable proof that the subscription was never sent.
   The same proof pair can resolve an `accepted_terms_changed_after_preparation`
   review when the original agreement is bound and the subscription was never sent.

   After an audited resolution, a historical object can still affect a
   replacement purchase for the same product.

   - If either customer LIST reports a known historical subscription as
     non-ended (including waiting), inventory keeps its ID for an exact GET
     even if later LISTs omit it. While the check is pending, the replacement
     can report `purchase_inventory_incomplete` with an empty `late_cases` list
     in `inspect`. Let the `customer_inventory` worker retry. For objects in
     the terminal audit or late-case history, the operator can also run
     `billing-purchase recover` with the original resolved purchase ID. After
     the original agreement GET, `recover` allows at most 20 additional point
     reads, counting both subscription IDs and alternate agreement IDs. If the
     history exceeds this limit, it returns `purchase_inventory_incomplete`
     before any subscription GET. Let `customer_inventory` handle further
     rechecks in that case. If LBX times out on an exact subscription GET while
     the scan budget remains, `recover` exits with `purchase_inventory_incomplete`
     and lists the incomplete checks in `detail.incomplete_subscription_ids`.
     Any cases recorded during the run
     stay saved. A GET that verifies this subscription is `ENDED` on the original
     agreement for the original customer clears pending observations accepted
     before it began.
   - A new subscription first listed on a retired agreement in the repeat LIST
     also qualifies for a bounded exact GET. If the relationship is still
     unproven, the affected product's inventory can be incomplete with no open
     case or saved subscription recheck. Let `customer_inventory` retry discovery.
   - If a saved LIST hint points to a different agreement than the exact
     subscription GET, inventory checks the actual agreement. An unknown
     subscription status on another historical agreement keeps the check pending
     even if later LISTs omit the subscription. `inspect` can still show an
     empty `late_cases` list. Let `customer_inventory` retry the saved check.
     If the exact point proves that the subscription is live, inventory records
     the case against its actual historical agreement before clearing the hint.
   - If an exact GET proves a late object is live, `inspect` lists the open
     case in `late_cases` for the affected product, including a case owned by an
     earlier purchase. A later `ENDED` GET leaves an open case in place. Use
     `close-late-case` with the case's own `evidence.scope.purchase_id` and
     the applicable maintenance evidence below. A case marked
     `agreement_number_match_only` records a match on mutable agreement
     details. Inventory still checks the subscription against its current tariff.

2. Close ingress for affected work, disable automatic restarts and schedules,
   and stop every API/embedded-worker replica and any standalone worker that can
   write the affected customer's state. Drain in-flight advance, recovery,
   inventory, reconciliation and Widget activation. Stop one-off recover,
   reconcile, source and review commands for that customer. Keep PostgreSQL
   running. Inspect again. Review the exact hold, operation states/fences, work
   states and lease expiry, the subscription lease, and the case if applicable.
   Include running work or leases on shared customer work and other purchases
   of that customer. Wait for a clean drain. Each command independently checks
   the locks, work and leases using DB time and refuses busy or stale state.
   After a worker crash, a row can stay `running` after its lease expires.
   Both commands return `purchase_resolution_busy` while relevant work stays in
   that state. Use normal worker recovery outside the maintenance window to
   reclaim and settle the work. Then repeat the drain and collect fresh proof
   and the current digest for a new maintenance attempt.
3. Record the maintenance drain cutoff. When either command needs terminal
   proof, collect the exact authoritative point GET and fresh written LBX
   confirmation outside the CLI, after the drain. Require irreversible closure
   for an agreement and definitive termination with no future reactivation or
   billing for a subscription. Record both timestamps with offsets and a stable
   confirmation reference. A scheduled close date, an `ENDED` value alone,
   a 404, list omission or an expired deadline cannot establish terminal proof.

   - For `resolve-purchase`, check `terminal_resolution.operations` and
     `terminal_resolution.subscription` in `inspect`. Use `not_sent` only with
     durable evidence that the request was never dispatched or that transport
   definitively proved no send for the original operation. A successful empty
   worker lookup permits a qualifying subscription repeat within its active
   window. An empty lookup or a proven unsent repeat leaves the original
   uncertainty intact for maintenance. A saved binding, receipt, point history or
     linked subscription rules out `not_sent`. This includes a non-ended
     subscription verified on the dedicated agreement at the accepted terms
     before the first subscription CREATE. The retained point continues to
     block CREATE after a list omission, and the CLI refuses `not_sent` with
     `purchase_resolution_not_sent_unproven`. For `external_terminal`, prove
     the original object against its frozen CREATE request and retained
     identities. With neither a saved binding nor a receipt, include bounded
     unique-original discovery. For a subscription, prove the dedicated
     agreement and accepted effective terms. Keep the hold if Portal retained
     a pre-send subscription point and has no frozen subscription request, or
     if either operation lacks definitive proof. Terminal confirmation must
     postdate any retained open or live point for that object.
   - For terminal proof in `close-late-case`, use the exact case scope,
     object ID and provider customer ID. For an agreement, verify the original
     seller, agreement number, creation date and non-offer status, and include
     its effective closure date. For a subscription, verify the exact
     relationship to the agreement in the case and include its `ENDED` lifecycle.
     The saved case supplies the object identity for this proof. Both evidence
     timestamps must be newer than the newest retained live point.
   - Fresh exact GETs can disprove a match when the case's agreement ID differs
     from the agreement ID in the terminal audit. For a subscription case,
     also compare the case's subscription ID with the subscription ID in that
     audit, if present. Use terminal proof for a subscription identified in the
     terminal audit, even if the agreement changed and the case is marked
     `agreement_number_match_only`.
     For disproof, verify that the original audited agreement is still closed.
     For an agreement case, read the agreement by the ID in the case.
     For a subscription case, read the exact subscription first and then the
     agreement it currently references. The observed agreement must have a
     different ID from the original, belong to the same customer and seller,
     and differ from the original frozen number or creation date. All reads
     follow drain and the newest retained live point. The command audits the
     disproof and clears that case. The observed agreement and subscription
     retain their ordinary inventory status.

   Both local commands compare the agreement's date-only `close_date` with
   the point read's date in the Portal RU billing calendar (`Europe/Moscow`).
   For terminal proof, the date check supplements the required written
   confirmation of irreversible closure.
   Confirm the calendar used by LBX for `close_date` as part of production
   evidence approval.
4. Build a private JSON file of at most 24 KiB using the
   [purchase](../../apps/api/app/domains/billing/purchase_resolution_contracts.py)
   or [late-case](../../apps/api/app/domains/billing/late_object_contracts.py)
   evidence contract. For `any821-purchase-evidence:v1`, supply the exact
   account/customer/user/product/purchase scope, `drained_at` and both original
   operation IDs/kinds. Two `not_sent` outcomes also require a recorded
   preparation incident. Use
   `any821-late-object-evidence:v1` for terminal proof. Use
   `any821-late-object-disproof-evidence:v1` for an exact case disproof. Supply
   its `scope`, `case_id`, `drained_at`, and normalized `original_agreement`
   and `observed_agreement` points with their actual read times. Include the
   original agreement's effective `close_date` and, for a subscription case,
   the exact `subscription` relationship and read time.
   Keep raw provider bodies, correspondence and credentials in their private
   source systems. Use only sanitized references in the file and CLI flags.
   Read the fresh `terminal_resolution.expected_digest` or matching
   `late_cases[].expected_case_digest` from local inspect while still quiesced.
   When `late_cases_truncated` is true, close the visible cases and inspect
   again for the remaining cases. Inspect shows the oldest 100 open cases first.
5. Run the appropriate local command and stay quiesced through commit.

   ```bash
   .venv/bin/python scripts/repo.py billing-purchase resolve-purchase \
     --user-id "$USER_ID" --purchase-id "$PURCHASE_ID" \
     --expected-digest "$EXPECTED_DIGEST" --evidence-file "$EVIDENCE_FILE" \
     --reason "$REASON" --reference "$REFERENCE"

   .venv/bin/python scripts/repo.py billing-purchase close-late-case \
     --user-id "$USER_ID" --purchase-id "$ORIGINAL_PURCHASE_ID" --case-id "$CASE_ID" \
     --expected-case-digest "$EXPECTED_CASE_DIGEST" --evidence-file "$EVIDENCE_FILE" \
     --reason "$REASON" --reference "$REFERENCE"
   ```

   Use the compatible API image and the same database, contour, billing-account
   settings and trusted OS operator as the inspected target. For a stopped
   nonproduction harness stack, use the [`portal_compose` helper](#startup-and-restart)
   to select its Compose project, files and environment. For other Compose
   stacks, use the equivalent `docker compose` prefix for the inspected target.
   The one-off commands below inherit the API service user. The local harness
   uses the `development` image, which defaults to root (UID 0). The
   `production` image defaults to the non-root `app` user. If Compose overrides
   the user, use the service's effective UID. Set `EVIDENCE_FILE` to an absolute
   path on the Docker host. Keep the file private, grant the effective UID read
   access and mount the file read-only.

   ```bash
   portal_compose run --rm --no-deps -T -e PYTHONPATH=/app/apps/api \
     -v "$EVIDENCE_FILE:/run/any821-evidence.json:ro" \
     --entrypoint python api -m app.cli.billing_purchases resolve-purchase \
     --user-id "$USER_ID" --purchase-id "$PURCHASE_ID" \
     --expected-digest "$EXPECTED_DIGEST" --evidence-file /run/any821-evidence.json \
     --reason "$REASON" --reference "$REFERENCE"
   ```

   To close a late-object case, use the original purchase ID and case digest.

   ```bash
   portal_compose run --rm --no-deps -T -e PYTHONPATH=/app/apps/api \
     -v "$EVIDENCE_FILE:/run/any821-evidence.json:ro" \
     --entrypoint python api -m app.cli.billing_purchases close-late-case \
     --user-id "$USER_ID" --purchase-id "$ORIGINAL_PURCHASE_ID" --case-id "$CASE_ID" \
     --expected-case-digest "$EXPECTED_CASE_DIGEST" --evidence-file /run/any821-evidence.json \
     --reason "$REASON" --reference "$REFERENCE"
   ```

   The one-off process leaves regular producers stopped.
   Both maintenance writers use PostgreSQL only. If the CLI exits without a
   trustworthy outcome, replay the same normalized command and evidence under
   the same effective UID. The CLI records the OS principal as `os-euid:<uid>`.
   A committed command returns the saved result on replay, even after restart.
   For a busy or stale refusal, check the drain and collect fresh proof and
   digest before attempting a changed command.
6. Inspect the saved result and exact hold or case. Purchase resolution retires
   the purchase's own primary, reduces access and queues any resulting
   invalidation in the same transaction. A terminal closure records its audit
   and keeps retired IDs unavailable. A disproof records its own audit and
   clears only the scoped case. Ordinary inventory and existing ID guards apply
   to the observed objects after disproof. Restart compatible processes and verify
   readiness, affected access/revision and invalidation delivery. Reopen the
   saved buyer URL to check its outcome. A replacement needs current terms, new
   consent and independent financial IDs. Ordinary inventory selects a primary
   and grants access only after the replacement independently qualifies.

Simulated provider confirmation is for isolated local tests. Future production
enablement requires accepted terminal evidence for both object kinds and
separate authorization and acceptance under [ANY-767](https://linear.app/paveldik/issue/ANY-767)
and [ANY-504](https://linear.app/paveldik/issue/ANY-504). Retain the hold or case
if definitive proof is unavailable.

## Browser operation and diagnostics

Following the payment link on a prepared product in the same tab opens the
localized cabinet (for example, `/ru/account?purchase=<id>#billing`). On that
visit, the cabinet verifies the purchase, scrolls to billing and uses the click
once to open its Widget. When the verified agreement and seller arrive, the
cabinet brings them into view below the sticky navigation. The click expires
after 30 seconds and is bound to the current session.
Opening the link in a new tab, visiting the URL directly, reloading or
returning through browser history requires a fresh click in the cabinet to
open the Widget. On reload, the cabinet reads
`purchase` from the URL. A held review offers explicit recovery for that ID.
A released purchase displays its saved outcome and product link and is absent
from the held selector. The saved URL continues to show that outcome even
after a same-product replacement. A manual selection lasts only for the current visit.
Without a purchase ID, the cabinet preselects the sole purchase in a complete
list. With several purchases, the buyer chooses one for payment. To open the
account view, choose **View account without selecting a purchase** in the
purchase selector, then open billing. The account view is also available when
the user has no purchases.

Refresh billing disposes the old host and opens a fresh Widget in the current
mode. For payment, it rechecks the same purchase and the buyer may need to
select the intended agreement again. In account view, it opens an account-only
Widget without selecting a purchase.
Refreshing creates no subscription or payment. The Portal never reloads
the Widget on a timer. The SDK has no supported payment-completed callback.

Live catalog/review/confirm/advance/bootstrap requests have a 130-second browser
deadline covering body consumption. Identity and local purchase GETs use five
seconds. A lost confirm/advance reply, a generic `internal_server_error`, or
a 5xx response without an API error code triggers a local status read. The
open review form keeps the original confirmation key and submitted terms in
memory for an explicit retry. After a reload, the product page looks up the
saved purchase by product and shows its recorded acceptance if found.
An `advance` response with `preflight_deadline_exceeded` also triggers a saved
status read because the operation may already be durable. If advance is still
waiting for its reply after five seconds, the product page checks saved status
for the same purchase.
A held, linked result makes the payment action available while that reply is
pending. A confirmed release shows the saved outcome and lets the buyer
review the current terms if the product still has an available offer.
If release commits between the purchase and hold reads, the response can pair
an earlier state with `scope_held: false`. The product page confirms release only
when that flag is false and the state is `failed_before_external_effect`,
`resolved_no_external_effect`, or `resolved_external_terminal`. A mixed response
from `advance` or a status read leaves the previous status in place so polling
can continue for a pending purchase.

After a lost advance reply, a saved `preparing` state keeps the unknown-outcome
warning and its request ID visible. That state covers both a possible send and
a recovered agreement that is ready for explicit continuation. The buyer can
check status or continue the same purchase while preparation is unresolved.

A purchase whose open agreement was bound before the update may still be in
`awaiting_external_result`. The product page shows **Your purchase has been
saved.** and offers **Continue**. This action runs `advance` on the original
purchase and rechecks subscription admission using the saved agreement binding.

With the tab visible, the product page polls a held purchase in `created`,
`preparing` or `awaiting_external_result`. After an uncertain confirmation it
can poll for the current purchase by product. The cabinet polls only the
selected purchase in those states. If overlapping list and point reads disagree,
the cabinet starts a fresh point read before offering payment. Routine polling
starts after two seconds, then waits five and ten seconds between reads for up
to two minutes. In `awaiting_external_result`, polling continues on a
one-minute interval for up to two hours and two minutes from the start of that
polling window. At the limit, the UI directs the buyer to the manual status check
on the product page. Status reads use saved Portal records. Provider proof is
collected by the purchase, Widget and recovery flows.

A purchase status read returning 401, 403 or 404 stops polling and shows the
corresponding sign-in, verification or purchase-unavailable message. The cabinet
closes the Widget and discards any pending opening when the selected purchase
returns 401 or 403. An explicit `401 billing_session_required` for the current
session also closes checkout or cancels a pending opening when a purchase
status read or Widget bootstrap began before the buyer changed the selected
purchase. The cabinet closes checkout when a purchase list, paid access
or usage read for the current session returns 401 `billing_session_required` or
403 `billing_email_verification_required`. When a purchase read confirms that
the selected purchase is unavailable for payment, the cabinet closes its
payment Widget or cancels its opening. Temporary read failures leave the open
Widget in place. When an update removes or disables the focused control and
focus falls back to the document, the cabinet moves it to Retry after a session
refusal, to the product link after a confirmed release, to the payment action
when it becomes available, or to the purchase selector otherwise.
Retry reloads the cabinet and checks the session before offering billing again.
A manual status check on the product page can restore continuation once the
purchase is readable.

ANY-715 now supplies persisted observation/reconciliation facts and operator
diagnostics; it does not add a new public billing-status UI contract. See the
[billing operations guide](billing-background-operations.md).

For payment, the Portal shows the proven agreement and seller while the
isolated host waits up to 20 seconds for `lbx-widget` READY from the exact
nested window at the configured provider origin.
Failure removes the host and shows its safe request ID; successful READY stops
the loading timer. Correlate `billing_widget_load_failed` with server bootstrap
logs. Never weaken CSP/sandbox or infer payment/access from READY/browser return.

For DB inspection use the intended contour's read-only SQL session. Example:

```sql
SELECT customer_id, external_billing_account_id, provider_origin,
       provider_customer_id, binding_state
FROM external_billing_customers ORDER BY created_at;
SELECT p.purchase_intent_id, p.product_id, p.state, p.mapping_revision_id,
       (h.purchase_intent_id IS NOT NULL) AS held
FROM purchase_intents p
LEFT JOIN billing_purchase_scope_holds h ON h.purchase_intent_id = p.purchase_intent_id;
SELECT o.create_operation_id, o.operation_kind, o.operation_state,
       o.bound_external_object_id, o.send_fence,
       o.unknown_since, o.unknown_recovery_deadline_at,
       COALESCE(w.active_recovery_deadline_at, o.unknown_recovery_deadline_at) AS active_deadline
FROM external_create_operations o
LEFT JOIN billing_work_items w ON w.scope_reference = o.create_operation_id::text
  AND w.work_kind = 'external_create_recovery';
SELECT reason_code, scope_reference, case_state FROM manual_review_cases;
```

Inspect selected mapping/history with operator `query`. Customer-only opening
has no artificial purchase; confirmation owns one hold/consent; preparation owns
one dedicated agreement/subscription. Repeated opens/advance/Manage must retain
these identities. Never delete/relabel holds, receipts, reviews or accepted pins
to recover a UI or provider failure.

## Concurrency and preparation boundary

Purchase and background recovery share the same ownership and send-authority
transitions. Reuse these owners when changing either path:

- New customer reservation, purchase acceptance and origin-backed publication
  share the tenant/region/normalized-origin transaction advisory lock.
  Applicable order: user -> origin -> resolved-account product -> offer/head/
  legal/customer rows. Purchase acceptance takes origin **before** product;
  publication resolves scope under origin. See
  [purchase admission](../../apps/api/app/domains/purchases/admission.py),
  [customer scope](../../apps/api/app/domains/billing/customer_scope.py) and
  [link publication](../../apps/api/app/domains/catalog/link_publication.py).
- New financial claims use user -> owned purchase/hold -> financial operations
  ordered by kind -> customer -> customer-create operation, then apply strict
  current customer review checks before possible-send commit. A conflict during
  inventory/source I/O prevents a new claim. Customer-only writers never wait on
  purchase/user locks after acquiring customer rows. See
  [financial claims](../../apps/api/app/domains/purchases/financial.py) and
  [customer policies](../../apps/api/app/domains/billing/customer_reviews.py).
  Result/recovery transactions keep their existing owner functions/fences;
  provider HTTP never holds those transactions or shares a Session across threads.
- Canonical `ExternalCreateOperationState` includes `pending`, `possible_send`,
  `unknown`, `proven_not_sent`, `bound`, `manual_review`. Identity is permanent
  per customer or financial intent/kind. Scope hold is `(user_id, product_id)`.
  Keep original-key cause evidence, narrow read recovery, strict final/send
  admission, all distinct review causes and immutable accepted history together.
- Explicit customer and financial recovery use GET only. Customer escalation
  retains `escalate_overdue_customers`. Financial escalation
  uses durable `external_create_deadline` claim/apply through
  `domains/billing/background_recovery.py`; the unused financial scanner/query
  are removed. Reuse coalesced `external_create_recovery` work and active
  deadlines. The embedded worker keeps separate normal and urgent capacity
  and owns the scoped subscription-repeat path. See
  [background operations](billing-background-operations.md#enrollment-cadence-and-recovery).
- `prepared-subscription:v1` observations are `preparation_only` /
  `not_paid_verified` or `source_negative`, with `paid_verified=false`; no
  positive trust is extended. They contain redacted original-proof evidence.
  First-binding persistence cannot rewrite an existing canonical subscription.
  Shared claimed reconciliation owns ongoing lifecycle and trust. Payment
  Widget, already-bound advance, worker and operator reconciliation acquire the
  subscription lease before point reads and apply through the same fenced
  transaction. Repeated opens do not rebind financial operations or append
  preparation observations. ANY-765 adds committed paid state and authenticated
  cabinet reads. ANY-766 now implements consumer-scoped snapshot V3, durable
  policy/access floors and Kernel invalidation delivery;
  cabinet usage is implemented separately in Step 15. Preparation grants no paid access.
- Payment presentation requires a committed complete identity/commercial match,
  supported nonterminal lifecycle and final local session/customer/purchase
  admission after Client readiness. Waiting/unpaid and financially blocked
  subscriptions can be payable. Missing paid-cycle calendar dates do not block
  payment when identity, material terms and nonterminal lifecycle are proven;
  they still prevent positive trust renewal. Unknown agreement closure remains
  non-payable even when its subscription's block is proven. Incomplete identity/commercial or
  terminal proof cannot return payment credentials; account-only Widget remains independent. Lease contention
  returns retryable `purchase_pending`, without unclaimed source reads.
- Bound HTTP reconciliation keeps the source budget separate from short DB
  apply, preserving a timely negative when later policy I/O expires. Every
  source call and final credential admission still check the absolute deadline.
  HTTP/operator reads coalesce follow-up work without finishing another queue
  owner's claim; inventory-origin observations cannot finish a customer job.
- Customer identity conflicts atomically restrict all linked subscriptions;
  financial-operation conflicts restrict only their purchase. Both invalidate
  in-flight reconciliation leases without rewriting source timestamps/history,
  so restoration cannot make an earlier ACTIVE proof valid again.

## Authenticated cabinet paid-access read

`GET /api/paid-access` requires the current deployment's active authenticated
session and verified email. It reads only local PostgreSQL state, without LBX,
Kernel, Widget bootstrap or source-admission resources. Both success and refusal
responses use `Cache-Control: no-store`. Identity may update session last-seen;
the paid read does not write billing state, renew trust or repair deadlines.

The API lifespan reserves two PostgreSQL connections (no overflow) and two
framework worker slots for this read, independently of new-purchase and source
work. Up to eight further reads may wait; excess requests receive retryable
`503 paid_access_busy`. PostgreSQL lock/statement waits are bounded at 2/10
seconds and also return `paid_access_busy`; other DB failures retain the ordinary
failure boundary. Include these two connections per API process in deployment connection
budgets. Cancelled HTTP waiters retain their DB task/slot until completion;
shutdown drains those tasks before disposing the pool and reports incomplete
cleanup rather than closing underneath a running read.

The shared user lock keeps the committed revision, complete grants/allowances,
provenance and deadline consistent with concurrent writers. An unprocessed
effective deadline at or before the sampled database time returns `503` with
`paid_access_deadline_pending`; it never filters expired tuples under an unchanged
revision. The existing local worker must commit the reduction before reads resume.

The cabinet reads this endpoint independently of held-purchase listing and
billing Widget availability. It refreshes on explicit request, when the buyer
presses the Widget's Close button, after visibility returns, every 30 seconds
while visible, and when the visible cabinet regains focus. The same local
refresh handles returns from a separate payment window and preserves the
current Widget session. Session changes or unmounts discard late responses and
stop polling. The displayed result expires conservatively using server
duration and the browser's monotonic clock.

For a linked purchase eligible for first activation, the product's optional
`activation_check` field reports `checking` during the saved window, including
the closing read, and while the accelerated reconciliation or the specific
first-primary inventory attempt linked to the window holds a live claim. A
queued stage can keep the status at `checking` for up to 60 seconds from the
reconciliation handoff or inventory enqueue. When none of these conditions
applies, the field reports `unconfirmed` while the purchase remains eligible
and access is still pending. A worker can still pick up the queued stage after
its display period, and a late first claim of the linked stage can restore
`checking`.

The first reconciliation claim for the Widget signal can show `checking` after
the preceding ordinary claim's lease expires. Reclaiming the Widget-triggered
reconciliation in the same generation after its own lease expires keeps
`unconfirmed` through the retry and any first-primary selection it queues.
Ordinary inventory also keeps that status when reclaimed after the linked
attempt's lease expires or first picked up at or after the saved deadline plus
the five-second closing grace. Without a saved window, fresh matching
reconciliation evidence of a waiting subscription also yields `unconfirmed`.
A window completed as `purchase_ineligible` yields `null`. When regular
reconciliation confirms the normalized `inactive` reason, the field also
becomes `null`, even if the Widget previously signaled activation. Committed
entries in `grants` determine the cabinet's paid access.

Per-product confirmed access, fresh authoritative absence and unavailable evidence
remain distinct. Implicit revision zero with no product evidence is confirmed
empty; unavailable reads are never presented as empty. Product evidence is bounded
to 100 entries with `evidence_complete=false` when truncated; committed grants and
allowances are not truncated. Technical terms retain their `SIMULATED` or
`CONFIGURED_SOURCE` provenance; legacy purchases without terms stay unknown.
This endpoint does not return actual usage or remaining quota; the cabinet reads
those separately through `GET /api/paid-usage`, as described in the
[usage guide](../contracts/product-backend-api/README.md#implemented-step-15-cabinet-usage).
Production cannot derive simulated metering; this local read does not implement
Kernel enforcement or delivery.

## Verification commands

Use synthetic transport fixtures and the isolated test DB for automated checks;
never run API tests against the application DB or induce live lost writes.
For the complete check, follow the
[test-server setup](TESTING.md#test-environment-and-server-lifecycle) and run
from the repository root:

```bash
python scripts/repo.py test-db up
npm run check
# Stop only the server started solely for these tests:
python scripts/repo.py test-db stop
```

For PostgreSQL-free feedback, use `npm run check:fast`. With the isolated
application harness running, verify the browser flow separately:

```bash
npm run test:e2e -- any709-purchase.spec.ts
```

These are rerun commands, not recorded PASS. Human verification uses the intended
stand and the same owned customer/purchase/agreement across reload, two tabs,
Manage, refresh and logout. Actual provider payment must be an explicit human
action; do not repeat a payment to check refresh/readiness. Record outcomes,
limits, independent review and the tested SHA in ANY-709. Legal source remains
draft; neither Widget/payment nor a green test run grants paid access or launch.

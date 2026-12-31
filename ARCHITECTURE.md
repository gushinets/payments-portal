# AnyToolAI Portal Architecture

Status: authoritative current-state map
Last updated: 2026-12-23

## System boundary

This repository currently owns the `ru` contour's identity, authenticated
sessions, email verification, password recovery,
legal-document/version/acceptance records, the AnyToolAI Portal UI, and a
provider-neutral billing observation and paid-access projection boundary. It
does not own workflow execution, artifacts, usage consumption, or quota
enforcement; those belong to each product's configured backend. Platform Kernel
is the first implemented consumer; real external backend adoption remains with
its owning team.

The current Portal combines public discovery, product detail, account/auth and
an owned-purchase cabinet. ANY-709 implements direct product links, live current
offers, accepted-purchase preparation and recovery, and one shared Widget for
account viewing and verified payment. The Portal remains pre-production.
ANY-715 supplies embedded lifecycle polling, recovery and inventory.
ANY-765 adds local paid grants/allowances, semantic revisions,
an invalidation outbox, autonomous expiry and authenticated cabinet reads.
ANY-766 Step 5 adds configured-source allowance derivation. Step 12 now serves
authenticated consumer-filtered V3 snapshots and enforces independent policy/access
floors in Kernel. Its [serving and provenance rules](docs/engineering/billing-background-operations.md#any-766-step-5--production-allowances-and-snapshot-serving)
reuse the existing paid writer and do not enable sales.
ANY-766 Step 13 partitions the Step 7 invalidation outbox/work by backend
recipient, with atomic whole-user fan-out, independent bounded delivery lanes,
exact sent-revision ACK and restart repair. Migration `20261111_0010` retains
queued Kernel revisions/history and retires pre-cutover claims while workers
are stopped. Step 12 supplies local TCP
auth/access evidence. Step 14 adds owner-checked immutable exhaustion hints and
Kernel usage readback. Step 15 adds separate bounded cabinet usage with saved-owner
routing, eligible historical selection and a post-I/O revision/session recheck.
Steps 16/17 supply focused local paid browser/execution acceptance and
build/install preparation. The full matrix, remote/live acceptance and
production enablement remain ANY-767 work. The
[active plan](docs/exec-plans/active/ANY-766-implementation-plan.md) records the
remaining scope and gates; the [billing operations guide](docs/engineering/billing-background-operations.md)
defines current serving and delivery behavior.

Each production deployment serves exactly one contour. Region Resolver is a
separate planned service for contour selection; it is not implemented here.
See [contours](docs/architecture/contours.md) and the
[Region Resolver contract](docs/architecture/region-resolver-contract.md).
The [Platform Kernel integration map](docs/integrations/platform-kernel.md)
records pinned peer implementation and the remaining enablement gates. Manifest
HTTP reads are implemented, with an optional development mock. Snapshot and
invalidation transport are implemented; Step 16 supplies focused assembled local
acceptance, followed by remote/live acceptance in ANY-767.

```mermaid
flowchart LR
  Browser -. "planned contour lookup" .-> Resolver["Planned Region Resolver"]
  Resolver -. "deployed contour URLs" .-> Browser
  Browser --> Web["AnyToolAI Portal · Next.js web"]
  Web --> API["Portal backend · FastAPI"]
  API --> DB[("PostgreSQL")]
  API -->|"current GET capability-manifest"| Kernel["Platform Kernel"]
  Kernel -->|"authenticated GET access-snapshots/{user_id}"| API
  API -->|"claimed POST access-invalidations"| Kernel
  API -->|"optional dev/test Manifest source"| Mock["Optional Kernel Manifest mock"]
  API -->|"source/customer/preparation HTTP"| Billing["External Billing"]
```

## Billing architecture status

The direct-provider architecture has been physically removed. There is no
CloudPayments runtime, `PaymentProviderAdapter`, `PaymentProviderRegistry`,
provider-account routing model, direct-payment webhook path, or Portal-owned
catalog/order/payment/subscription/entitlement lifecycle. Purchase APIs supply
explicit acceptance and bounded preparation. The browser uses the same owned
purchase for preparation and payment. Catalog details read current selected
offers. Paid access requires authoritative subscription evidence.

The current migrated schema contains 30 application tables: ten retained
identity/session/legal tables, fifteen original target billing tables, a current
product-link pointer, a purchase hold, a consumer-bound session-delegation table
and a backend policy guard, plus a scoped code-issuance budget.
The billing tables start empty. Direct
link publication and explicit customer/purchase flows populate their owned
records. Source-catalog projection slots have no runtime readers/writers.
Shared authoritative subscription reconciliation uses
`composition/reconciliation.py`, billing Application contracts/apply and LBX
normalization. Bounded source reads run outside transactions; short fenced
claim/apply transactions preserve original purchase/legal provenance. Complete
matching proof establishes finite source trust; incomplete attempts cannot
renew it, and owned negative/conflict evidence reduces usability immediately.
Preparation writes initial facts only; bound subscriptions use the claimed
path. Original-operation recovery is shared by advance, worker and operator,
including terminal originals, with one transactional binder.
Initial binding can retain a negative but creates no positive trust.
ANY-765 selects primaries through complete relevant inventory and atomically
commits paid state, semantic revision, causal audit and pending invalidation.
The existing embedded worker owns atomic enrollment, bounded execution,
provider-free expiry, uncertain-create recovery and bounded customer
inventory. Fixed two-hour deadlines pause automatic UNKNOWN recovery while
retaining explicit GET-only exits. Permanent operation
keys, original accepted proof and customer send leases remain authoritative.
Only the [ANY-821 worker exception](docs/architecture/decisions/0005-external-billing-boundary.md#any-821-part-2-subscription-recovery--2026-12-18)
allows a fenced subscription repeat after a timeout or connection loss and two
complete empty searches.
For a [funded one-time purchase](docs/engineering/billing-background-operations.md#one-time-package-checkout-on-lbx-043),
the `one_time_purchase` worker can create the subscription on the purchase's
dedicated agreement and assign its one-time service. Each send requires its
own claim. An uncertain send is recovered by reading the original objects.
Cross-product adoption remains prohibited. Polling remains
the default. The opt-in LBX `create_subscription` receiver commits a redacted
receipt and queues an exact first-activation hint in one transaction. Shared
scoped inventory uses permanent bindings and claimed reconciliation. Operator
exits reuse that same inventory.
See [billing operations](docs/engineering/billing-background-operations.md).

The privileged purchase CLI supplies local inspection, GET-only
recovery/reconciliation and audited restore-original, bind-original and
select-primary resolutions.
Fresh proof, expected review/evidence/fences and OS principal are rechecked in the
shared writer; facts/binding, review audit and scheduling commit atomically.
`select-primary` requires a bound, freshly proven eligible source. Operators
cannot rebind arbitrary objects or set access flags or quota.

After draining writers, operators can use the
[ANY-821 maintenance procedure](docs/engineering/ANY-709-billing-runbook.md#resolve-a-held-purchase-or-close-a-late-object-case-any-821)
in nonproduction. For an eligible purchase, `resolve-purchase` verifies both
original operations, records the outcome and releases only that purchase's hold
in one transaction. `close-late-case` closes a specific review with fresh
terminal proof and keeps the original IDs retired.

The canonical target is defined, in precedence order, by
[ADR 0005](docs/architecture/decisions/0005-external-billing-boundary.md), the
accepted [External Billing Boundary Design](docs/superpowers/specs/2026-09-15-external-billing-boundary-design.md),
and the accepted
[Portal <-> Kernel Access Contract Design](docs/superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md).
The owner-approved [live-source admission amendment](docs/superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md)
narrowly supersedes those baselines' source-catalog mirroring/new-sale TTL.
ADR 0005 links the exact dated ANY-504 C1-C4 exceptions and ANY-709 results. Apply
those decisions before the affected baseline clauses; the following describes
the current implementation, while the accepted specification bodies stay intact.
Each publication and genuinely new purchase requires its live configured
technical source and complete selected-offer LBX reads. ANY-709 Step 1 separates immutable product links from transient current offers
and immutable accepted purchase snapshots. PostgreSQL retains links/history. Catalog
listing reads enabled products from configured backend-owned manifests. ANY-963 isolates
each discovery source with independent admission and configurable source and list deadlines.
Each new catalog request attempts the applicable sources within those limits.
The list marks partial results and keeps the products that were found. Selected detail
reads the product's own manifest and current LBX values with bounded work. A current offer does not grant access. New purchase admission independently
revalidates it and pins exact terms and append-only legal evidence. See the [normal connection/link runbook](docs/engineering/ANY-709-billing-runbook.md). There are no periodic source-catalog synchronization jobs.
ANY-766 Step 11 routes source reads by configured product ownership and writes
versioned source/backend metadata without converting historical documents or
allowance identities. The [source/history guide](docs/contracts/product-backend-api/README.md#implemented-step-11-technical-sources-and-history)
records version and reader compatibility; Kernel execution and manifest V1 stay
unchanged. Steps 12/13 implement consumer-scoped snapshots and recipient
delivery; Steps 14/15 add generic usage/exhaustion and independent cabinet readback.
Paid-access derivation, subscription reconciliation/trust and AccessSnapshot
deadlines are unchanged.
External Billing owns commercial billing truth and lifecycle. The AnyToolAI
Portal owns implemented identity/legal acceptance and the external-billing
anti-corruption, subscription observation/projection, reconciliation and recovery
boundary and provider-neutral paid-access projection. Kernel invalidation delivery
uses the existing outbox/work queue and embedded worker with an independent lane.
Each configured product backend owns its technical product/metric vocabulary,
durable actual usage and quota enforcement. Kernel retains its existing
execution implementation and manifest producer.

The component historically named “Payments Portal” in those accepted records
maps to the Portal backend boundary implemented here. ADR 0005 and the accepted
2026-09-15 designs remain normative records with their original names.

External Billing is not a direct payment provider and must never be modeled as
or registered through an adapter registry. The removed architecture is
described only as history in
[Payment Provider Boundary History](docs/architecture/payment-providers.md).

Provider-independent cleanup and persistence may precede Phase 0.
Provider-dependent LBX semantics, Widget behavior, paid-access derivation, and
launch remain gated by Phase 0 and their owning `ANY-504` steps.

ANY-709 Step 2 adds explicit verified-email account-only customer/Widget
bootstrap. It reuses the durable customer/create/work
models and resolves the same proven provider-origin scope without a catalog/price
prerequisite. The shared `ensure_customer` operation searches before CREATE and after a failed
CREATE, binds only paired point proof, and retries temporary customer failures
with backoff within one nonrenewable opening deadline. Failed GETs never permit
CREATE; saved IDs and email-uniqueness rejection allow GET recovery only. A finite
active-send lease protects sends; each later claim needs fresh discovery under
customer decision C3 linked by ADR 0005. Remote duplicate prevention depends
on LBX email-uniqueness enforcement, not the local lease alone.
Unresolved failures are reported once
to Sentry. Unresolved customer ambiguity and other blocking review reasons
remain blocking under the customer lock. Read-only recovery may resolve customer
outcome-unknown escalation or a separately evidenced key mismatch for the same
previously proven `user_id`, only after fenced proof of its original key. It
cannot adjudicate prior ambiguity or adopt another identity. New sends and final
Widget admission remain blocked until that proof commits. No purchase/subscription or paid
access is created for viewing. The official SDK runs only on explicit open in a
disposable opaque-origin host; server-side paired identity, Client readiness and
post-I/O session checks precede each no-store JWT response. See the runbook and
[Widget security rules](docs/SECURITY.md#account-widget-credentials-any-709-step-2).

ANY-709 Step 3 adds authenticated review/confirm/current/status/advance APIs,
`billing_purchase_scope_holds`, permanent agreement/subscription operations and
explicit GET-only recovery. Acceptance atomically rechecks the current link and required
legal versions after source I/O. The shared customer ensure remains the sole
customer CREATE path. Financial possible-send claims permanently retain their
original request and first-send +2h history; neither empty discovery nor elapsed
time permits another POST. A retry after proven no-send requires a new fence
and has its own nonrenewable +2h window on the recovery work item.
For periodic purchases, point proof of the original customer/seller/agreement
and effective subscription terms gates the payment Widget. A one-time purchase
opens the Widget on the prepared agreement before subscription creation.
The initial periodic subscription projection is `unverified` financially,
with no paid-trust interval, grant or access-primary selection.
See the [Step 3 runbook](docs/engineering/ANY-709-billing-runbook.md#purchase-api-and-financial-recovery-step-3).

## Current domains and API

- **Identity** — contour-local users, hashed sessions, registration, login,
  logout, authenticated email verification, and password reset.
- **Billing account** — explicit `POST /api/billing/widget-bootstrap`; verified
  identity for account viewing, or original owned purchase/effective-term proof
  for payment presentation. The same disposable SDK controller handles both.
- **Legal** — legal entities, versioned documents, required-document discovery,
  and append-only acceptance evidence.
- **Catalog admission and billing persistence** — live source validation,
  direct immutable product links with one current product head and live catalog reads;
  accepted purchase evidence and fenced request-driven preparation/recovery are
  implemented. ANY-715 adds embedded polling/reconciliation/recovery and audited operator
  resolutions. ANY-765 adds local paid projection, allowances, revisions/outbox,
  deadline reductions and `GET /api/paid-access`. Webhook inbox rows are retained
  history without a runtime writer; ANY-766 Step 7 implements claimed Kernel delivery.
- **Current presentation** — locale-prefixed product-first home, catalog,
  product detail pages, About, pricing placeholder, direct account/auth entry,
  product-centric cabinet, recovery, verification, and
  canonical RU legal pages. Ordinary Portal-owned UI and metadata are localized
  across the seven supported route locales; canonical legal authority remains
  Russian. Compact identity context supports one card per current product, each
  with commercial/access/usage/action slots. Missing sources show not-ready,
  unavailable or unknown states, which do not establish no subscription, no
  access, or zero usage/quota. These slots are local view composition, not new
  HTTP contracts or domain models.

### Current Portal routes

```text
/[locale]
/[locale]/products
/[locale]/welcome
/[locale]/products/[product_id]
/[locale]/pricing
/[locale]/account
/[locale]/backend/authorize
/[locale]/forgot-password
/[locale]/reset-password
/[locale]/verify-email
```

Legal routes remain `/ru/privacy`, `/ru/consent-personal-data`, `/ru/offer`,
`/ru/cancellation`, `/ru/cookies`, and `/ru/security`. `/[locale]/account` owns
direct sign-in/registration and the product-centric authenticated cabinet; the
header sign-in modal is retained. Product cards open local detail pages, and
purchase actions enter `/[locale]/account` with the selected product or purchase.
Verified buyers review, confirm and resume purchases in the cabinet.

The [presentation registry](apps/web/src/features/catalog/presentation.ts)
defines the six public tools on Home C and the catalog. The browser filters
localized content and reads list completeness once per mount, with explicit
retry. Details fetch only the requested product. A missing source entry leaves
known presentations intact. The provisional `document_summary` route ignores
offers and never mounts billing. Other source IDs retain dynamic detail routes.
The About page renders a static example from the same locale catalog.

The cabinet instead lists the authenticated user’s held accepted
purchases from PostgreSQL through bounded `GET /api/purchase-intents` pages; it
never substitutes the public catalog for owned inventory. Listing reads enabled
products from their configured technical sources; selected detail/review reads
current LBX terms. Commercial reads use opaque source `product_id` values.
PostgreSQL preserves immutable links and accepted purchase history. The former static
`document-summary` and `prompt-optimizer` slugs belong to the historical 4F
presentation and are not the current catalog identity source. Brief owned cards
link to product details. Product pages read public free terms and the current
offer independently. A separate verified-owner lookup selects the destination.
New sales link to `/[locale]/account?product=<encoded-id>#billing`. Held purchases
link to `/[locale]/account?purchase=<id>#billing` even when new sales are unavailable.
The cabinet owns review, consent, preparation and recovery. An explicit payment
click is required in the cabinet. Every payment entry uses the same
original-purchase bootstrap and fresh proof before opening the shared Widget.
ANY-715 reconciles subscription facts and recovers uncertain operations in the
background. ANY-765 presents the separately committed paid projection, including
confirmed/absent/unavailable evidence and provenance-labelled purchased limits. The local
paid read remains independent of purchase listing and source availability.
ANY-766 Steps 6/8 implement Kernel paid execution and recoverable browser launch;
Steps 14/15 implement actual cabinet usage/remaining from each saved backend
owner. Step 11 does not add another
backend's product UI or browser launch.

The current `/[locale]/pricing` placeholder has localized metadata and
home/products links. It makes no API calls and has no purchase controls.
The [planned DEV-1041 redesign](docs/PRODUCT.md#planned-portal-redesign)
replaces this placeholder with source-backed individual offers and changes
discovery and account navigation. These changes preserve billing, identity,
access and usage ownership. Saved result history requires separate contracts
with the services that own the results. See the
[design guide](docs/DESIGN.md#planned-visual-direction) for UI scope.

Under the [accepted live-source amendment](docs/superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md), ANY-504 Step 6 supplies live-verified, approved immutable commercial mappings; Step 7
supplies purchase/Widget actions; Step 8 supplies reconciled state and recovery
feedback; Step 9 supplies provider-neutral confirmed paid access; Step 10
supplies actual Kernel usage/quota. ANY-664 implements the Step 6 Portal path;
genuine source conformance and enablement remain gated. Steps 7–10 populate the
existing product/cabinet surfaces without redesigning the main cabinet. Their
ownership, Phase 0 gates and authoritative-fact rules remain unchanged.

The transitional pre-production `/{locale}/auth-checkout` and
`/{locale}/payment-result` routes were removed without redirects or compatibility
routes because they have no production compatibility obligation. This does not
set a permanent rule for future production route changes. The durable
[RU Portal 4F handoff](docs/product/ru-mvp.md) records current data ownership,
implemented Steps 6–9 and the remaining Step 10 handoff and acceptance gates.

## Locale runtime and public routing

`config/locales.json` is the canonical machine-readable locale contract.
`npm run generate` derives the web contract at
`apps/web/src/generated/locales.ts` and the API contract at
`apps/api/app/generated/locales.py`; generated files are not hand-edited, and
`npm run generate:check` detects drift.

The exact supported route locales are `en`, `fr`, `it`, `de`, `es`, `ru`, and
`pt`, with `ru` as the default. `routeLocale` is the short identity used in
URLs and by next-intl routing. `languageTag` is the document language, and
`intlLocale` is the formatting identity. For Portuguese, the route identity is
`pt` while both language and formatting identities are `pt-BR`. Locale does
not select or persist tenant, contour/region, identity, provider, currency,
timezone, or any other application state.

The locale returned by next-intl's `useLocale` is the `routeLocale`; formatting
code resolves the canonical `intlLocale` through the generated mapping instead
of passing that route identity blindly to `Intl`. Currency and timezone remain
independent application facts and are never inferred from locale.

`apps/web/src/messages` owns canonical ordinary Portal UI and metadata copy.
All seven catalogs must have exact key parity, valid ICU syntax, and matching
argument and rich-text tag signatures. Server Components translate server-first.
The localized root client provider remains `messages={null}` and supplies only
locale/runtime context; true Client Components receive only their required
current-locale namespace or subset from the nearest appropriate server boundary.
The full current-locale catalog and catalogs for other locales are not sent to
ordinary client boundaries.

Shared API transport remains language-neutral. It exposes status, error codes,
and other machine facts; the owning web Presentation/UI boundary maps those
facts to localized human-readable messages.

Identity email communication has bounded locale-metadata flows:

```text
explicit validated routeLocale
  → generated languageTag
  → registration, verification-resend, or password-reset Accept-Language metadata
  → API Presentation normalization to canonical RouteLocale
  → localized verification/reset URL + backend-owned email
```

The web route boundary owns the `routeLocale` to `languageTag` mapping.
Registration and authenticated verification resend send the resulting canonical
language tag for verification delivery; password-reset request does the same
for recovery delivery. Login sends no locale metadata.
Generic shared API transport may carry that already-canonical header value but
does not own locale mapping or localized presentation. API Presentation
normalizes the request metadata before invoking password-reset application
code. Malformed and unsupported candidates are ignored individually so another
supported canonical candidate can still win. If normalization leaves no valid
supported canonical language candidate, such as when the header is missing or
contains only malformed or unsupported candidates, API Presentation falls back
to the generated default `ru` route locale. The canonical locale is ephemeral
delivery metadata only and never selects or persists tenant, region, identity,
provider, currency, or timezone.

Ordinary public routes live under `apps/web/src/app/[locale]`. The localized
root layout owns the document and derives `<html lang>` from the locale
contract. `/` is the only Accept-Language negotiation entry and falls back to
`ru`; an explicit locale-prefixed URL is authoritative. Other unprefixed
application paths are not localized implicitly. next-intl routing therefore
uses `localeDetection: false`, `localeCookie: false`, and application-owned
alternate metadata.

Canonical and alternate metadata is anchored to the required server/build-side
`APP_PUBLIC_BASE_URL` origin. Normal application navigation uses the
locale-aware exports from `apps/web/src/i18n/navigation.ts`; it must not
construct a `/ru` ordinary route. Locale is not persisted in cookies,
localStorage, or user records.

Generated RU legal paths remain canonical and RU-only, without invented locale
alternates. Password-reset confirmation (`/[locale]/reset-password`) and email
verification (`/[locale]/verify-email`) do not preserve fragment tokens through
locale navigation; each token stays on its current client-only flow. Generated
legal titles, bodies, versions, paths, and registration
acceptance statements remain source-owned canonical RU content. Seller facts,
support addresses, payment-method/provider facts, and user-entered content also
stay source-owned; catalogs localize only their surrounding Portal presentation.
The ordinary-copy guard, backend `Accept-Language` propagation, and localized
reset URLs and email content are implemented as part of the completed 4B
contract.

Current API composition exposes authentication, email verification, password
reset, legal, health, and metrics routes. Removed catalog, checkout-intent,
payment-status, account
subscription, provider callback, and lifecycle-command contracts are not
compatibility surfaces.

## HTTP API contract authority

For values that cross the backend/frontend HTTP boundary, the contract
authority chain is:

```text
FastAPI/Pydantic
  → app.openapi()
  → docs/generated/openapi.json
  → generated TypeScript wire contracts in apps/web/src/generated/api-contracts/
  → shared API transport trust boundary
  → endpoint adapters
  → features/UI and view state
```

The backend owns runtime request/response validation through Pydantic/FastAPI,
HTTP API wire contracts, and the OpenAPI schema. Repository generation owns
the generated frontend TypeScript wire contracts and freshness checking; run `npm run generate` to update them
and `npm run generate:check` to detect drift. The generated API contracts live
under `apps/web/src/generated/api-contracts/`. The frontend owns HTTP
transport, form state, view models, presentation state, derived UI types, and
endpoint-orchestration adapters. Frontend code must not independently
re-author backend DTO fields.

ANY-541 covers HTTP API contracts only. Shared values that do not cross HTTP
retain their own canonical source and generation path, including route locales
and locale mappings from `config/locales.json` to generated Python and
TypeScript, legal acceptance text from the legal source to its generated web
artifact, and other repository-owned shared non-HTTP constants. A status,
enum, or value in an API request or response belongs to the
Pydantic/OpenAPI-generated contract. A shared backend/frontend value that does
not cross HTTP may retain a separate authority path, while a value used only
by frontend UI or view state remains frontend-owned.

ANY-541 migrated the current identity API surface for registration, login,
session, logout, password reset, email verification, and the
`email_verified` session/user fact. Account uses the generated auth session and
logout contracts. No current legal endpoint DTO required migration because the
current legal frontend does not maintain a parallel handwritten backend API
wire DTO consumer.

Generated TypeScript provides compile-time contract ownership. Successful JSON
from our own FastAPI service is read as `unknown` and trusted once, through the
explicit `payload as T` assertion in `decodeSuccessfulResponse<T>` inside
`shared/api/transport.ts`. Its exported `getJson<T>` and `postJson<T>` helpers
are reused by endpoint adapters such as `shared/api/auth.ts`, which specify
generated response types. This is a same-service trust decision, not runtime
validation; no second frontend runtime schema authority exists. Features/UI
consume generated contracts above that boundary and do not cast API JSON.
Invalid JSON syntax in a successful response still becomes `ApiContractError`;
structural request/response validation remains the backend's responsibility.
Current application errors remain intentionally narrow: `ApiError.detail` is `unknown`, and `apiErrorCode()` extracts only the
stable machine codes used by current UI. ANY-541 does not create a universal
generated error model. When a DSN is enabled, standard uncaught web/server/
request failures go to the `payment-portal-web` Sentry project. A handled
`ApiContractError` may use the optional sanitized reporter and follows the same
application error flow regardless of Sentry state; expected `ApiError` and
business outcomes are not blanket-reported as exceptions. Backend and web use
separate Sentry projects/DSNs in the same organization and share only the
diagnostic vocabulary `service`, `failure_category`, and `operation`. Sentry
events contain no payloads, tokens, user identity, query/fragment data, or raw
error data. Exception types are fixed to `Error`; stack frames retain only
`lineno`, `colno`, and `in_app` (plus stack-level `frames_omitted`).

For every future Portal-owned, web-consumed API, the implementation rule is:

1. Define request/response models with backend Pydantic.
2. Expose durable named OpenAPI components.
3. Run repository generation.
4. Consume the generated TypeScript contract.
5. Use the shared API transport trust boundary.
6. Keep form, UI, and view state local instead of putting it into API DTOs.

ANY-636 4F required no new Portal HTTP API and used frontend product presentation
metadata. ANY-664 now supplies catalog discovery/detail through the Portal API
and generated contracts over approved immutable mappings. Auth contracts and
canonical legal assets retain their ownership. Future Portal-owned web APIs
still follow the ANY-541 rule above.

Generated contracts do not change domain-data ownership. Future web work must
not mirror or re-author External Billing commercial catalog, pricing, or
sellability truth; Portal-backend paid-access authority; or
Platform Kernel actual usage and remaining-quota truth.

Implementation must stop before inventing a frontend wire contract when the
required backend API does not exist, the OpenAPI response is unnamed or
unsuitable for durable consumption, the generator cannot faithfully generate
the required TypeScript wire shape, the frontend would need to redefine wire
meaning, the data belongs to External Billing or Platform Kernel, or the change requires a
transport/auth redesign rather than a new contract. Those cases require the
owning architecture/API decision first.

Cross-cutting FastAPI Presentation code lives under `app.http`: dependency
composition in `app.http.dependencies`, failure mapping in `app.http.errors`,
and operational health and metrics routes in `app.http.health` and
`app.http.metrics`. Feature routers remain with their identity and legal
slices, while `app.main` owns only application composition.

The target logical dependency direction is:

```text
Presentation -> Application -> Domain

Application -> required persistence and integration capabilities
Persistence / Integrations -> implementations of those capabilities
Composition -> concrete wiring
```

For active FastAPI domain endpoints:

```text
FastAPI Presentation
    -> transport-neutral Application/service use case
    -> Domain + focused query/persistence capabilities
```

Presentation owns transport parsing/validation, dependency composition,
response DTOs, and HTTP error mapping. Application owns use-case and
transaction orchestration. Domain owns transport- and vendor-independent
rules. Persistence and Integrations implement outer capabilities.

## Persistence boundary

`app.models` is the canonical ORM contract. SQLAlchemy models and closed
persisted vocabularies are exported explicitly from that package; there is no
parallel pure-domain entity graph. The authoritative current inventory is the
[as-built data model](docs/architecture/payment-portal-data-model.md).

The [internal-contract conventions](docs/engineering/CODING_CONVENTIONS.md#internal-contracts)
own the detailed rules for concrete shared/consumed structures, one symbolic
owner for finite meanings, validation at actual boundaries, and proportionate
construction. They apply to changed contracts and affected producers/consumers.
Enums define vocabulary; Application continues to own transitions, related
fields and transaction decisions. Provider protocols and normalization stay
Integration-owned, and the existing generated HTTP authority stays unchanged.

Current representation is not full enforcement of those rules.
`BillingWorkItem.work_state` and
`ManualReviewCase.case_state` still use plain-string Python attributes over
TEXT storage. Related work/scope/kind/classification fields also retain
representation debt under ANY-800 and their owning runtime deliveries.
These are not permission to add arbitrary states. Narrowing them requires
their affected use paths and compatibility evidence; this rule delivery does
not change models, schema, runtime values or transactions. Existing
`PersistedEnumType` keeps canonical enum attributes text-backed without
PostgreSQL native ENUM.

`app.infrastructure.queries` owns focused SQLAlchemy read mechanics such as
query construction, filtering, ordering, loading, and requested row locks.
`app.infrastructure.persistence` owns focused write/storage mechanics whose
complexity justifies a separate capability, including atomic DML,
PostgreSQL-specific behavior, constraint interpretation, and targeted nested
savepoints.

Application orchestration owns the outer business transaction and decides when
to commit or roll it back. Query/persistence helpers may query, lock, mutate,
flush, interpret storage exceptions, and use a targeted nested savepoint; they
must not begin, commit, or roll back the outer transaction. SQLAlchemy
`Session` autobegin does not transfer logical ownership.

### Target billing storage boundary

The external-billing tables are provider-neutral persistence, not executable
commercial behavior:

- the capability/catalog projection tables remain inert schema slots; current
  source catalogs are not mirrored or used as offline admission authority;
- immutable mapping revisions and purchase snapshots preserve accepted
  commercial/legal provenance;
- external create operations preserve uncertain outcomes for safe recovery;
- webhook delivery rows retain redacted receipts and historical evidence.
  The opt-in LBX receiver writes its own versioned receipts alongside the queue hint.
- work items are scheduling state, not business truth;
- subscription and observation rows use shared ANY-715 reconciliation;
  ANY-765 derives immutable allowances from accepted terms and proven cycles;
- the whole-user paid writer atomically commits semantic state/revision, causal
  observations and coalesced invalidation work. The embedded worker delivers
  captured revisions through an independent lane and acknowledges only the sent N.

`external_billing_account_id` is an opaque server-resolved connection scope,
derived from normalized LBX origin within the existing tenant/region deployment,
independent of login/password rotation. It is not a manual operator input.
Proven legacy storage scopes stay unchanged: the publisher can retain origin
provenance on the existing mutable product head after verifying the previous
credential-based derivation. Unproven/conflicting real bindings are diagnosed
instead of relabelled; synthetic history is never promoted. No
`external_billing_accounts` entity or table exists. Platform Kernel product
and metric identifiers and External Billing object identifiers remain opaque
at this boundary.

Origin-backed customer reservation, purchase acceptance and product-link
publication share one PostgreSQL transaction advisory lock keyed by
tenant/region/normalized provider origin. It is independent of credentials and
legacy/default account aliases. Under READ COMMITTED, scope reads and their
durable write occur inside that lock. Applicable lock levels are user, origin,
resolved-account product, offer, then protected rows; purchase admission takes
origin before its product/head locks. Publication retains the product/offer CAS
guards, including no-op origin proof. Caller timeouts bound contention. Source
HTTP never holds these transactions. Read-only catalog/history queries do not
replace the final locked admission decision.

Browser returns, Widget callbacks, webhook receipt, outbound command success,
payment state, or manual operator input alone never grant paid access.

### FastAPI dependency lifetimes

- `get_db()` creates and closes the request SQLAlchemy `Session`; it owns
  resource lifetime, not a request-wide transaction.
- `app.http.dependencies.get_current_session()` resolves authenticated
  user/session context and retains its separate `last_seen_at` bookkeeping
  transaction.
- Stateless Application/service functions are called directly; they are not
  wrapped in `Depends()` solely for substitution.

### Current transaction map

| Operation | Current owner and boundary |
| --- | --- |
| Registration | `register_user()` atomically commits the user, one legal-acceptance event, all required document-acceptance rows, initial auth session, and the email-verification capability. |
| Login | `login_user()` owns login bookkeeping and new-session commit. |
| Authenticated bookkeeping | `authenticate_session()` commits `last_seen_at` before endpoint execution as a separate transaction. |
| Logout | Auth bookkeeping commits first; `logout_session()` then deletes the session in a separate commit. |
| Legal acceptance | `accept_legal_document()` owns the acceptance commit and refresh. |
| Password-reset request | `prepare_password_reset()` intentionally commits cleanup, IP/account rate limits, and token creation as separate durable phases. |
| Password-reset confirmation | `confirm_password_reset()` atomically commits token claim, password change, outstanding-token invalidation, and active-session revocation. |
| Email-verification confirmation | `confirm_email_verification()` atomically commits the mailbox-verification fact, token claim, and invalidation of other outstanding verification capabilities. |
| Email-verification resend/rotation | `prepare_email_verification_resend()` atomically commits invalidation of the previous outstanding capability and creation of its replacement after the cooldown/lock checks. |
| Commercial mapping publication | `publish_product_link()` appends the evaluated immutable revision (`product-link-v4` for metered publication; legacy v2 only for the original unmetered Kernel path) and CAS-updates one product head after live checks. Source/owner transfer is refused; same identity is a no-op across price changes. Catalog HTTP runs outside short resource-owning worker DB units. |
| Accepted purchase | `pin_purchase()` atomically commits immutable terms, consent, local customer slot, permanent financial identities and one product hold after source reads. |
| Financial preparation | `claim_financial()` commits permanent possible-send evidence/work before HTTP; fenced point-read apply owns separate short binding/observation transactions. |
| Subscription reconciliation | Claims commit before source reads; shared fenced apply atomically writes observations, facts, paid changes and work. Audited operator resolutions use that same apply/bind transaction. |
| Paid projection and local expiry | Caller holds the user lock and atomically commits effective state/revision, causal observations, allowance history, outbox and deadlines. Equal effective contents are a semantic no-op. |
| Paid cabinet read | Identity bookkeeping commits first; a shared user lock protects local SELECTs. GET writes no billing state and refuses overdue unprocessed deadlines. |
| Source-catalog slots | Inert schema; no periodic mirror or offline admission authority. |

## Enforced architecture guards

Repository AST/static checks currently enforce:

- removed post-reset API compatibility modules and their imports cannot return;
- core/domain-to-integration and router dependency direction;
- active FastAPI Presentation and HTTP-composition persistence boundaries;
- focused persistence helpers cannot own outer commit/rollback;
- transport-neutral domain service/application trees;
- Sentry SDK access only through the infrastructure adapter;
- canonical ORM and persisted-enum ownership;
- no executable CloudPayments or direct-provider adapter/registry runtime;
- no legacy Portal Product/Plan/Order/Payment/Subscription/Entitlement/trial
  ORM/table graph;
- no `external_billing_accounts` table or foreign-key target.

Contract guards require named OpenAPI component schemas for active ordinary
JSON `2xx` success responses. The readiness `503` response is checked
separately and requires its named response schema; metrics remains outside
OpenAPI. Web lint rejects direct type assertions on `response.json()` and
`JSON.parse(...)` results in production source. Web localization guards require
exact seven-catalog key and ICU signature parity and prevent shared API
transport from regaining localized auth presentation ownership. The existing
bounded `/ru` route-literal guard remains in force. An AST-based ordinary-copy
guard scans active `.tsx` presentation under localized app routes, features,
and shared UI for direct human-readable JSX text, child string literals, and
the bounded user-facing literal attributes. Its exact path/surface/value
exceptions are limited to source-owned AnytoolAI brand fragments and the
`user@example.com` example placeholder.

The web boundary suite also requires `apps/web/src/shared/api/auth.ts` to
consume `@/generated/api-contracts/types.gen`, rejects local declarations of the
migrated auth wire DTOs and the replaced handwritten auth/session/status,
password-reset, and email-verification response decoders, and continues to
allow frontend-only adapter, form, view, and error types. It protects the single
JSON read/trust assertion in `shared/api/transport.ts` and requires auth to
reuse its exported HTTP helpers with generated response types. Focused guards
scan production web source and reject parallel HTTP JSON parsing paths in API
adapters, features, and UI for explicit `Response` bindings and direct awaited
Fetch results, including a separate `unknown` then cast. API adapters also
delegate error `JSON.parse` calls to transport. Unrelated
`.json()` methods are not globally prohibited; local form/storage parsing and
unrelated type assertions remain allowed. Production lint rejects direct JSON
assertions in features/UI. Generated files are owned
by repository generation and must not be hand-edited. Generated artifact
freshness remains owned by `npm run generate:check`, not by the web boundary
suite.

The guards reject reintroduction without requiring deleted source files to
exist as evidence.

## Runtime execution model

AnyToolAI Portal remains sync-first. Domain, Application, Persistence, and
synchronous SQLAlchemy code use ordinary synchronous functions. Async is
limited to unavoidable FastAPI/ASGI framework boundaries or genuinely
awaitable outer I/O.

Blocking database/application work uses synchronous FastAPI endpoints so the
framework owns worker dispatch. An async framework boundary that must run a
blocking operation delegates a complete resource-owning synchronous unit; it
does not move a request-created SQLAlchemy `Session` across a manual thread
bridge. The delegated unit creates, owns, and closes its complete synchronous
resources inside the worker. Cancellation of the async waiter does not mean
the synchronous worker was forcibly stopped, so cancellation must not trigger
unsafe resource reuse or overlapping duplicate work. Request ID,
trace/span, and structured-log context remain correlated across the framework
worker boundary.

Password-reset email delivery remains the existing synchronous framework
background task. ANY-715 Step 2 adds a durable billing runner embedded in the API lifespan. It
uses isolated worker HTTP/DB resources, PostgreSQL claims/generations and the
shared fenced reconciliation path. Local enrollment and trust expiry perform
no provider HTTP. ANY-765 connects paid projection and provider-free access
reductions to these existing worker paths; see the
[billing operations runbook](docs/engineering/billing-background-operations.md).

The web dependency direction is:

```text
shared contracts and UI -> features -> app routes
```

Shared modules do not import features/routes. Routes and cross-feature code use
public feature entrypoints; feature-internal code uses relative imports.

## Error ownership and observability

Domain/Application errors carry stable internal meaning. Presentation owns HTTP
status and public error DTO mapping. Unexpected failures return only the
generic structured response
`{"detail":{"code":"internal_server_error"}}`; exception messages, payloads,
headers, secrets, card/token/payment fields, and raw tracebacks are never
serialized.

The outer failure boundary for an operation owns application error reporting:
the HTTP failure boundary for propagated request failures, or the bounded
boundary that intentionally catches and absorbs a background failure. Failures
that continue propagating are not also reported by lower layers. Domain and
Application logic remain independent of direct Sentry SDK reporting, and all
`sentry_sdk` access stays behind the application-owned
`app.infrastructure.sentry` adapter. Each reportable failure has one reporting
owner so application logging/reporting and Sentry capture are not duplicated.

Sentry is an optional application-error destination. OpenTelemetry,
Prometheus-compatible metrics, structured logs, and persisted records keep
their separate roles. Diagnostics aid correlation but never become commercial,
idempotency, reconciliation, or access authority.

## Authoritative details

- [ADR 0005](docs/architecture/decisions/0005-external-billing-boundary.md)
- [External Billing Boundary Design](docs/superpowers/specs/2026-09-15-external-billing-boundary-design.md)
- [Portal <-> Kernel Access Contract Design](docs/superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md)
- [Accepted live-source admission amendment](docs/superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md)
- [Current as-built data model](docs/architecture/payment-portal-data-model.md)
- [Deployment and reset contract](docs/architecture/deployment.md)
- [As-built RU Portal 4F handoff](docs/product/ru-mvp.md)
- [Reliability requirements](docs/RELIABILITY.md)
- [Security requirements](docs/SECURITY.md)
- [Superseded billing authority](docs/architecture/billing-authority.md) —
  historical/superseded only; neither current-state nor target authority

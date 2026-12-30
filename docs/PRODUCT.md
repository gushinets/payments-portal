# Product Scope

Status: authoritative
Last updated: 2026-12-28

AnyToolAI Portal combines public product discovery, direct account entry, and
identity/legal-consent flows for AnyToolAI products, deployed as one contour
per production instance. The target contour set is `ru`, `eu`, and `us`; only
`ru` is an implemented product surface. Ordinary UI supports `en`, `fr`, `it`,
`de`, `es`, `ru`, and `pt` route locales on that same data plane. Locale never
selects deployment or contour.

## Planned portal redesign

[DEV-1041](https://linear.app/paveldik/issue/DEV-1041) defines the scope.
[DEV-1042](https://linear.app/paveldik/issue/DEV-1042) records delivery order,
dependencies and the decisions from the [19 December mockups](DESIGN.md#planned-visual-direction).
These decisions update the home page, workshop interactions and sign-in
journey. Apply this section to redesign work only. The
[current routes](product/ru-mvp.md#current-routes) remain the compatibility
baseline as each screen changes.

| Surface | Implemented today | Target for DEV-1041 |
| --- | --- | --- |
| Home and menu | Home C, linked logo, both workshops, fixed `https://anytoolai.ru/ru/blog`, language and account controls, mobile disclosure | Preserve workshop, Blog, language and account navigation as the redesign progresses. |
| Discovery | Six searchable tools, category links, workshop tasks and workflows, six localized descriptions with examples, instructions and About at `/[locale]/welcome` | Keep descriptions available when later work adds execution. |
| Guest account | Header dialog and direct account entry | Use the localized account page for sign-in and registration. Return to the original Portal action after authentication. |
| Public `/[locale]/pricing` | Localized placeholder reachable by direct URL | Preserve direct access to the placeholder. |
| Authenticated `/[locale]/account` | Purchase cards, access, usage and a shared billing Widget | Provide navigable Overview, Subscriptions, History and Profile sections for the signed-in user. |

### Catalog and workshops

- Show the six tools from both workshops on the home page. Combine search
  with a task filter for analysis and review, client writing, documents or
  prompts. Keep the category in the URL (e.g. `?category=prompts`) so a
  shared link restores the filter. Distinguish no matches
  from an incomplete or unavailable catalog. Keep `/[locale]/products` and
  existing product URLs working. The A/B/C switcher is for design review only.
- Each compact card has a short description, a result example and one primary
  action linking to that product's Portal details. Show prices and remaining
  usage only when applicable and backed by real data. DEV-1071 links both
  workshops from the main menu, footer and labels above discovery cards.
- Selecting a workshop task scrolls to its card, highlights it and moves
  keyboard focus there. Provide four tasks in the Freelancer workshop and two
  in the AI Workshop. Users choose a mode inside the tool. Workshop tasks
  and cards require no direct mode links or Kernel changes.

### Products and actions

- The 23 December DEV-1042 decisions cover individual offers for all six
  tools across both workshops. Each requires a confirmed commercial identity
  and its own current LBX terms. Stage 1.2 keeps existing sale admission.
  The Home C free-runs statement does not establish a quota or grant access.
  Keep demo prices, combined prices, bundles and invented usage out of the UI.
- DEV-1089 delivers stage 1.4 descriptions in seven languages. Guests can
  read and copy nine prepared examples without running a model, signing in
  or spending quota. Each page links to one related description in its own
  workshop. Web execution belongs to stage 2.1.
- The two extension pages link to Chrome Web Store on explicit activation.
  Installation and launch happen in desktop Chrome. Prompt Optimizer shows
  prompt improvement with optional explanations. Document Summary covers
  articles and PDFs. Its three points illustrate one sample, with no fixed
  result length or guaranteed extraction of particular fields.
- `document_summary` remains a presentation key. The store listing establishes
  neither a quota policy nor a commercial identity. The page shows a quota
  placeholder and omits billing pending confirmation from the product owner.
- Resolve each card through the real `product_id` and backend mapping. Mockup
  directories are examples. Decide visibility, launch and purchase separately.
  Verify access and the owning service's launch destination before offering a
  launch. A missing offer must not hide a product or revoke an existing right.
  Confirm external launches separately in DEV-1042 steps 3.1 and 3.2.
- Keep the existing review, consent, verified purchase selection and payment
  Widget flow. [ADR 0005](architecture/decisions/0005-external-billing-boundary.md)
  and the billing precedence below still govern sale admission and access.

### Account and forms

- **Overview** shows available products, access states and supported launches.
- **Subscriptions** shows owned purchases, their status and supported management
  actions. Keep past purchases available independently of current offers.
- **History** lists the user's saved results newest first. Reopen the selected
  result in the original tool without a new run or charge. Usage counters and
  purchase records cannot supply results. This needs the history and reopen
  contracts with Kernel and each external service in DEV-1042 step 5.
- **Profile** shows actual account data and available account actions.

Handle loading, empty and error states separately. Preserve unknown states
when a source is unavailable. Direct links to a new task in a specific mode
are optional for the cabinet. Confirm the need in steps 4.1–4.2 before
requesting step 2.3 from Kernel. Reopening a saved result stays in step 5.

For guests, route the header and subscription sign-in actions to
`/[locale]/account`. Use the shared sign-in and registration tabs with
password visibility controls and field errors. Keep optional name fields,
generated RU consent text and links, both initially unchecked agreements,
sessions and all seven locales. Follow the existing [password policy](../apps/api/app/domains/identity/passwords.py)
for registration and password replacement (12–128 characters). Omit the
demo's extra character requirements. Preserve login validation and the
existing forgot-password, reset-password and email verification routes.

After a successful sign-in or registration, restore the originating Portal
page, locale and selected product when available. Use the account as the fallback
for missing or invalid destinations. Returning from sign-in never submits
a purchase, opens the payment Widget or launches a tool automatically.
Preserve the [existing purchase continuation rules](product/ru-mvp.md#primary-journey-and-account-states).

## Current scope and billing authority

The current `ru` surface is product-centric: product-first home and discovery,
detail pages keyed by source `product_id`, presentation-only pricing
navigation, direct auth entry, and an authenticated cabinet led by the user’s
held accepted purchases. Brief cards link to product details and the full
catalog remains one link away. Identity/verification/logout context supports
one wide billing Widget with an explicit purchase selection. Account/session/email-verification,
password-recovery and legal-acceptance flows remain implemented. Current offers
come from LBX; accepted purchase terms remain immutable. The cabinet reads local
committed paid access and separately reads actual current/historical usage from
the allowance’s saved backend owner. Unknown or unavailable usage has no invented
counters. The repository remains pre-production on the
surface established by ANY-636 4F. ANY-664 adds
historical read-only source clients and controlled immutable offer publication.
ANY-709 Step 1 adds direct versioned links and source-backed catalog/current
offers; genuine
Kernel conformance and sales remain gated. There are no production direct-
provider subscribers or subscriptions to migrate.
ANY-709 adds independently optional FIO and explicit verified-email account
Widget viewing with one shared customer. It requires no offer/subscription and
grants no paid access. DEV-1089 product pages show public conditions and
link to the selected checkout. The cabinet owns consent, preparation and
recovery and verifies the selected purchase before opening payment.
Delivery and acceptance evidence are in
[ANY-709](https://linear.app/paveldik/issue/ANY-709).

The former CloudPayments/direct-provider implementation and Portal-owned
catalog/order/payment/subscription/entitlement runtime have been physically
removed. The clean database contains provider-neutral target persistence;
ANY-664 can append immutable mapping revisions. Purchase orchestration is
implemented by ANY-709. ANY-715 implements embedded polling, GET-only
recovery/inventory and audited operator controls. Polling is the default.
ANY-951 adds a default-disabled LBX first-activation receiver that advances the
existing reconciliation queue. Retained historical receipts stay inert.
ANY-765 implements local paid projection, allowances, revisions/outbox and
autonomous expiry. ANY-766
implements session delegation, consumer-scoped snapshot V3 and durable invalidation delivery;
Kernel provides coherent paid admission and ownership. Step 8 implements
recoverable paid browser launch. Step 15 implements isolated cabinet usage;
Step 16 supplies focused paired local acceptance and Step 17 build/install
preparation; full and remote/live acceptance remain deferred to ANY-767. See the
[billing operations guide](engineering/billing-background-operations.md). The sole long-term
production target is external-billing-managed.

Contour architecture is defined in [contours](architecture/contours.md).
Target billing ownership and authoritative facts follow, in precedence order,
[ADR 0005](architecture/decisions/0005-external-billing-boundary.md), the
accepted [External Billing Boundary Design](superpowers/specs/2026-09-15-external-billing-boundary-design.md),
and the accepted
[Portal <-> Kernel Access Contract Design](superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md).
The [accepted live-source admission amendment](superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md)
narrowly supersedes source-catalog mirroring/new-sale TTL: publication and each
genuinely new purchase require current Kernel/LBX reads; approved immutable
history stays in PostgreSQL. ANY-709 Step 1 supersedes file approval and
DB-only public browsing with enabled-product discovery and current selected
offers; customer purchase consent is immutable and implemented by Step 3. Paid-access,
subscription trust/reconciliation and AccessSnapshot remain unchanged.
The [Billing Authority and Consistency](architecture/billing-authority.md)
document is historical/superseded only; it is neither current-state nor target
authority. Implemented `ru` screens are defined in the
[as-built RU Portal 4F handoff](product/ru-mvp.md), including the durable
UI/data-ownership matrix, implemented ANY-504 Steps 6–9 and remaining Step 10 work.

External Billing owns commercial billing truth and lifecycle. The Portal owns
current identity/legal, the billing anti-corruption, subscription
observation/projection, reconciliation/recovery and local paid-access authority.
Portal delivers revisioned invalidations to configured recipients. Each product
backend owns its technical product and metric identity, actual usage and quota
enforcement. Kernel is the first implemented consumer.
The historically named “Payments Portal” component in the accepted ADR/design
records maps to this Portal backend boundary; the accepted amendment changes
only their source-read/admission strategy.

## Implemented

- Locale-prefixed product-first home, public catalog and detail pages at
  `/[locale]/products/[product_id]`. The six localized presentations remain
  readable independently of commercial availability. The Portal catalog API
  reads configured technical sources and selected LBX offers. Immutable links/history are in PostgreSQL.
  New purchase admission independently revalidates sources and consent.
- `/[locale]/pricing` is reachable by direct URL and shows a localized
  not-ready state with home and catalog links.
- `/[locale]/account` as the direct sign-in/registration entry and authenticated
  cabinet. Cards link to product details and let users resume unfinished held
  purchases. A separate link opens the full catalog. Every payment action
  verifies the selected purchase before opening the shared Widget. Users can
  also open the account view without a purchase or a working source catalog.
- Local committed product grants, fixed purchased allowances and semantic access
  revisions from authoritative subscription facts. The authenticated cabinet
  distinguishes confirmed access, fresh absence and unavailable evidence.
  The cabinet also shows cards for products returned by the user's paid-access
  or usage reads, even if the purchase list is empty or temporarily unavailable.
  Development quantities are explicitly SIMULATED and excluded from production usage reads.
  Configured-source usage shows actual counters/read time independently of access.
- Existing screens use the [DEV-1068 Bundle 3 theme and typography](DESIGN.md#current-baseline).
  DEV-1070 uses the shared cards, search and filters on both catalog surfaces.
  The header sign-in dialog and direct account page remain available.
  Demo business, metrics, availability and legal/privacy claims remain excluded from authority.
- Password-based registration, sessions, logout, and the existing
  `/[locale]/forgot-password`, `/[locale]/reset-password`, and
  `/[locale]/verify-email` flows. Region Resolver confirmation is not implemented.
- Product-page live review, explicit consent to draft legal terms, and
  continuation of the original held purchase. Bounded status polling observes
  saved preparation and release.
  In the same tab and session, the payment action opens the cabinet and starts
  the Widget after purchase verification. Opening the payment link in a new
  tab, visiting its URL directly or reloading that URL selects the purchase
  and requires a separate click in the cabinet to open the Widget. The UI
  distinguishes unknown from no purchase.
  One disposable SDK lifecycle replaces account/payment views and rejects late
  credentials after close, product/user change or logout. Purchase preparation
  and Widget outcomes alone grant no access.
- Canonical RU legal pages and generated registration acceptance copy.
- Versioned `ru` legal-document metadata and append-only acceptance evidence.
- One clean PostgreSQL first-install schema with configured-contour and legal
  bootstrap.
- Identity/session/legal and external-billing persistence follow the
  [current as-built schema](architecture/payment-portal-data-model.md).
  Billing tables start empty; explicit publication/customer/purchase flows own
  their writes. Source-catalog projection slots are inert.
- Static guards preventing restoration of the deleted direct-provider runtime,
  legacy Portal commercial/access schema, and `external_billing_accounts`.

The transitional pre-production `/auth-checkout` and `/payment-result`
surfaces under each locale were removed without redirects or compatibility
routes because they have no production compatibility obligation. Future
production changes require their own compatibility decision.

ANY-636 required no new Portal HTTP API and used frontend product presentation
metadata. ANY-664 supplies current catalog facts through the Portal API and
generated contracts over approved immutable mappings; auth and legal sources
retain their ownership. Any future Portal-owned web-consumed API
must start with backend Pydantic models, named OpenAPI components, repository
generation, generated TypeScript wire contracts, and the shared API transport
trust boundary under ANY-541.

## Planned

- Login/registration contour confirmation through Region Resolver.
- Isolated `eu` and `us` deployments, legal trees, operators, and selected
  external-billing integrations. Those are not implemented product surfaces.
- Remaining real-source acceptance and approved production sales/metering
  enablement. Step 9's current-version test-LBX checkpoint remains partial;
  historical positive QA does not establish live allowance delivery or launch.
- ANY-767 deployed billing journey, natural-renewal acceptance and production
  rollout.

## Product invariants

- A production instance serves one contour and does not know another contour's
  customers, users, legal records, or base URLs.
- Real purchase/payment and production enablement retain the approved Phase 0
  and human acceptance gates. An implemented browser flow is not runtime PASS.
- UI “not ready/unknown” does not establish no subscription, no access, or zero
  usage/quota. Authentication and email verification do not establish paid access.
- A browser return, Widget callback, webhook receipt, outbound request success,
  payment state, or operator input alone never activates paid access.
- Paid access may advance only from verified authoritative facts and the
  accepted provider-neutral derivation rules.
- This service never collects or stores card data. The responsible external
  payment boundary handles it.
- Legal drafts are not represented as counsel-approved documents.
- `document-summary` and `prompt-optimizer` were frontend presentation/route
  slugs in historical 4F, not authoritative technical IDs. Commercial
  reads use the configured backend's `product_id` through the Portal API.
  Commercial offers come from External Billing through approved mappings.
- Historical 4F discovery CTAs open product detail/account surfaces. ANY-709
  adds purchase preparation and verified payment in the cabinet. Product
  execution follows the separate paid launch flow.
- The current pricing placeholder is presentation only. The
  [planned Subscriptions page](#planned-portal-redesign) uses the same billing
  authority as product details. Published offer terms use the ANY-504 Step 6 Portal path;
  current sellability and genuine enablement retain the source/approval gates;
  ANY-709 implements Step 7 purchase/Widget behavior. Dated acceptance evidence
  belongs to ANY-709.

# RU AnyToolAI Portal — As-Built 4F Handoff

Status: authoritative implemented-product specification and deferred-step handoff
Last updated: 2026-12-28

This is the current implementation and its 4F history. For DEV-1041 work,
follow the [planned product changes](../PRODUCT.md#planned-portal-redesign)
and [new visual direction](../DESIGN.md#planned-visual-direction). The current
catalog layout, pricing placeholder and purchase-led cabinet can change in
those tickets. Preserve existing links, payment entry and access decisions.

The surface established by ANY-636 4F is a product-centric AnyToolAI Portal:
public product-first home, catalog/discovery, per-product pages,
presentation-only pricing navigation, direct account/auth entry, and an
authenticated cabinet whose primary content is brief cards for the user’s held
accepted purchases, plus one shared billing Widget and a full-catalog link.
Identity facts are compact supporting content. The repository remains
pre-production. ANY-709 adds optional FIO, explicit verified-email account
Widget viewing without an offer/subscription, immutable purchase consent and
request-driven preparation and recovery. The cabinet obtains fresh proof of the
original purchase before opening the shared payment Widget. ANY-715
adds embedded subscription reconciliation, GET-only recovery and audited
operations. ANY-765 adds committed paid-access reads and cabinet presentation.
ANY-766 implements delegated identity, consumer-scoped snapshot V3, durable
Kernel invalidations and recoverable paid browser launch. Step 15 adds actual
current/historical usage in the cabinet. Steps 16/17
supply focused local acceptance and build/install preparation. The
[active plan](../exec-plans/active/ANY-766-implementation-plan.md) records that scope.
ANY-664's v1 publication/DB-only catalog is historical. Current listing discovers
enabled products from configured technical sources. Details and review read
selected live LBX offers.
PostgreSQL retains immutable links and accepted purchases. The cabinet lists
owned held purchases independently of catalog availability, including unfinished
purchases for continuation. Real Kernel conformance/production enablement remain
gated. No catalog, prepared subscription or Widget outcome grants paid access.

This handoff preserves the completed ANY-636 implementation through Step 13,
with current catalog routes and Step 6 sources updated below. The former static
`document-summary` and `prompt-optimizer` presentation is historical 4F context,
not the current catalog identity or product source.
All thirteen steps are marked `done`, and the plan was moved to `completed` on
2026-10-08 at the user's explicit instruction. The completion record preserves
the historical verification evidence and the scope of the archival checks.
That archival records implementation completion, not a final CI or human
product/visual acceptance result. Current acceptance is tracked in ANY-636.

Only the `ru` contour is implemented. Ordinary UI routes support `en`, `fr`,
`it`, `de`, `es`, `ru`, and `pt`, with `ru` as the default locale. All use the
same contour and data plane; `/en` is a locale, not another contour. Canonical
legal content remains Russian and RU-only. Multi-contour architecture is
defined in [contours](../architecture/contours.md). Login/registration contour
confirmation through the separate Region Resolver remains planned.

## Current routes

| Route | Implemented purpose |
| --- | --- |
| `/[locale]` | Home C with the six tools, search and task filters |
| `/[locale]/products` | Short introduction and the same catalog |
| `/[locale]/workshops/freelancer` | Four tasks and the workflow from brief to delivery |
| `/[locale]/workshops/ai` | Two tasks and the workflow from a document to a prompt |
| `/[locale]/welcome` | About both workshops, static Brief Decoder example and links to the localized catalog |
| `/[locale]/products/[product_id]` | Prepared examples, instructions, public conditions and eligible account purchase links |
| `/[locale]/pricing` | Localized presentation-only not-ready state and home/products navigation |
| `/[locale]/account` | Sign-in, registration, product checkout, consent, preparation and explicit payment in the authenticated cabinet |
| `/[locale]/backend/authorize` | Sign-in and verified-email authorization for configured backend callbacks |
| `/[locale]/forgot-password` | Password-reset email request |
| `/[locale]/reset-password` | Password replacement from emailed reset link |
| `/[locale]/verify-email` | Authenticated email-verification flow |
| `/ru/privacy` | Personal-data policy |
| `/ru/consent-personal-data` | Personal-data consent |
| `/ru/offer` | Public offer |
| `/ru/cancellation` | Cancellation and refund terms |
| `/ru/cookies` | Cookie policy |
| `/ru/security` | Information security policy |

After a definitive `403 paid_access_denied`, Kernel opens the selected product
with `?from=paid-start-denied` (ANY-934). Only that marker together with
`404 catalog_product_not_found` from the selected commercial detail replaces
the page with `/[locale]/account?purchaseUnavailable=1&product=<encoded-id>#billing`.
The cabinet shows the translated notice and checks the original product for
a saved purchase even if another product is the only inventory item. This
redirect is independent of quota and session responses. A quota miss, an
ordinary catalog miss, an incomplete offer or a temporary error keeps the
description visible. The cabinet validates ownership and eligibility again.

`/` is the existing Accept-Language negotiation entry; explicit locale-prefixed
URLs remain authoritative. Other unprefixed application paths are not
implicitly localized. Legal paths have no invented locale alternates.

The transitional pre-production `/{locale}/auth-checkout` and
`/{locale}/payment-result` surfaces were removed without redirects or
compatibility routes because there is no production compatibility obligation
for them. This is not a permanent rule for future production route changes.

## Historical 4F composition and visual authority

The two-product presentation below records the ANY-636 handoff. ANY-664 replaces
its static catalog/detail content with published products and immutable terms
from the Portal API; the Bundle 3 visual authority and cabinet slots remain.

The approved ANY-539 RU Portal mockup was supplied and directly inspected as a
local input-only product/visual reference for the corrected 4F surface and its
final human comparison. It defined the 4F product hierarchy,
composition, density, palette direction, typography, surface treatment and
dashboard/card feel. It is not repository, commercial, runtime or legal
authority.

The evolved [Bundle 3](../design-system/bundle3/README.md) is the single
canonical implementation encoding of that target. ANY-636 Step 10 superseded
the previous mandatory purple/indigo glass+bento appearance with deep navy,
opaque flat dark-blue panels, thin blue borders, amber actions, compact radii
and spacing, and Plus Jakarta Sans. Step 11 applied that language across the
active Portal, including font loading through `next/font/google`. The subsequent
ANY-636 Cyrillic coverage correction uses Manrope for headlines and body text
across all seven locales because Plus Jakarta Sans lacks basic Cyrillic
U+0400–U+045F. Canonical tokens remain in
`docs/design-system/bundle3/tokens.json`; generated CSS and
shared rules remain the implementation authority, without a parallel theme or
the mockup's remote CSS import.

- The 4F home led with customer product value, account entry and discovery of
  two tools. The collection and product cards replaced the earlier
  readiness/system-fact composition.
- Catalog cards show product name, type, tagline and description, with a
  neutral detail action. Product type is presentation metadata, not proof of
  runtime availability.
- Each detail screen has a two-column hero and labeled schematic illustration,
  three product-specific supporting blocks, account/catalog navigation, and
  commercial/access/usage readiness slots. The illustration is explicitly not
  a working extension interface. No install, web-app or execution destination
  is fabricated.
- Pricing stays reachable by direct URL and shows a localized placeholder with
  localized metadata and safe home/products links. Its feature makes no API
  calls and displays no offers, prices, tariff names, billing periods,
  sellability, subscription/provider state or purchase controls.
- The authenticated cabinet places compact email/verification/logout context
  in a supporting rail. The primary workspace has one wide Widget, explicit
  purchase selection, and compact cards linking to product details. Responsive
  layouts stack the rail and workspace.

Mockup demo prices (`0/490/990 ₽`), providers such as CloudPayments, plan and
subscription values, renewal/payment controls, usage (`320/500`, `3/10`),
metrics (`200k+`, ten products, two releases/month), availability labels and
roadmap products are excluded from authority. Proposal Checker, Scope Guard,
waitlists and a fictional next product are not current Portal products.
Unsupported privacy, data-residency, legal-approval, performance and language
claims (including the demo's 52-language claim) are not imported. Canonical RU
legal source and existing operator details retain their own authority; legal
documents remain drafts.

## Primary journey and account states

1. Guests and signed-in users open the same six cards on Home C and the
   catalog. Each card opens local details. A complete offer links to product
   checkout. A known hold links to that exact purchase in the cabinet.
   The logo returns home. The header lists the Freelancer and AI workshops
   before the fixed `https://anytoolai.ru/ru/blog` link, language and account
   controls. A disclosure groups them at widths up to 1100px. The current
   workshop is underlined and marked with `aria-current="page"`. The footer
   lists both workshops after the catalog and before Blog. The six Russian
   legal links remain separate.
2. A signed-out user signs in or registers directly on `/[locale]/account`
   through the existing `AuthForm`. The header sign-in modal remains available.
3. Registration requires explicit, initially unchecked personal-data and offer
   confirmations using generated canonical RU acceptance text and legal links.
4. The authenticated cabinet shows the user's held accepted purchases,
   including unfinished purchases that can be resumed. Products returned by
   paid-access or usage reads also have cards, even when absent from the purchase
   list. Cards link to product details. A separate link opens the full catalog.
   The account panel shows the email and `email_verified` status, offers
   verification and resend actions when needed, and provides logout.
5. A user can request a password-reset email, replace the password through the
   existing reset flow, and complete authenticated email verification.
   Registration and resend from a product checkout include its ID in the
   localized verification link's fragment. After explicit confirmation the
   mail tab returns to that product in the cabinet and checks for a saved
   purchase. The original tab can recheck verification and keeps any Kernel
   unavailability notice. Older links keep the ordinary verification flow.
6. A product shows a new-sale price only when the selected current offer
   includes a confirmed usage allowance or a complete one-time package.
   A verified buyer reviews and accepts terms in the localized cabinet.
   The cabinet resolves the chosen product or exact
   purchase and checks pending status for a bounded period. A prepared
   product's continuation link selects that purchase. Only an explicit
   payment action in the cabinet opens its account-wide billing Widget.
   While the Widget loads, the cabinet displays the product and
   the verified agreement and seller for the selected purchase. The Widget can
   offer payment on other agreements in the same account.
   The buyer checks the agreement number and selects the displayed agreement
   before paying. Accepted terms and purchase history remain immutable in
   PostgreSQL. ANY-765 displays committed paid access and purchased simulated
   limits through authenticated local `GET /api/paid-access`. Confirmed absence
   and unavailable evidence remain distinct; actual usage/remaining quota is read
   independently from the saved backend owner through `/api/paid-usage`. Expired
   unprocessed deadlines refuse the read until the worker
   commits a reduction. Preparation and Widget callbacks never confirm access.
   No product-execution URL, plan badge or usage progress is invented.

   When the Widget opens for a selected purchase awaiting first activation,
   ANY-951 immediately shows “Checking activation of your package” above the
   checkout. The visible cabinet refreshes local paid access every two seconds
   during the five-minute wait. The first return after leaving the cabinet
   triggers an immediate read and gives the buyer 30 more seconds of fast
   refreshes if less time remains. The summary shows the full package as soon
   as local paid access confirms it for that purchase. At expiry it shows
   “Activation has not been confirmed yet” and resumes ordinary 30-second
   refreshes while visible. The product card also reflects the backend
   activation status from ANY-897. See the
   [cabinet paid-access runbook](../engineering/ANY-709-billing-runbook.md#authenticated-cabinet-paid-access-read).

Account state is frontend component state: loading, signed out, session error
with retry, or authenticated. Missing or expired sessions lead to the direct
auth form when the account checks the session. Transient session failures offer
retry. If billing confirms a session refusal while the cabinet is open, the
cabinet closes the Widget and offers a session recheck. Authentication and email
verification facts do not establish paid access.

UI “not ready/unknown” is not evidence of no subscription, no access, or zero
usage/quota. The Portal cannot render guessed commercial values, access results,
usage, or remaining allowances. A browser return, Widget callback, webhook,
outbound success, or payment state alone never grants paid access.

## UI/data ownership and ANY-504 handoff

The target authority chain remains
[ADR 0005](../architecture/decisions/0005-external-billing-boundary.md), the
accepted [External Billing Boundary Design](../superpowers/specs/2026-09-15-external-billing-boundary-design.md),
and the accepted
[Portal ↔ Kernel Access Contract Design](../superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md),
in that order. Their historically named “Payments Portal” component corresponds
to this Portal backend boundary. Those accepted records retain their original
names and ownership decisions.

| UI/data concern | Authority and current source | 4F state / deferred handoff |
| --- | --- | --- |
| Email and authenticated identity | Portal; generated `SessionUserResponse` from `/api/auth/session` and auth responses | Render the returned facts now |
| Registration, sign-in, logout, verification, recovery | Portal; existing generated auth contracts and shared auth transport/forms | Reuse now; no billing/access inference |
| Legal pages, links, registration acceptance | Portal identity/legal boundary and canonical RU legal source; existing legal runtime and generated legal assets | Preserve now; legal documents remain drafts |
| Product discovery and detail content | Portal owns the six presentations. Its API discovers enabled products and reads selected live LBX offers. PostgreSQL retains links and history. | The configured technical source owns commercial `product_id` values. Locale catalogs own the public copy and examples. |
| Technical capability manifest and commercial catalog, tariffs, prices, periods, sellability | Each backend owns its technical capabilities. External Billing owns commercial truth. Portal stores immutable approved bindings and terms. | ANY-664 delivered historical v1 source reads/publication. ANY-709 Step 1 adds direct links, enabled-product discovery and live selected offers; genuine Kernel enablement remains gated; ANY-709 now supplies purchase admission |
| Purchase/payment Widget entry | External Billing with Portal orchestration and generated contracts | Product details link to the cabinet, which owns review, consent and preparation and verifies the selected purchase before opening payment |
| Subscription/billing state | Step 7 preparation/history plus ANY-715 authoritative normalized observations with finite source trust | Preparation establishes purchase readiness. Reconciliation supplies subscription facts for paid-access derivation |
| Provider reconciliation/recovery | ANY-715 embedded polling, GET-only recovery/inventory and provider-free deadlines over authoritative External Billing reads | Polling is the default. ANY-951 adds an [opt-in LBX first-activation webhook](../engineering/billing-background-operations.md#lbx-first-activation-webhook) that advances the existing reconciliation queue. |
| Confirmed paid-access state and delivery | ANY-765 committed provider-neutral projection from shared authoritative observations | Local authenticated cabinet read, ANY-766 snapshot V3 and durable invalidation delivery implemented; Step 16 supplies focused paired local acceptance |
| Actual usage and remaining quota | Each saved backend owner retains persisted usage; Portal `/api/paid-usage` selects and validates readback | ANY-766 Step 15 displays actual current/historical counters and read time; unobserved/unavailable states contain no invented counters |

The Portal owns identity/legal, the billing anti-corruption, observation/projection,
reconciliation/recovery, local paid-access projection and revisioned Kernel
invalidation delivery. External Billing
owns commercial truth and lifecycle. Each product backend owns technical product and
metric identity, durable actual usage, and quota enforcement. Workflow
execution and artifacts also remain outside this repository.

Provider-dependent LBX semantics, Widget behavior, paid-access derivation, and
launch remain gated on Phase 0 PASS under ANY-504, with evidence owned by
ANY-634. This handoff adds no provider semantics or later-step implementation.
Historical 4F introduced no provider I/O and changed no backend behavior,
persistence, migrations, or contracts. ANY-664 adds the Step 6 producer for
immutable mapping revisions. ANY-709 adds purchase UI/preparation.
ANY-715 adds operating reconciliation/recovery.
ANY-765 adds committed paid projection and cabinet reads. ANY-766 implements
snapshot/invalidation transport, Kernel paid admission and recoverable paid
browser launch and current/historical cabinet usage. Steps 16/17 supply focused
local acceptance and build/install preparation; full and remote/live acceptance
remain ANY-767 work. See the
[purchase runbook](../engineering/ANY-709-billing-runbook.md) and
[current billing operations guide](../engineering/billing-background-operations.md).

### Stable integration surfaces for parent ANY-504 Steps 6–10

Parent steps populate the existing Portal/product/cabinet slots rather
than redesign the main shell, catalog, product pages or cabinet. The slots are
frontend-local view composition, not new wire DTOs, domain entities or stored
business facts. Their owning steps must supply authoritative data/actions:

1. **Step 6 — commercial facts:** ANY-664 implements live source validation,
   restricted immutable mapping publication and DB-only catalog browsing.
   That is the historical Step 6 baseline. ANY-709 replaces file approval and
   DB-only browsing with direct links/current offers. Kernel owns its product IDs.
   Genuine conformance/enablement remain gated. The current Pricing page
   is a placeholder. External Billing owns commercial truth throughout the redesign.
2. **Step 7 — purchase/Widget:** populate the existing per-product action areas
   and relevant offer presentation with approved purchase entry and Widget
   orchestration. ANY-709 implements these controls with original-intent
   recovery and customer-wide payment presentation. Step 6 facts alone do not
   implement purchase or confer paid access. Delivery evidence belongs to ANY-709.
3. **Step 8 — reconciliation/recovery:** ANY-715 supplies persisted authoritative
   facts, recovery and operator diagnostics. ANY-765 derives and exposes a
   separate committed projection through its own generated API contract.
   UI returns, callbacks, webhooks and outbound success are signals,
   not commercial or paid-access authority.
4. **Step 9 — paid access:** ANY-765 populates each product's access slot from
   the committed provider-neutral projection through the generated authenticated
   read contract. Purchased simulated limits are separate from usage/remaining
   quota. Authentication or email verification never substitutes for paid facts;
   ANY-766 supplies snapshot/invalidation transport; real-provider acceptance
   remains separate.
5. **Step 10 — usage/quota:** populate each product's usage/quota slot from
   actual Platform Kernel usage and remaining-quota facts. Kernel retains
   durable usage and quota enforcement; no guessed zero, allowance or progress
   value may fill a missing source.

Step 9 current-version live acceptance remains partial. Parent Step 10 (ANY-766)
has implemented the server identity/access/delivery boundary and recoverable paid
browser launch and cabinet usage; focused joint local acceptance and build/install
preparation are complete in the agreed scope. Parent Step 11 (ANY-767) owns the
deferred full matrix, remote/live acceptance and production rollout.
Step 7 acceptance and review status are recorded in ANY-709.
Provider-dependent semantics and launch retain the Phase 0 gates. No step may
treat an unavailable source as “no subscription”, “no access”, a default/free
plan or `0/N` usage.

## Product presentation and API boundary

DEV-1070 uses the [shared registry](../../apps/web/src/features/catalog/presentation.ts)
in this order: Brief Decoder, ProposalAI, Client Update Writer, Acceptance
Builder, Document Summary and Prompt Optimizer. Category totals cover all
six tools. A trimmed case-insensitive search matches the localized name,
subtitle and description joined with spaces within the selected category. Search lasts for the current
mount. The URL keeps `category=analysis`, `client_texts`, `documents` or
`prompts` via history replacement, preserving other parameters and fragments.
Missing or unknown categories show all tools. Clearing the category removes
that parameter. Partial data, loading and retryable errors are independent of
empty search results. The list supplies no prices or usage.

DEV-1071 links each card's workshop label to the start of its localized
workshop. Search and category stay on the discovery page. The first four tools
belong to the Freelancer workshop and the last two to the AI workshop. Both
pages use the registry without fetching commercial data. Selecting a task
focuses and highlights just its card, leaving the URL and list intact. Tab
reaches Open. Following the current workshop link in the header or footer
clears selection and returns focus to the heading at the top.

Both the card and the numbered workflow link to the same localized product
description for guests and signed-in visitors. Users copy any material
between tools themselves. No navigation action starts generation or purchase.

DEV-1089 stage 1.4 serves each description with product-specific metadata,
a catalog link and a workshop link. The four web tools link to the local
example. The [registry](../../apps/web/src/features/catalog/presentation.ts)
also owns the two Chrome Web Store links. Following one opens the listing on
request. The user installs and opens the extension in Chrome on a computer.
PromptTune links directly to `/[locale]/products/prompt_optimizer` without
a query or fragment. Its authorization flow stays separate.

| Product | Prepared examples | Next description |
| --- | --- | --- |
| Brief Decoder | Bakery website brief and questions | ProposalAI |
| ProposalAI | Yoga studio proposal | Client Update Writer |
| Client Update Writer | Update, reply and advance request | Acceptance Builder |
| Acceptance Builder | Draft criteria and check a partial delivery | Brief Decoder |
| Document Summary | Article about a support pilot, summarized in three points | Prompt Optimizer |
| Prompt Optimizer | Improve a prompt for a course announcement | Document Summary |

[Copy](../../apps/web/src/features/catalog/ProductExamples.tsx) writes the
active result with paragraph breaks and list markers. Advice and explanations
stay outside the copied text. A live message confirms success or explains
manual copying. The examples work offline from product and billing APIs once
the page loads. They never submit content to a model. The single next card
opens a localized description without transferring data.

Document Summary describes articles and PDFs in Chrome's side panel across
Home, the catalog, About, the AI workshop and product pages. The pilot figures
belong to that example alone. There is no promise of a fixed output length,
task extraction or TXT uploads. Workspace execution, balances and subscription
management remain later work.

DEV-1089 keeps public conditions identical for guests and signed-in users.
The five supported tools read `GET /api/catalog/free-quota/{product_id}`
independently of commercial detail. Confirmed terms show the source count,
scope and renewal. An explicit lack of policy omits the quota line. A legacy
source or failed read offers a separate retry. The privacy link always opens
the Russian draft at `/ru/privacy`. The provisional `document_summary` page
shows a quota placeholder and skips quota, commercial and purchase reads.

Known details retain their example and catalog link on a missing product.
For a verified session, an independent current-purchase lookup takes
precedence over new sales. While this lookup is unresolved, public terms
remain visible. A failed lookup offers retry. A held purchase links to
`/[locale]/account?purchase=<id>#billing` even during a catalog outage.
A new sale links to `/[locale]/account?product=<encoded-id>#billing`.
Known tools show the applicable action next to the example or store link
in the hero. Other IDs use the
[technical source](../contracts/product-backend-api/README.md#implemented-step-11-technical-sources-and-history)
and current LBX terms. Additional IDs remain accessible by direct URL.
The former `document-summary` and `prompt-optimizer` slugs are historical.

For DEV-1089, `CURRENT_OFFER` confirms commercial evidence only. On the detail
route, a new sale requires the requested commercial product and exactly one
complete branch of the selected offer.

- A periodic offer includes `offer.periodic.quantity` (a safe integer, including
  zero) and `unit` for the existing `period`. The selected v3 or v4 publication
  must match the configured source's enabled product, metric and unit. LBX
  `commercial_quantity` counts billing services separately from usage.
- A one-time package retains its name, exact one-off amount, positive quantity
  and unit. It has no recurring allowance or renewal language.

A price-only legacy response, a simulated periodic allowance or incomplete
terms leave new purchasing unavailable. A temporary failure offers a retry.
Fresh review checks the product, published technical offer, mode, provenance
and confirmation digest before displaying unchecked consents. A definitive
pre-pin refusal clears those consents and requires a current-purchase check,
a refreshed offer and explicit review. An uncertain submission keeps its
original key, payload and consents for an explicit retry. The cabinet hides
the language menu while a confirmation is in flight or unresolved, including
during account viewing and recovery. An empty current-purchase response
leaves the confirmation unresolved. The menu returns once all pending
confirmations are resolved or the session ends. A saved purchase retains
its accepted terms and recovery actions even when the current offer disappears.

The cabinet's [paid access control](../../apps/web/src/features/billing/PaidProductAccess.tsx)
offers a launch for a confirmed grant when the
[Kernel launch helper](../../apps/web/src/shared/config/kernel-web.ts) has a
valid web host and recognizes the product. It supports `brief_decoder`,
`proposal_ai`, `client_update_writer` and `acceptance_builder`. Other products
need their own verified launch destinations. A catalog entry alone supplies
neither a launch nor permission to execute.

ANY-636 required no new Portal HTTP API. Its authoritative server facts
were available through existing generated auth contracts and canonical legal
flows/assets, or frontend presentation metadata. ANY-664 adds generated Portal
catalog contracts; there is no handwritten frontend server-fact contract.

Every future Portal-owned web-consumed API follows ANY-541:

```text
backend Pydantic request/response models
  → durable named OpenAPI components
  → repository generation
  → generated TypeScript wire contracts
  → shared API transport trust boundary
  → endpoint adapters
  → feature/UI and local view state
```

Generated contracts do not transfer External Billing or Kernel data ownership
to the Portal. Missing authoritative backend facts cannot be replaced with
frontend DTOs, mock billing data, or guessed business states.

The final ANY-541 trust rule remains as built: successful same-service JSON is
read as `unknown` and trusted exactly once in the private
`decodeSuccessfulResponse<T>` in `shared/api/transport.ts`. Endpoint adapters
reuse `getJson<T>` / `postJson<T>` with generated TypeScript response types.
Pydantic/FastAPI owns runtime structural validation; generated TypeScript owns
compile-time wire shape. Malformed successful JSON syntax becomes
`ApiContractError`. There is no browser structural re-validation, Zod response
schema or feature-local JSON cast authority.

## Preserved legal, locale, and UI constraints

- Evolved Bundle 3 remains the design system for the public Portal and cabinet.
- Ordinary UI copy retains exact seven-locale key and ICU-signature parity;
  canonical RU legal titles, bodies, versions, paths, and acceptance text stay
  source-owned.
- Legal links and operator details remain in the footer. Required registration
  acceptances are never preselected, and legal pages remain drafts rather than
  counsel-approved documents.
- Reset and verification fragment tokens remain in their current client-only
  flows, are removed from the address bar, and are not persisted or logged.
  Locale navigation does not carry those tokens.
- External Billing owns the payment flow and commercial lifecycle. Card data
  stays within the external payment boundary. The Portal derives paid access
  from authoritative subscription evidence. The public payment-method list is
  empty.

## Final verification and intent/DoD evidence

The ANY-636 final review used ANY-539/ANY-504 4F as its visual and behavioral
reference. For redesigned screens use the [DEV-1041 verification handoff](../DESIGN.md#implementation-and-test-handoff).

The manual verification commands and human acceptance checklist are retained
in the completed [ANY-636 Step 13](../exec-plans/completed/ANY-636-implementation-plan.md#step-13--correct-the-4f-handoff-re-run-final-review-and-close-any-636)
for traceability and future regression checks.
The ordinary Playwright configuration excludes `react-runtime.spec.ts`, even
when named in the focused route command. Also run the existing canonical
`npm run test:e2e:react-runtime` command to cover that required surface.

Existing acceptance coverage is owned by
[`public-routes.spec.ts`](../../apps/web/e2e/public-routes.spec.ts),
[`portal-ru.spec.ts`](../../apps/web/e2e/portal-ru.spec.ts) and the account/auth
component and focused auth/legal/locale/runtime suites. It covers product
composition, honest per-product states, retired routes, provider/removed-API
boundaries, keyboard focus, accessibility and mobile overflow. This describes
coverage, not a new passing test result.

The route suite writes full-page desktop/mobile screenshots under
`.harness/playwright-results`, including home, catalog, pricing, both product
pages and signed-out account. The Portal suite adds authenticated account
screenshots for verified/unverified email and the 390×844 discovery/auth
journey, with visual-review context naming the RU HTML reference. Account
screenshots use synthetic auth fixtures; they prove composition, not commercial
or paid-access facts. React runtime evidence uses the separate
`.harness/playwright-react-runtime-results` and report directories.

The original Step 13 documentation pass reviewed current source and existing
representative screenshots and aligned this documentation; that pass ran no
verification or formatting commands. The plan and all steps were subsequently
marked `done` at the user's instruction. See the completion record for checks
performed during archival; it does not assert new browser results or an
undocumented human screenshot comparison. The 4F checklist called for comparing
`/ru`, `/ru/products`, both product pages and authenticated `/ru/account`
against the navy and amber reference.

The subsequent 2026-10-08 final-review fix pass completed fresh local
verification: `npm run check:fast`, `RUN_E2E=true npm run check` (including 57
PostgreSQL and 122 browser tests), the separate React runtime suite (2 tests),
and the workflow evidence validator passed. The dated
[final-review record](../exec-plans/completed/ANY-636-implementation-plan.md#final-review-fixes-and-verification--2026-10-08)
contains exact commands, coverage, environment limitations and the human
checklist. The input-only HTML is removed from the local tracked contents and
preserved unchanged outside the repository; its deletion is not yet published.
**Final acceptance remains pending:** the required remote CI must pass on the
head containing these fixes, and the user must explicitly accept the
desktop/mobile product and visual result. Agent screenshot inspection and a
completed implementation plan do not provide that approval.

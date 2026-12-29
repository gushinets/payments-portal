# DEV-1070 — Home C, shared catalog, navigation and About page

## Final Expected Outcome

[DEV-1070](https://linear.app/paveldik/issue/DEV-1070/etap-12-glavnaya-c-katalog-navigaciya-i-stranica-o-servise) delivers stage 1.2 of the [DEV-1042 Portal redesign](https://linear.app/paveldik/issue/DEV-1042).

Guests and authenticated users can discover all six tools, combine search with task filters, inspect an example and open the selected product. The same journey works on desktop and mobile, including when commercial information is incomplete or unavailable.

The header provides localized navigation, language selection, existing authentication and account access. The footer introduces a localized About page explaining both workshops.

The implementation belongs to `payments-portal`. The plan is stored in `docs/exec-plans/active/DEV-1070-implementation-plan.md`.

## Current State and Dependencies

### Implementation baseline

- Planning baseline — DEV-1068(`34afb569`), including the shared UI Kit and the latest consent-link contrast fix. The working tree was clean before creating `DEV-1070` from this revision.
- [DEV-1068(#221)](https://github.com/gushinets/payments-portal/pull/221) remains open according to Linear. Local `main` contains DEV-1043(`ca3f4c40`) and lacks the new discovery components.
- **Agreed branch strategy.** The predecessor was open when `DEV-1070` was created from `DEV-1068`. Recheck the predecessor before implementation. Do not duplicate the UI Kit. Review subsequent predecessor changes before integration.
- Preserve the existing Kernel configuration changes and the shared local runtime.

### Requirements and design precedence

The December 23 decisions in DEV-1042 and the approved DEV-1070 requirements supersede conflicting product behavior in DEV-1041 and earlier documentation.

Use the [December 19 archive from DEV-1039](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692).

SHA-256 `40603c8179a4c4966a3477a685d9f8dfa3e0e26eace7e5c33282d3943bb954f1`

Read `changes-2026-12-19.md` and compare the rendered references.

| Reference | Purpose |
|---|---|
| [Home C](http://127.0.0.1:30078/index.html?home=c&guest=1&lang=ru) | Introduction, catalog composition and responsive layout |
| [Catalog](http://127.0.0.1:30078/tools/catalog/) | Search, categories and product cards |
| [About](http://127.0.0.1:30078/tools/welcome/) | Service introduction and static example |
| [All mockups](http://127.0.0.1:30078/pages.html) | UI Kit and related screens |

Repeat the update check required by `docs/DESIGN.md` if implementation begins later. Record the date, version and impact of any changes.

### Verified baseline

On December 23, 2026, the existing Portal and mockups were compared in Chromium at 1280×600 and 390×844.

- All seven local runtime processes are running.
- The commercial catalog returns five products with `completeness=complete`. List entries contain `DETAILS_REQUIRED` and no offer.
- All five detail responses report `OFFER_INCOMPLETE / lbx_not_configured`.
- Document Summary returns `404 catalog_product_not_found`.
- Local API and browser integration checks passed during ticket preparation.
- The localization contract and 152 tests across seven relevant component suites passed on the unchanged DEV-1068 checkout.

These results establish the starting point. The implementation requires fresh acceptance evidence.

## Architecture and Decisions

### Shared product presentation

Maintain one typed presentation registry under `apps/web/src/features/catalog`. Reuse the existing locale catalogs for names, subtitles, descriptions and examples.

| Product key | Workshop | Category |
|---|---|---|
| `brief_decoder` | Freelancer | `analysis` |
| `proposal_ai` | Freelancer | `client_texts` |
| `client_update_writer` | Freelancer | `client_texts` |
| `acceptance_builder` | Freelancer | `analysis` |
| `document_summary` | AI | `documents` |
| `prompt_optimizer` | AI | `prompts` |

Preserve this display order. Associate each entry with its existing Bundle 3 accent, icon and translation keys.

Use `document_summary` exclusively as a presentation key and Portal route until its owner confirms the commercial identity.

### Data ownership

- Portal owns the six public presentations and their localized content.
- The existing catalog API supplies commercial availability and offer information.
- LBX remains authoritative for commercial terms. Portal remains authoritative for paid access. Product owners remain authoritative for usage.
- Reuse generated API contracts and `shared/api/catalog.ts`. Preserve anonymous catalog requests and existing transport behavior.
- Keep the public selection at six products. Additional API products retain their existing direct detail routes.
- Avoid per-card detail requests, speculative price calculations and additional account or usage requests.

The registry does not authorize purchases or launches. Preserve ADR 0005 and the existing live-source commercial admission rules.

### Public interface

| Route | Stage 1.2 behavior |
|---|---|
| `/[locale]` | Home C with the complete catalog |
| `/[locale]/products` | Short introduction and the same catalog |
| `/[locale]/products/[product]` | Existing detail route with a short presentation for known tools |
| `/[locale]/welcome` | New localized About page |
| `/[locale]/pricing` | Existing direct route remains available |
| `https://anytoolai.ru/ru/blog` | Fixed external destination in every locale |

Use `/[locale]/welcome` as the new route, following the mockup's naming and Portal's existing localization conventions.

No backend API, database, dependency, authentication or infrastructure changes are required.

## Sequential Implementation Steps

### Common execution rules

All steps belong to one intended DEV-1070 PR. Paths and commands are relative to `payments-portal` unless stated otherwise.

Every execution prompt below incorporates these rules.

- Read the root and applicable subtree `AGENTS.md`, `ARCHITECTURE.md`, `docs/DESIGN.md`, `docs/engineering/AGENT_WORKFLOW.md`, `docs/engineering/TESTING.md` and `docs/engineering/CODING_CONVENTIONS.md`. Follow Bundle 3 and the installed Next.js documentation.
- Use the approved prepared branch. Defer dependent changes if the required base or preceding step is missing.
- Assess existing assertions before editing. Preserve coverage of unchanged behavior and update expectations affected by approved requirements.
- Maintain all seven locales, ICU signature parity, locale-aware navigation, canonical RU legal content and the existing client message boundaries.
- Keep source files within the existing 500-line architecture limit. Use the shared token system and existing CSS organization.
- Investigate failures and discrepancies independently. Resolve routine issues within scope, fix introduced failures and rerun affected checks. Ask only about unresolved consequential decisions, continuing independent work.
- Report behavior, changed files, passed, failed and skipped checks, reasons, acceptance impact, limitations and remaining manual QA.
- These prompts grant no permission for installation, branch changes, staging, commits, pushes, merges, rebases, changes to other working trees, external mutations or production operations. Follow the user's data and network restrictions.

Choose the smallest relevant checks during each step. The web boundary suite includes the standalone i18n test. Use the latter for quick feedback when editing translations.

```bash
node --test apps/web/tests/i18n-contract.test.mjs
npm run test:boundaries:web
npm run typecheck:web
npm run lint:web
npm run architecture:check
```

Use the repository's existing Python environment for commands requiring Python.

### Step 1. Establish shared product presentation and working detail destinations

**Expected result**

All six product URLs provide a useful localized destination for guests and authenticated users before the new catalog is connected.

**Implementation**

1. Establish the shared registry and category definitions. Reuse applicable existing `Catalog.products` translations and complete the seven locale catalogs.
2. Supply the same localized name, purpose and short result example to the future cards and existing product-detail route.
3. Extend `ProductDetail` and `ProductDetailContent` to display this information independently of the commercial request. Retain the localized back-to-catalog link.
4. Keep the existing `CatalogPreviewClient` detail request, status handling, retry behavior and protection against stale responses. Separate known presentation fallback from unknown-product behavior.
5. Preserve `ProductBilling`, current offer verification, exact monetary formatting, purchase recovery and existing payment continuation. Suppress misleading purchase invitations when no offer is available. Do not initiate commercial purchase handling using the provisional Document Summary identity.

**Required behavior**

| Situation | Expected behavior |
|---|---|
| Known product with a confirmed commercial ID and a current offer | Presentation, verified commercial information and existing purchase flow |
| Known product without an offer | Presentation remains readable, no actionable new purchase |
| Known product missing from the commercial catalog | Presentation and back link remain available |
| Document Summary returning 404 | No unavailable-product message or purchase invitation |
| Document Summary returning HTTP 200 with `CURRENT_OFFER` before its owner confirms the commercial ID | Show the presentation and back link only. Ignore the offer and keep the provisional key out of billing. |
| Temporary detail failure | Presentation, commercial-data error and retry |
| Previously saved purchase | Existing recovery remains usable despite an unavailable current offer |
| Unknown product key | Existing dynamic detail and error behavior |
| Kernel `?from=paid-start-denied` with catalog 404 | Preserve `/[locale]/account?purchaseUnavailable=1` redirect |

Keep the PromptTune purchase entry exactly `/[locale]/products/prompt_optimizer`, without query parameters or fragments.

Opening a product never starts generation, consumes quota, submits a purchase or redirects to an extension store.

**Verification**

Extend the existing catalog and purchase component tests. Include known and unknown 404 responses, temporary failures, delayed responses, guest prompts, existing purchases and the marked Kernel entry.

For guests and authenticated users, simulate a detail response with `product_id=document_summary` and a current offer. Verify that no price or purchase invitation appears and no purchase lookup, review or confirmation uses this key. Verify the same offer still enables the existing flow for a product with a confirmed ID.

```bash
npm --workspace @anytoolai/web run test:components -- \
  tests/components/CatalogPreview.test.tsx \
  tests/components/CatalogTransport.test.ts \
  tests/components/any709-step4.test.tsx
```

Run the affected `catalog-preview.spec.ts` and `any709-purchase.spec.ts` journeys against an isolated test stack. Retain exact money, period anchors, source provenance and previously saved purchase coverage.

**AI execution prompt**

> Implement only Step 1 of DEV-1070 in payments-portal on the prepared DEV-1070 branch containing DEV-1068. Read this plan, its Common execution rules and the applicable project instructions. Establish the six-product presentation registry and seven-locale content. Integrate it into ProductDetail, ProductDetailContent and CatalogPreviewClient while preserving ProductBilling, existing purchase recovery, anonymous transport, unknown IDs and the Kernel paid-denial redirect. Treat document_summary as a presentation-only identifier. Complete the Step 1 behavior matrix and tests. Leave catalog page composition, navigation and full descriptions to later steps. Apply all common investigation, permission, verification and reporting rules.

**Proposed commit**

`DEV-1070 - Add shared tool presentation and preserve product detail availability`

### Step 2. Build Home C and the shared searchable catalog

**Expected result**

The home page and dedicated catalog share one functional discovery experience with six stable cards.

**Implementation**

1. Replace the existing home hero, account CTA and collection preview with the complete Home C introduction, including the approved free-runs statement.
2. Keep a separate short heading on `/[locale]/products`.
3. Compose the shared catalog from Step 1 and the existing `ProductGrid`, `ProductCard`, `SearchField` and `CategoryFilter`.
4. Place the plain workshop label above each card. Use one localized Open link with an accessible product-specific name. Keep the visual example compact and the complete example readable on the detail page.
5. Retain the two-column layout above 860px and one column at narrower widths. Ensure workshop labels do not break card stretching or action alignment.
6. Use one catalog list request per mounted catalog and explicit retry. Keep the presentation available during loading and commercial failures.

**Search and URL behavior**

- Match trimmed, case-insensitive queries against localized names, subtitles and descriptions.
- Combine search and category using intersection.
- Derive category from the validated `category` parameter. Missing or unknown values select All.
- Follow the mockup's `replaceState` behavior, preserving unrelated query parameters and fragments. Use Next.js-compatible `useSearchParams` within an appropriate Suspense boundary.
- Keep search text within the mounted catalog. Changing category retains the query. Clearing search retains the category.
- Display category totals from the six-product registry. Announce result changes accessibly.

**Commercial source states**

| API state | Catalog behavior |
|---|---|
| Loading | Six presentations and a loading indication |
| Complete with five, fewer or zero products | Six presentations |
| Complete with all six products | Six presentations without duplicates |
| Partial | Six presentations and a partial-data notice |
| Failed | Six presentations, clear error and retry |
| Search returns no matches | Dedicated empty-search state independent of source status |

Do not display prices, usage bars or reserved commercial space without authoritative information. The current list endpoint provides no available prices.

**Verification**

Add mounted tests for registry order, matching, category restoration, search clearing, source completeness and retry.

Update `CatalogPreview.test.tsx` and `catalog-preview.spec.ts` where the old list behavior is superseded. Preserve commercial formatting assertions on the detail surface and direct navigation coverage for dynamically published IDs.

Update the affected home expectations in `portal-ru.spec.ts`, `public-routes.spec.ts`, `locale-routing.spec.ts` and `portal-font.spec.ts`. Keep rendered-font assertions meaningful after replacing the original hero.

In `portal-ru.spec.ts`, exercise the real card destinations `/ru/products/document_summary` and `/ru/products/prompt_optimizer`. Keep the hyphenated paths only as unknown-ID cases. With the existing catalog 404 fixture, verify the known products retain their presentations and the guest sees no purchase invitation.

```bash
npm --workspace @anytoolai/web run test:components
npm run test:e2e -- catalog-preview.spec.ts portal-ru.spec.ts \
  public-routes.spec.ts locale-routing.spec.ts portal-font.spec.ts
```

Prove the following on both catalog entry points.

- Category counts are 6, 2, 2, 1 and 1.
- `?category=prompts` survives reload and shows Prompt Optimizer.
- `Proposal` under client texts returns only ProposalAI.
- Clearing the query restores both client-writing tools.
- Each card leads to its expected localized Step 1 destination.
- Filtering generates no additional commercial requests.

**AI execution prompt**

> Implement only Step 2 of DEV-1070 on the prepared branch after Step 1. Follow this plan's Common execution rules, apps/web/AGENTS.md and Bundle 3. Replace the existing home and products list composition with the December 19 Home C and shared six-tool catalog. Reuse the Step 1 registry, ProductGrid, ProductCard, SearchField and CategoryFilter. Implement localized search, category URL synchronization and independent commercial-source states exactly as specified. Preserve dynamic detail routes, commercial precision tests and card destinations. Cover all source and filtering scenarios with mounted and browser tests. Do not implement workshops, account changes or billing behavior. Apply the common investigation, verification, permission and reporting rules.

**Proposed commit**

`DEV-1070 - Build Home C and the shared searchable six-tool catalog`

### Step 3. Replace header navigation and introduce the mobile menu

**Expected result**

Desktop and mobile users can return home, open the external blog, change language and use existing authentication or account access.

**Implementation**

- Update `SiteShell` and `HeaderNavigation` with the icon-bearing localized logo and fixed external Blog link.
- Remove Products and Pricing from the header. Keep both direct routes functional.
- Follow the mockup's 1100px menu breakpoint. Preserve the independent 860px catalog breakpoint.
- Reuse a single mounted `HeaderAccount` and `LocaleSwitcher` across responsive layouts. Avoid duplicate session subscriptions and competing authentication dialogs.
- Use a semantic disclosure button with `aria-expanded`, `aria-controls` and localized open/close labels.
- Keep closed menu actions outside keyboard traversal. Close the disclosure on navigation and Escape, restoring focus appropriately.
- Preserve guest authentication, verification, session recovery, authenticated account navigation and language-switching restrictions on legal and reset-confirmation pages.
- Keep workshop and subscription navigation deferred.

**Verification**

Update `HeaderNavigation.test.tsx`, `HeaderAccount.test.tsx`, `LocaleSwitcher.test.tsx` and `header-responsive.spec.ts`.

Adapt browser helpers and direct header interactions to open the mobile menu before locating hidden actions. Keep direct access on desktop. Cover password recovery in `password-reset.spec.ts`, login availability after local sign-out in `account-logout.spec.ts` and opening the login dialog in `react-runtime.spec.ts`. Retain authentication keyboard, cross-tab session, verification and focus-restoration coverage.

```bash
npm --workspace @anytoolai/web run test:components -- \
  tests/components/HeaderNavigation.test.tsx \
  tests/components/HeaderAccount.test.tsx \
  tests/components/LocaleSwitcher.test.tsx

npm run test:e2e -- header-responsive.spec.ts locale-routing.spec.ts \
  auth-keyboard.spec.ts auth-legal-links.spec.ts \
  email-verification.spec.ts session-races.spec.ts \
  password-reset.spec.ts account-logout.spec.ts

npm run test:e2e:react-runtime
```

Check widths around 520, 860 and 1100px, including long translated labels and authenticated email addresses. Verify that opening the authentication dialog from the mobile menu cannot leave the dialog hidden or unmounted.

**AI execution prompt**

> Implement only Step 3 of DEV-1070 on the prepared branch after Steps 1–2. Read this plan's Common execution rules, SiteShell, HeaderNavigation, HeaderAccount, LocaleSwitcher and the December 19 header reference. Introduce the localized icon logo, fixed Blog destination and accessible mobile disclosure using the existing account and locale controls. Preserve authentication, session subscriptions, verification, focus behavior and direct URLs. Update affected component and browser journeys, including mobile authentication and session-race tests. Keep workshop and subscription links deferred. Follow the common investigation, verification, permission and reporting rules.

**Proposed commit**

`DEV-1070 - Introduce responsive Portal navigation and accessible mobile menu`

### Step 4. Complete the footer and localized About page

**Expected result**

Users can discover the service, understand both workshops, inspect a static example and reach the working catalog from the footer.

**Implementation**

1. Update `Footer` using the December 19 layout and Bundle 3. Preserve source-owned seller facts, support email, payment-method visibility rules and six canonical RU legal links.
2. Add the localized About link separately from the legal document group. Keep only working navigation destinations.
3. Create `/[locale]/welcome` using the existing localized route and `createLocalizedMetadata` conventions.
4. Adapt the mockup's introduction, audience, task examples and workflow explanation to cover both workshops.
5. Include a static Brief Decoder input and result. Reuse the shared presentation and example content from Step 1.
6. Route the page's primary actions to the localized `/products` catalog. Do not introduce workshop routes, execution, authentication requirements or external installation actions.
7. Update affected Portal documentation to describe the implemented discovery, navigation and interim product behavior. Keep future roadmap behavior explicitly separate.

**Verification**

- Cover all seven localized destinations, canonical metadata, alternate language links and explicit locale prefixes.
- Verify footer seller facts, support links and Russian legal language metadata.
- Check the About example and catalog CTA with keyboard and touch.
- Confirm that viewing About performs no generation, purchase or usage operation.

Use this focused browser run during iteration. The final checks below cover documentation, boundaries, components and the full browser suite.

```bash
npm run test:e2e -- public-routes.spec.ts locale-routing.spec.ts \
  portal-ru.spec.ts header-responsive.spec.ts
```

Add the new About route to the public route and accessibility coverage. Complete the final verification below.

**AI execution prompt**

> Implement only Step 4 of DEV-1070 on the prepared branch after Steps 1–3. Follow this plan's Common execution rules and the existing Footer, locale layout, metadata and legal-link conventions. Adapt the December 19 welcome page for both workshops at /[locale]/welcome, reuse the shared Brief Decoder example and link to the working catalog. Preserve operator facts, canonical Russian legal documents, cookie behavior and existing routes. Update relevant as-built documentation and browser assertions. Complete Final Verification & Review and prepare the evidence report. Do not implement subsequent roadmap stages. Apply all common investigation, verification, permission and reporting rules.

**Proposed commit**

`DEV-1070 - Add localized About page and complete public navigation`

## Final Verification & Review

### Repository checks

Run the broadest supported checks on the final revision. Reuse valid evidence from earlier steps. Reserve `npm run check:fast` for intermediate feedback or when the full check cannot run.

```bash
npm run typecheck:web
npm run check
```

The full check includes documentation, generated artifacts, architecture, web boundaries, component tests, lint, the production web build and API tests. It requires isolated PostgreSQL. If PostgreSQL is unavailable, run `npm run check:fast` and `npm run build:web` with the required local metadata origin and report the missing PostgreSQL coverage.

Use `npm run test:e2e:react-runtime` and `npm run test:e2e` in the supported isolated environment. Skip the separate standard browser run if `RUN_E2E=true npm run check` already ran it. The React runtime suite is separate and starts its own development server. Apply the same isolation rules in Step 3. Avoid conflicts with the shared Next.js process and existing application databases. Do not stop the shared runtime or provision additional infrastructure without the necessary authorization.

### Acceptance matrix

| Requirement | Steps | Required evidence |
|---|---|---|
| Home C and six products | 1–2 | Both routes, correct order, six unique cards |
| Search and shared category URLs | 2 | Counts, combined queries, clearing, reload and unknown category |
| Commercial independence | 1–2 | Five products, missing Kernel products, six products, partial and failed responses |
| Interim product destinations | 1–2 | Six direct URLs and catalog transitions for both session states |
| Commercial compatibility | 1 | Existing purchase recovery, offers for confirmed IDs, Document Summary 404 and unconfirmed offer, unknown product behavior and Kernel redirect |
| Header and mobile menu | 3 | Guest and authenticated journeys, Blog, language, keyboard and focus |
| Footer and About | 4 | Both workshops, static example, catalog CTA, legal and contact links |
| Localization and accessibility | 1–4 | Seven locale contracts, RU/EN screenshots, axe and manual checks |

### Real-service walkthrough

Use the already running services in `runtime-research`.

1. Check `python3.12 local-runtime/run.py status` and reuse the running processes.
2. Run `python3.12 local-runtime/check.py` to confirm Portal, Kernel and PromptTune integration.
3. Open [Portal](http://127.0.0.1:30074/ru), [Catalog](http://127.0.0.1:30074/ru/products) and the new About route.
4. Exercise all six product destinations, including the actual Document Summary 404 response and the exact PromptTune purchase entry.
5. Verify existing authentication and account navigation using an authorized local test account when available.
6. Verify the Kernel paid-denial return path using existing integration evidence and controlled browser scenarios. Record separately whether an actual denied launch was exercised.

The existing `local-runtime/browser.cjs` expects five technical product IDs in the old catalog markup. Its current selectors cannot establish acceptance of the new six-card UI. Use the new Portal browser tests and a focused local walkthrough for this stage. Keep local harness changes outside the Portal PR.

Use controlled test responses for missing Kernel entries, complete six-product responses, source failures and commercial recovery. Label simulated evidence separately from real integration results.

Actual LBX payment, LLM generation and Document Summary backend integration remain outside stage 1.2.

### Visual and accessibility evidence

Capture RU and EN at **1280×600** and **390×844** for Home C, catalog, filtered results, product details, About and the expanded mobile menu.

Check aligned actions, readable examples, keyboard focus, touch targets, contrast, reduced motion, cookie-banner interaction and absence of horizontal page overflow. Preserve the existing font verification strategy and distinguish offline font substitution from live font evidence.

Review the final diff, new files, generated artifacts and documentation against DEV-1070. Record tested revision, commands, outcomes, remaining limitations and manual QA in a separate verification report.

## Handoff

Stage 1.3 receives the shared product registry, localized content, reusable cards and established product destinations. It adds workshop navigation and task-based focus behavior.

Stage 1.4 replaces the interim presentations with complete public descriptions and confirmed extension instructions.

Stage 2.1 introduces authenticated workspace routing for the four freelancer tools.

**Implementation readiness.** The branch strategy and interim destinations are agreed. No unresolved product decisions block the four implementation steps. The commercial integration limitations affect later-stage acceptance.

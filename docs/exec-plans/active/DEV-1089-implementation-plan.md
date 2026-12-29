# DEV-1089 — Product descriptions and account checkout

## Final Expected Outcome

**[DEV-1089](https://linear.app/paveldik/issue/DEV-1089) · Payments Portal · PR 3 of 3 · [DEV-1042](https://linear.app/paveldik/issue/DEV-1042) stage 1.4**

A guest or signed-in visitor opens any of six localized descriptions at `/[locale]/products/[product_id]` from Home C, the catalog, either workshop or a direct link. They see a prepared example, can copy its result, learn how to use the product, compare confirmed terms and follow one related product. The two extension pages also lead to the correct Chrome Web Store listings. No page visit, example, tab or copy action starts a tool, installs anything, spends quota, accepts terms or initiates payment.

A buyer follows the purchase link to the existing localized account. The selected product survives authentication and email verification, including a new mail tab. On a commercial miss after a denied Kernel start, the original tab retains its unavailable notice. The email link carries the chosen product and locale as checkout context. The account finds the owner's held purchase for that product first. Otherwise it offers a fresh review of a complete offer. If confirmation is definitively refused because the product, offer or technical terms are unavailable, the buyer must review and accept fresh terms after recovery. An uncertain confirmation retains its original request and key. Only **Proceed to payment** in the account opens its official LBX Widget. Server reads determine progress and access. The buyer can inspect the accepted terms and resume permitted actions even if the current catalog disappears. Viewing the LBX account remains a separate action.

Deliver **one Portal PR** in the sequence below. Local evidence covers the six pages, both product backends, checkout, failure and recovery. Stage 1.4 additionally requires a payment and confirmed activation for at least one configured offer in **test LBX**. Keep that result open until observed on the changed journey.

## Evidence and boundaries

### Planning snapshot — 25 December 2026

- The planning baseline was the dedicated, read-only workshop worktree. [DEV-1071(#224)](https://github.com/gushinets/payments-portal/pull/224) was open against main. Its head matched DEV-1071(`dc6c7a28`), the mobile workshop re-entry fix. See **Implementation handoff** for the execution base.
- [ANY-951(#213)](https://github.com/gushinets/payments-portal/pull/213) was also open against main. Inspected ANY-951(`cfe80486`), which adds faster first-package confirmation. It was absent from the planning base. Its test payments concern a different flow and revision. See **Overlap with ANY-951**.
- Read DEV-1089 in full, the updated parent, the [MP questions and interim decisions](https://linear.app/paveldik/issue/DEV-1042#comment-9af2e8f3-76c5-4857-bbce-492e1a58f0ef) and the [cabinet follow-up](https://linear.app/paveldik/issue/DEV-1042#comment-dca39d11-8f36-421c-9db4-6bc5ca9c5a1c). The December 25 decisions supersede older sequencing and demo behavior. No answer from MP is required to build the agreed pages.
- Read the PromptTune and Kernel plans for DEV-1089 sections 1 and 2 including both handoffs and the contract comparison. PromptTune main DEV-960(`bca4edbc`) records earlier acceptance. Its new quota API was planned at the time. Kernel main DEV-1043(`7a2ed43b`) updates PR validation. Its quota API **already works**. The four-product regression and integration guide changes were planned at the time. The shared Kernel checkout had four local commercial admission overrides, four provider changes and an untracked `docs/exec-plans/active/local-portal-integration.md`. Preserve them. Main disables commercial admission for these four products. The local overrides do not enable their paid metrics.
- `local-runtime/run.py` serves **`payments-portal` on DEV-1070**, observed at DEV-1070(`25ff7aff`), a catalog/menu fix. It does not serve the target worktree. The detail components, billing logic and compact example component match the target. Workshop routes, navigation and shared card composition were checked separately against DEV-1071 and the PR. The following observations are baseline evidence only. The DEV-1071 research path is a symlink to the predecessor worktree. The implementation path below is distinct from both existing checkouts.

| Read-only check on the running stack | Observed result |
| --- | --- |
| Browser at `http://127.0.0.1:30074`, all six direct pages, RU and EN at 1280×600 and 390×844, external traffic blocked | All 24 pages returned 200. Measured widths fit. Current pages show short previews, no functional example tabs and no full walkthrough. The five commercial pages still show readiness text. |
| `:31074/api/catalog/products/{id}` and OpenAPI | Five 200 responses with `OFFER_INCOMPLETE / lbx_not_configured` and no offer. `document_summary` gives `404 catalog_product_not_found` with its public page intact. No periodic allowance projection. |
| Kernel API `:31075` and the configured ingress `:39075` | All four runtime configs agree, including explicit null. Unknown product through ingress gives `404 product_not_found`. Live schemas require `quota_summary` and its five object fields. |
| PromptTune `:31076/v1/config`, OpenAPI and `/v1/auth/config` | 200 with only `prompt_input_max_chars: 30000`. The purchase URL ends exactly in `/ru/products/prompt_optimizer`. No new quota field yet. |
| Service health | Portal `/api/health/ready` returned 503 `not_ready` and `/api/health/billing` reported `degraded`. PromptTune `/readyz` returned 503 `DB not ready`. Public reads still worked. No personal calls, registration, real checkout, generation or test suites were run for this plan. |

**Design evidence.** In the runtime-research workspace use `anytoolai-2026-12-19 (2) (1)/anytoolai-2026-12-19/`. The outer ZIP matches the [December 19 reference in DEV-1039](https://linear.app/paveldik/issue/DEV-1039#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692) recorded by `docs/DESIGN.md`, SHA-256 `40603c8179a4c4966a3477a685d9f8dfa3e0e26eace7e5c33282d3943bb954f1`. Checked the change notes, `anytoolai-html/pages.html`, UI Kit, all six rendered `tools/products/*/about/index.html` pages at both sizes in RU/EN, their tabs and `DEV-1042-1.4/` captures. Compared the live first screens and content to the mockups and target code. Remote fonts were blocked. New attachments on DEV-1039 and DEV-1041 were not independently fetched. Refresh design-source checks per `docs/DESIGN.md` with authorized access before implementation. Record any drift and resolve only material conflicts.

### Implementation handoff

**Execution base, 28 December 2026.** Work only in the dedicated Payments Portal worktree on `codex/DEV-1089`. It was created from `origin/main` at ANY-951(`3e714500`), which includes first-package activation, then fast-forwarded to DEV-1071(`f6221069`), the mobile workshop re-entry fix. All seven steps inherit the four workshop commits from [DEV-1071(#224)](https://github.com/gushinets/payments-portal/pull/224). Start without waiting for that PR to merge.

- Before each step check the Git root, branch, HEAD, tracked and untracked changes. Verify `git merge-base --is-ancestor f6221069 HEAD` and `git merge-base --is-ancestor 3e714500 HEAD`. The December 25 revision is historical. Keep the shared runtime and predecessor checkouts untouched. Reuse the inherited workshop routes, cards and navigation in Step 6 and verify them in Step 7. Run the combined ANY-951 checks in Steps 3 and 7.
- This active plan at `docs/exec-plans/active/DEV-1089-implementation-plan.md` is the execution reference. Follow `docs/engineering/AGENT_WORKFLOW.md` item 4, `docs/exec-plans/README.md` and `docs/AGENTS.md`. Preserve the approved decisions and prompts. The Russian UI strings are specified in [DEV-1089 section 3](https://linear.app/paveldik/issue/DEV-1089). English labels here describe their meaning. Use the agreed Russian copy and localize it for the other six locales.
- Read the peer plans in the dedicated DEV-1089 worktrees for `prompt_tune` (`docs/superpowers/plans/2026-12-28-dev1089.md`, part 1) and `anytoolai-platform` (`docs/exec-plans/completed/DEV-1089-implementation-plan.md`, part 2). Both implementations are available locally. Inspect working files, diffs and untracked files alongside the plans. The planning snapshot and original copies in the runtime-research workspace predate this handoff. Keep run results in the PR or verification report. The prompts grant no Git operations.

### Implementation rules and non-goals

All paths below are relative to the target repository unless qualified. Use `api/` below as shorthand for `apps/api/app/` and `web/` for `apps/web/src/`.

1. Follow `AGENTS.md`, `apps/api/AGENTS.md`, `apps/web/AGENTS.md`, `docs/AGENTS.md`, `README.md`, `ARCHITECTURE.md` and `docs/engineering/{AGENT_WORKFLOW,CODING_CONVENTIONS,TESTING}.md`. Read `docs/{PRODUCT,DESIGN,SECURITY,RELIABILITY}.md`, `docs/product/ru-mvp.md`, `docs/architecture/{contours,payment-portal-data-model}.md` and the relevant Next.js guides in the installed `node_modules/next/dist/docs/`, especially layouts, navigation and Server/Client Components. Respect `architecture-limits.json` (500 lines by default), feature entrypoints, typed boundaries and existing generated artifacts.
2. Billing precedence is `docs/architecture/decisions/0005-external-billing-boundary.md` including dated decisions, then `docs/superpowers/specs/2026-09-15-external-billing-boundary-design.md` (Widget, PurchaseIntent and snapshots), `2026-09-15-portal-kernel-access-contract-design.md` (ownership and ledger) and the narrow override in `2026-10-15-live-source-commercial-admission-design-amendment.md` (new sale versus replay and recovery). Use `docs/engineering/{ANY-709-billing-runbook,billing-background-operations}.md`, `docs/integrations/{platform-kernel,external-backend-integration}.md` and `docs/contracts/product-backend-api/README.md` for operations, source selection and peer evidence.
3. Keep the RU contour, its approved locale routing and existing draft legal source. No new dependencies, data migrations, tariff or quota changes, local balance, provider, background sync or new checkout service. No changes in peer repositories. Keep existing deployment and Phase 0 gates. Use this single plan for the PR. Record run evidence separately from the implementation instructions.
4. Exclude stage 2 form redesign and general return routing, 2.1 workspaces and execution, 2.2 balances and exhaustion, 3 dashboard redesign and subscription management, 4.1 Widget presentation changes, 4.2 other entry points and full six-product activation/return. Preserve existing Kernel launch, delegated authorization and extension flows. No public subscriptions page, bundles, history or automatic handoff.

## Decisions for implementation

### A. Anonymous free terms

Add **`GET /api/catalog/free-quota/{product_id}`** for one known product. This sibling avoids the existing greedy `/products/{product_id:path}` and keeps opaque product IDs working. The commercial detail can fail before it has a response object, including a disabled manifest or absent mapping. An independent read keeps retry, latency and failures separate in both directions. Keep discovery unchanged. Never fetch five quotas for the catalog.

**Routing and ownership.** In `api/composition/sources.py` reuse `source_resources`, the configured product-owner selection in `SourceResources.technical_source`, `Settings.backend_consumers` and each validated `backend_base_url` in `api/core/backend_consumers.py`. The runtime consumer registry maps four products to the Kernel ingress and `prompt_optimizer` to PromptTune. Select protocol by the five fixed product IDs below and destination only from the authorized owner. Do not infer a protocol from a host string or require a particular spelling of a configurable consumer ID. Legacy `kernel_base_url` applies only to the four Kernel IDs when there is no consumer registry. Never let the wildcard legacy Kernel handle PromptTune. Respect instance scope, custom owners, missing/empty scopes and mock provenance. An absent configured endpoint is distinct from a configured product missing from the commercial manifest. No new origin, credential or duplicated numeric setting is needed.

- Put the two small wire decoders and anonymous HTTP read in Integrations. Return only typed normalized values or semantic failures. Compose the resource in `sources.py`, delegate the one read from a focused composition function and keep `api/domains/catalog/router.py` a thin presenter. No DB/session dependency, manifest, LBX, authenticated purchase preflight or startup fetch. No generic provider system.
- `api/integrations/kernel/client.py::PlatformKernelClient` sets a Bearer header on its pool. Reuse its safe transport conventions and existing timeout/size settings, **never its authenticated client or headers**. Use a separate lifespan-managed HTTPX pool for public reads with bounded connections, `trust_env=False`, no redirects, injected test transport, a total source deadline using `catalog_source_timeout_seconds` and a streamed byte bound using `kernel_max_response_bytes`. Close responses on error/cancellation and the pool on shutdown. Send a fresh explicit `httpx.Request` to the resolved absolute URL via `send` without auth or cookie merging. A prior `Set-Cookie` must never be replayed. Accept only a successful 200 JSON response from the expected origin. No forwarded headers, tokens, user, guest, installation or session identifiers, body or query. Keep failure reporting sanitized and bounded. Keep authenticated manifest/usage clients unchanged.
- Use named Pydantic response components and owned `StrEnum` values. Proposed `PublicFreeQuotaResponse` has required `product_id`, `source` (`kernel` or `prompt_tune`), `state` and required nullable `quota`. Use named source-specific quota models, preserving the fields in the table. Expose `provenance` using the existing `SourceProvenance` values. Validate allowed combinations at the boundary. Mark simulated results explicitly and never present them as production terms. Use `Cache-Control: no-store` on success and failure. Error responses follow `detail.code`. No raw peer errors or configuration details.

| Source and read | Accepted data and public meaning |
| --- | --- |
| Kernel `GET /v1/products/{product_id}/runtime-config` | Match `product_id`, require the `quota_summary` key. For an object keep opaque `quota_policy_id`, `unit: scenario_run`, integer `limit_count`, `period` and `dimension`. One unit is a successful run with a published result. `product` shares a guest pool across modes, `scenario` separates them. `lifetime` has no scheduled renewal. `calendar_day`, `calendar_week` (ISO Monday) and `calendar_month` use UTC boundaries. No per-account or cross-browser promise. |
| PromptTune `GET /v1/config` | Validate existing integer `prompt_input_max_chars`. A present `free_quota` must be a complete non-null object with positive integer `limit_count`, `unit: improvement`, `period: monthly` and `scope: installation`. Monthly renewal follows the installation anniversary at Moscow midnight with short-month clamping. Exclude the email bonus. No Kernel dimension or policy ID. |

Validate the consumed fields, envelope, required keys and supported literals strictly. For Kernel check the required runtime-config envelope listed in PR 2’s Public API contract. Keep unrelated renderer details out of Portal’s response. Preserve absence before parsing defaults so a missing key cannot become explicit null. Kernel's HTTP count is an integer with no declared minimum. Its current `platform-sdk/src/anytoolai_platform_sdk/contracts/quota.py::QuotaPolicy` enforces `gt=0`. Reject unsupported counts for these policies, booleans and lossy numeric values. Never coerce invalid data to a number. This constraint is specific to the free sources. Preserve finite **zero** for published periodic paid terms.

| Input | Portal outcome | Presentation and recovery |
| --- | --- | --- |
| Valid policy | 200 `confirmed` with the matching quota object | Localized quantity, unit, owner/grouping and renewal. Identical for both audiences. |
| Kernel explicitly returns null | 200 `no_policy`, `quota: null` | Omit the numeric line and counter. Keep guest eligibility independent. No implication of zero, unlimited use or payment required. |
| Valid old PromptTune config without the field | 200 `legacy`, `quota: null` | Information unavailable. A fresh read can discover PR 1. Never use the input limit. |
| Missing Kernel key, wrong product, bad JSON, invalid/partial object, PromptTune null or unknown literals | 502 `free_quota_invalid` | No amount. Distinguish invalid evidence from a confirmed absence. Allow a fresh read. |
| Unknown Portal ID, missing authorized origin, or upstream 404 | 404 `free_quota_unsupported`, 503 `free_quota_not_configured` or 404 `free_quota_source_not_found` respectively | No fabricated policy. Unsupported IDs never trigger outbound calls. An allowlist-disabled product is not a Kernel null. |
| Timeout, saturation, network failure, rate limit or upstream 5xx | 503 `free_quota_unavailable` | Localized temporary failure with independent retry. Replace the error on a successful read. |

Use safe invalid-source handling for unexpected protocol responses, including redirects. Keep loading distinct. Never call personal `/v1/limits`, guest `/quota`, paid usage, a scenario endpoint or a commercial manifest to supply public free terms. Document Summary has **no** free source call.

**Source evidence to recheck.** In `anytoolai-platform` read `apps/platform-api/src/anytoolai_platform_api/{routers/runtime_config,schemas}.py`, Core `bootstrap/runtime_config.py::_build_quota_summary`, Freelancer Suite product and quota YAML, `docs/generated/openapi.json`, `apps/platform-api/tests/test_runtime_config.py` and `docs/integrations/payment-portal.md`. Kernel confirms the existing contract with tests and documentation. In `prompt_tune` read `backend/app/api/v1/public_config.py`, `backend/app/quota_policy.py`, `backend/app/services/{quota,email_bonus}.py`, `backend/tests/{test_public_config,test_quota}.py` and `docs/deployment.md`. The local implementation uses `BASE_MONTHLY_IMPROVEMENTS` for the public field, initial grant and renewal. Support older deployments without `free_quota`. Use the values below only as test fixtures. Portal always reads the current source.

| Product | DEV-1089 peer contract examples and placeholder |
| --- | --- |
| `brief_decoder` | 3 lifetime guest runs |
| `proposal_ai` | 10 lifetime guest runs |
| `client_update_writer` | Required null for all three modes |
| `acceptance_builder` | 3 lifetime guest runs shared by draft and check |
| `prompt_optimizer` | 50 base improvements monthly per installation in the updated service. A valid older config without `free_quota` is `legacy`. |
| `document_summary` | Unknown. Keep the approved placeholder and a removal TODO |

### B. A paid allowance belongs to the selected offer

Trace `api/domains/catalog/router.py::{read_preview,present_product,CatalogOffer}` through `api/composition/catalog.py::catalog_preview`. It checks the owning source, enabled manifest product, LBX account, unique `query_product_link`, matching ownership and live `read_current_offer`. A successful `ProductPreview` already contains the link, offer and manifest. `CURRENT_OFFER` describes commercial evidence only. Review and confirmation additionally use `api/composition/purchase_terms.py::current_technical_terms` and `api/domains/purchases/technical_terms.py::bind_published_terms`.

1. Add an optional, omitted-when-absent `offer.periodic` on `GET /api/catalog/products/{product_id}`. Use a named `CatalogPeriodicAllowance` containing `quantity: TechnicalQuantity` and `unit: Nonempty`. The existing `period` defines the cycle. Keep `money`, scale, currency, anchor, length, prepayment, funding flags, revision, provenance and `commercial_quantity` intact. The latter is an LBX selection quantity and must never supply a usage allowance.
2. Extract the pure published-offer checks from `bind_published_terms` into the catalog domain beside `admission.py` and reuse them from binding and the projection. Keep fingerprint, digest and accepted history construction in Purchases. Respect `product_link.py` schema and product/selection invariants, v3 `QUANTITY_LINK_SCHEMA` and v4 `OWNED_LINK_SCHEMA`, configured manifest provenance and `require_selected_capability` for the exact enabled product, metric and unit. Include only `fixed_per_cycle` from `technical_offer.py` for that revision. No second read, fallback metric, development test file, simulated limit, domain cycle or new admission rule.
3. For missing or inapplicable published evidence, omit the pair together. Handle only expected validation or admission failures at the projection boundary. Preserve existing incomplete, unsupported, unmapped, listing and error semantics. A legacy price-bearing response can still be `CURRENT_OFFER`. Keep catalog discovery free of offer lookups. A commercial 404 means no current preview, a 503 means retry. Leave `one_time` unchanged, including name, exact one-off amount, positive `fixed_per_purchase` quantity and unit. Never serialize both branches. Preserve old history, same-key replay, development isolation and production refusals.
4. Use one typed web decision on both routes. Require a matching commercial product, `CURRENT_OFFER`, a complete offer and exactly one supported quantity representation. For periodic offers require a safe integer **including zero** and a nonblank unit. For a package use the existing `one_time` fields and avoid recurring language. Respect `commercial: false` even if an unexpected offer arrives. Use `formatCatalogMoney` and existing locale formatting. Distinguish billing quantity from usage in review. Preserve simulation labels wherever applicable.
5. Hide all new-sale prices and actions for incomplete terms, including old payloads without the new pair. Show “Purchase currently unavailable” or its translation. A transient failure adds a scoped retry. Never promote a stale preview while reloading. Before showing new periodic consents require the fresh review’s matching published `technical_terms.offer`, configured provenance, correct mode and confirmation digest. Invalidate unsubmitted review controls if the sale gate closes. If terms changed, present the latest valid review with all boxes cleared. If unavailable, return to the unavailable/retry state. Apply the confirmation rules in C to submitted requests. A stale preview cannot revive refused consent. A failed preview cannot discard a pending submission or hide `purchase.accepted`.

Use `web/shared/api/{catalog,transport}.ts`, `getCatalogProduct`, `getJson`, the existing timeout policy and generated models. Keep the single successful JSON trust boundary in `transport.ts`. Inspect `ApiError.status` and `detail.code` for failures. No hand-maintained wire interfaces or direct browser calls to product backends. For each API change run the repository generator and inspect `docs/generated/openapi.json` and `web/generated/api-contracts/` including exports. Retain the old one-time JSON shape and test both old readers and old payloads.

### C. One checkout inside the current account

**Entry and selection.** The existing `web/app/[locale]/products/[product]/page.tsx` renders `features/catalog/ProductDetail` and `ProductDetailContent`, where `CatalogPreviewClient` reports availability and `features/billing/ProductBilling.tsx` handles the session, owner lookup, review and preparation. `AccountBilling.tsx::Cabinet` owns inventory, selection, recovery, paid reads and the Widget. Move the stateful purchase flow into a reusable selected-checkout hook/panel under Billing. During migration the old product wrapper and the account can each host it on their own route. Finish with one account owner and a read-only public handoff.

| Localized account address or choice | Resolution |
| --- | --- |
| `/[locale]/account?product=<encoded-id>#billing` | New entry before an intent exists. Reserve the explicit product immediately, including while signed out, loading, unverified, empty or failed. Once verified, call `currentPurchase` for this product. Resolve a hold before offering a new review. |
| `/[locale]/account?purchaseUnavailable=1&product=<encoded-id>#billing` | Kernel denial followed by commercial 404. Show the existing localized notice and apply the same explicit product resolution, even if the product is absent from discovery. Keep the notice visible when focusing billing. |
| Existing `?purchase=<uuid>#billing` or explicit inventory choice | Read `purchaseStatus` for that exact ID, verify identity and retain its full response. Resolve even off the first page or when list loading fails. A released or refused reference never silently selects a replacement. |
| Plain account or legacy notice-only link | Preserve the single-item default only for a plain account with a complete, ready inventory without a cursor and no explicit intent. Keep the old `?purchaseUnavailable=1` link readable. Show its notice without guessing a target. Preserve explicit account viewing as a distinct empty selection. |
| Malformed, mixed or duplicate selectors | Show a recoverable invalid selection. Never infer an unrelated default, open a Widget or send a command. `purchaseUnavailable=1` is a notice flag. Its combination with one product is valid. |

- Parse at `web/app/[locale]/account/page.tsx`. Use a single small shared builder/parser with localized navigation, a bounded nonempty opaque product ID following the existing 1024-character contract and fixed internal destinations. Encode once, preserve supported dynamic IDs, never accept an arbitrary return URL. A URL selects context only. The server checks session, verified owner, product and intent. Block new sales for `document_summary`. Keep `CatalogPreview` messages available in the account for `PurchaseTerms`.
- Pass context through `AccountClient` into `AccountBilling`. Keep explicit selection in sync with back, reload and locale changes. Preserve the query through `LocaleSwitcher` and restore the billing anchor or focus when appropriate. In the original Kernel return tab keep `purchaseUnavailable=1` through sign-in, registration, resend, session refresh, the explicit email recheck and automatic resolution to an exact purchase address. The flag belongs to that tab’s URL. The separate email journey in D carries only product and locale as checkout context. Clear the notice on a deliberate switch away from that context. Once saved, expose the exact purchase address after the command settles, without a route-key remount interrupting confirmation, advance or a frozen retry. A reload before that resolves via current by product. Clear stale selectors on deliberate account viewing or another choice. No persisted payment trigger.
- Use `useAccountPurchases` for paginated summaries. Its `applyStatus` discards accepted terms. Keep the selected full response in the checkout owner, mirror status with the actual read start time and reconcile `findPurchase`, `findReleasedPurchase`, `checking` and `observeAccess`. Never construct accepted terms from inventory. Respect newer status/access evidence, mixed hold reads and late responses. Re-read the exact intent on disagreement. Only one status poll and one command owner per selected checkout. Keep summary pagination, paid-only rows and independent usage reads working.
- Replace account actions that send the buyer to a description for completion with local selection, review or continuation. An informational link may still open a product. Keep keyboard focus on the resulting panel or next safe action after state transitions. Bind state to the current user, verified session and selected target. Preserve `useSessionOperation`, `subscribeToSessionChanges`, refusal reporting, safe request IDs, busy guards and cancellation on selection change, logout, account switch or unmount. Never restore previous-user state after a late result.

**Purchase protocol.** Follow `web/shared/api/purchases.ts`, `ProductBilling.PurchasePanel`, `PurchaseTerms.tsx`, `errors.ts` and `use-purchase-status-poll.ts`. On the server follow `api/composition/purchases.py::{review_purchase,confirm_purchase}` and `domains/purchases/service.py::pin_purchase`. Preserve the following transitions.

1. Read `GET /api/purchase-intents/current?product_id=…` separately from the catalog. For a known ID read `GET /api/purchase-intents/{id}`. A held result wins over any preview, including a newer price. Always show the original accepted terms and status. A failed or inconsistent read is unknown. Retry the read, with no new purchase. Only a confirmed empty result or a definitive release followed by a current check can lead to a fresh purchase.
2. For an eligible new sale, show current terms and an explicit review action in the account. Recheck current on that action, then `POST /api/purchases/review`. Use the returned exact product, revision, money, technical terms and documents. Keep each title, version, link, RU draft status, text and unchecked acceptance. Require every returned consent, a nonempty document set and explicit confirmation. Registration consents stay separate.
3. Freeze one `Idempotency-Key` and one request to `POST /api/purchase-intents` per submitted review. Include product, revision, `expected_fingerprint`, `expected_technical_terms_digest` (selected meaning) and the document version/hash pairs. Preserve prior-request replay before live preflight, transactional mapping and consent checks, and the product hold. Classify the **confirmation response** as below. For `purchase_scope_occupied` or `purchase_idempotency_conflict` reconcile current first.
4. After confirmed creation advance the same intent via `POST /api/purchase-intents/{id}/advance` for the existing preparable states. Outside this confirmed action use only permitted explicit Continue or Recover. A page visit performs reads only.
5. Retain `purchaseNeedsStatus`, advancing delay, bounded fast/slow polling, pause and manual refresh. Respect `created`, `preparing`, `awaiting_external_result` and `manual_review` with `purchase_pending`. Preserve late-success handling during advance. Require `purchaseReleased` for a final release, including the hold check. Reconcile mixed states without treating them as empty. Keep `purchase_terms_changed_after_preparation` and `one_time_payment_review` visible with their specific guidance. No blind advance, repurchase or payment for these holds.

**Confirmation outcomes.** In `api/composition/purchases.py::confirm_purchase`, `service.prior_request` returns an already accepted request before any live review. A new request goes through `review_purchase`, then `service.pin_purchase`, which rechecks under lock. On the workshop base `ProductBilling.confirm` resets only `terms_changed`. The three pre-pin failures below leave the form in `Submitted` with frozen checkboxes and a retry action. Handle them in the shared confirmation handler for the current user, selection and operation.

If the product is disabled or removed from the manifest after review, `composition/catalog.py::catalog_preview` calls `domains/catalog/preview.py::require_enabled_product`, which raises `CatalogProductNotFound`. The catalog router’s `read_preview` maps it to HTTP 404. The purchase router’s `_boundary` preserves the status of `BillingRefused` subclasses but returns HTTP 503 for this other `AppError`. Both responses have `detail.code = catalog_product_not_found`. Preserve these HTTP contracts. Use the confirmation response to classify this attempt.

| Result of `POST /api/purchase-intents` | Required action |
| --- | --- |
| `409 purchase_offer_unavailable` | `review_purchase` lacks the selected link, offer or manifest. This confirmation was refused before pinning. Invalidate the review. |
| `503 purchase_technical_terms_unavailable` | `composition/purchase_terms.py::current_technical_terms` could not bind accepted technical meaning. This typed refusal also occurs before pinning. Invalidate the review even though the HTTP status is 503. |
| `503 catalog_product_not_found` | Live review during confirmation found no enabled product. This attempt stopped before `pin_purchase`. Apply the definitive refusal rules below unless a previous submission is still unresolved. A catalog GET returning 404 alone cannot settle a confirmation. |
| `409 terms_changed` | Keep the existing refusal during the atomic pin checks. Invalidate the review and show that terms changed. |
| Indeterminate delivery or result | Preserve `commandOutcomeUncertain`, `inspectCommandOutcome` and polling. Network loss, timeout, an unreadable success or a generic gateway/server failure may follow a commit. Freeze the key, request body and consents. A failed or empty current read or catalog refresh cannot resolve the outcome. |
| `503 billing_busy` | Preserve the existing contention path and explicit retry with unchanged consent, key and payload. Avoid a blanket reset on 503. |

- **Definitive refusal.** When no prior confirmation remains unresolved and no purchase has been accepted, discard the rejected form, checkbox selections and its key. Hide stale terms, price, confirm and retry-confirm controls. Show a localized explanation and safe request ID. Offer a fresh availability check. Reconcile current for the selected product before any new review. Resume a hold if present. Otherwise require confirmed absence, a complete refreshed offer, a new explicit review with the latest revision, fingerprint, technical digest and document hashes, all boxes initially clear, renewed consent and a new confirmation key. Require this even if the restored terms look identical. Reload alone never resubmits. No advance or Widget from the refusal.
- **Unresolved confirmation.** Keep the normal recovery controls. Inspect current for that product or point status for a known ID. Adopt the saved purchase if found. While unresolved, allow only an explicit retry with the identical frozen key and body. No fresh key, editable consent, automatic replay or parallel purchase. A pre-pin refusal on a later retry, including `503 catalog_product_not_found`, establishes only that retry’s outcome. Preserve the earlier frozen submission and reconcile it before allowing a new purchase.
- Branch on the operation, `ApiError.status` and machine code via `apiErrorCode`. A display category such as `billingErrorKey(error) === "offer"` is insufficient. Keep `advanceOutcomeUncertain` independent. The original-offer checks in `composition/purchase_offer.py` can also surface unavailable or missing-product errors **after** acceptance. An advance or Widget failure must preserve the intent, accepted snapshot and hold and follow the server's recovery instructions.

**Payment and access.** Remove both `requestPaymentOpening` calls and `claimPaymentOpening`, the pending signal in `payment-opening.ts` and the account auto-open effect together. Until public cutover, replace the former handoff with a plain continuation link. Change `manage(id)` to select and focus. Allow a purchase bootstrap **only** from the account's “Proceed to payment” button for the current verified, resolved, held, non-checking and payable selection. No SDK mount on selection, confirmation, readiness, sign-in, history, focus, reload, letter return or navigation.

- Preserve `purchaseCanPay` semantics. Explicit `one_time_payment_ready` takes precedence over `linked`. A package may be payable while preparing, then linked but no longer payable. For periodic purchases linked status permits the next financial action. It does not prove access.
- Keep `useBillingWidget`, `WidgetView`, `official-widget-sdk.ts`, single-host disposal, SDK failure handling and ephemeral credentials. `POST /api/billing/widget-bootstrap` sends `{purchase_intent_id}` for payment. The separate explicit view of the LBX account sends `{}` and never creates or advances an intent. Preserve the account-wide nature of the Widget and payment target guidance. Close invalidated hosts. A payment retry requires another explicit payment action after eligibility is known.
- Keep `api/composition/billing.py::_verify_one_time_widget`, `composition/purchase_offer.py::{verify_one_time_offer,verify_live_price}`, `domains/purchases/widget_admission.py` and `financial.changed_unsent_terms` authoritative. When the original one-time price changes or its tariff is withdrawn, preserve the server's 409, hold and `manual_review`. Capture the refused target before Widget error state loses the ID. Immediately read that exact status and update inventory and panel. Keep payment disabled until reconciled, even if the read fails. No Widget, replacement, duplicate agreement or assignment. A transient verification failure is retryable and must not invent a manual decision.
- For a periodic target preserve `api/composition/purchases.py::verify_payment_purchase` and its reconciliation of the bound customer, commercial identity, agreement inventory, lifecycle and operations. Never substitute a newly published offer during this verification.
- Preserve the existing worker and financial reconciliation. A one-time purchase checks funding before subscription creation and technical assignment. Periodic access requires confirmed billing and technical facts. Follow `usePaidAccess`, `usePaidRead` and `usePaidUsage` through focus, expiry, Widget close and refresh. Only authoritative purchase status and `GET /api/paid-access` for the selected product establish activation. Widget callbacks, elapsed time and an account balance alone cannot grant access.

### D. Email and session continuity

The only checkout context in registration and resend emails is the selected product and route locale. Keep `purchaseUnavailable=1` on the original account URL during verification. Exclude the notice flag from the auth request bodies, verification links and mail-tab return URL. A verification link opened in another tab cannot depend on React state, session storage or the most recent checkout in another tab.

- Keep the existing account `AuthForm`, login, registration, two registration consents and session refresh. Preserve `requireVerifiedEmailForChildren` on backend authorization. For checkout retain the ordinary unverified summary, `EmailVerificationPending`, resend with `expectedSessionToken` and an explicit “I verified my email” action using `retrySessionLoad` in the original tab. No billing commands before verification. Pass context through any registration surface available on this path, including `shared/ui/HeaderAccount`.
- Add optional `checkout_product_id` to `api/domains/identity/router.py` registration and resend request models. Preserve existing bodies including empty resend, strict extra-field rules, auth, throttling, expiry and token checks. Use the same bounded selector. Pass it via `domains/identity/services/auth.py::register_user`, `domains/identity/services/email_verification.py::{create_email_verification,prepare_email_verification_resend}` and the existing mail builder in `core/email_verification_email.py`. In `web/shared/api/auth.ts` send it only for checkout registration and resend. Keep canonical `Accept-Language` from `languageTag` including pt-BR.
- Build `/{route_locale}/verify-email#token=…&product=…` with the existing URL encoder, only adding the product for these mails. No DB change, redirect parameter, credential in query, analytics or new browser storage. In `features/email-verification/EmailVerificationClient.tsx` read the fragment once, immediately scrub it via `replaceState`, and retain values in memory through sign-in, wrong-account switching and retries. Forward the hint on a resend from this screen too. Confirm only on the existing explicit authenticated action using the token alone.
- After successful confirmation for the same session, return the mail tab to `/[locale]/account?product=<encoded-id>#billing`. Resolve current availability and any purchase created in the other tab from fresh reads. Do not replay the original Kernel notice or clear it in the original tab. Keep ordinary mail behavior for missing or invalid hints. Previously issued links cannot acquire context retroactively. Keep original-tab recheck and context-aware resend after cooldown available. Preserve non-checkout login, reset, verification and delegated authorization behavior.

### Overlap with ANY-951

**Ownership.** Rechecked [ANY-951(#213)](https://github.com/gushinets/payments-portal/pull/213) at ANY-951(`cfe80486`), the first-package activation change. The execution base includes this change via ANY-951(`3e714500`). The [DEV-1042 comment](https://linear.app/paveldik/issue/DEV-1042#comment-dca39d11-8f36-421c-9db4-6bc5ca9c5a1c) prefers an early fix. The later PR replies explicitly defer [fallback card status](https://github.com/gushinets/payments-portal/pull/213#discussion_r5040532356) and [simulated allowance labeling](https://github.com/gushinets/payments-portal/pull/213#discussion_r5040621610) to the DEV-1042 cabinet work and stage 4.2 verification.

- **DEV-1089 scope.** Own product and intent selection, account continuation, the explicit payment trigger and regressions introduced by this move. If the branches are separate, retain existing refresh and polling and record the combined checks below as pending. Do not import ANY-951's progress API, webhook, faster polling, summary or tests that require absent code. No dependency on its merge.
- **Combined branch.** Recheck at Steps 3 and 7 and after either integration order. The integrator must reconcile `AccountBilling`, `use-account-purchases`, `use-billing-widget`, `use-first-package-wait`, `use-paid-access`, `use-paid-read`, `PaidProductAccess` and `FirstPackageSummary`. Only explicit Pay can call `openPaymentWidget(id, productId)`. Retain its eligible Widget READY callback, bounded two-second polling, popup return, `purchase_progress` identity checks and `paymentSelectionLost`. Clear stale waits on session, product or purchase changes. Regenerate from the combined schema and run both suites, including `any765-paid-access.test.tsx` and `any765-paid-access.spec.ts`.
- **Known gaps at the inspected head.** `AccountBilling` passes `packageStatus` to listed purchase cards. The `paidOnlyProducts` fallback still renders `PaidProductAccess` without it. The summary renders quantities and units without the card's `SIMULATED` label. Run both combined cases in the checkout matrix. If the behavior already failed on the peer revision, document the failing case and DEV-1042 owner. If DEV-1089 breaks a working case, correct that regression here.
- **Sales launch.** Both parity checks must pass on the integrated version before sales launch. An unavailable combined build is Pending. A reproduced discrepancy is Failed and blocks launch until corrected and retested, even when deferred from this PR. Record the revision and owner separately from the one-offer stage 1.4 payment result. Do not mark the checks passed from either branch alone or silently expand DEV-1089 into the cabinet redesign.

DEV-1074 covers user-facing unit labels, DEV-1075 covers unrelated subscription inventory blocking preparation and DEV-1076 covers worker selection performance. Keep those mechanics separate. If another subscription blocks preparation, retain the exact intent for later continuation. The six-product rollout still needs the DEV-1075 decision and stage 4.2 verification of the first package and the second purchase.

### E. Public composition and the six designs

**Read model.** Keep the translated page shell and all prepared examples independent of the client reads. Reuse the App Router page, `ProductDetail`, `ProductDetailContent` and the catalog adapter. Request quota and commercial detail concurrently with independent loading, localized unavailable states and retry buttons. No all-or-nothing wait. Key results by product and attempt, reject stale completions after route changes, unmount or retry. Use one commercial response for both Conditions and the purchase block.

Reduce `ProductSession` to a separate read-only continuation check for commercial IDs. A verified owner can discover a hold via current even on catalog 404, 503, incomplete terms or disabled sales. Guests and unverified users can follow a valid product link into the account. While personal state is unknown, retain public facts, offer a scoped retry or account lookup and avoid claiming a new purchase is safe. Never expose accepted prices, identity, balance, progress, expiry or usage inside Conditions. Keep the generic description and encoded routing for opaque product IDs outside this six-page registry.

**Kernel denial return.** Kernel's `apps/web-mirror/src/lib/portalUrls.ts::portalPaidDenialDestination` already supplies the locale, product path and `?from=paid-start-denied`. Follow `docs/integrations/platform-kernel.md` (ANY-934 paid-start refusal). Only that marker plus the selected commercial detail’s `404 catalog_product_not_found` triggers localized `router.replace`. Pass the original product from `ProductDetailContent` into `UnavailablePurchaseRedirect` and use C's account builder with `purchaseUnavailable=1`, `product` and `#billing`. Use the route ID even when no catalog record exists. Do not wait for public quota or session reads. A quota 404, unmarked detail 404, marked 503 or a 200 without a sellable offer stays on the description with its normal behavior. No Kernel change.

| Current commercial facts | Purchase block after Conditions | Top link |
| --- | --- | --- |
| Complete package or periodic offer, no known hold | Current price, quantity, unit and applicable period with “Buy package” or “Subscribe” leading to product checkout | “Go to purchase” anchors to this section |
| Held purchase for this product | Continue/view the exact intent in the account. Retain public offer facts if valid, or explain unavailability. Suppress duplicate new-sale actions. | Same anchor even without a new offer |
| No sale, incomplete evidence or temporary failure, no known hold | Unavailable without price or new CTA. Retry transient failure separately. | Omit when there is no action |

**Layout.** Follow `docs/design-system/bundle3/{SKILL.md,web.md,tokens.json}`, the local UI Kit, `assets/js/pages.js::{detailsPage,scenarioExample}`, `demo-client.js` and `ui.js` interactions and the rendered pages. Keep the Portal components, token CSS generation, local fonts/fallbacks, icons and product accents. Do not import demo CSS, JS, sample billing values, fake tabs, badges, access claims or navigation. Match the two-column hero with catalog breadcrumb, real `WorkshopLink`, one H1, purpose, primary action, conditional purchase anchor and short `ToolExample`. Follow with **What you get**, paired **How to use** and **Conditions**, **Purchase**, then **Next step**. Use ordered instructions, clear input/output labels, a copy control on the result and one related card. Keep the existing header, footer and cookie UI. Compare the 1160 px content width, 20/16 px gutters, stacking around 860 px and full-width mobile actions around 520 px against the references. Check actual content in all languages, wrapping, sticky offsets and touch access.

**Comparison and content map.** Each ID maps to the same `tools/products/<id>/about/` folder. Current short previews come from `web/features/catalog/{presentation.ts,ToolExample.tsx,ToolCard.tsx}`. Keep the compact card and add the full labeled example below the hero. The following nine examples are static editorial content.

| ID and current preview | Agreed example and instructions to implement | One next card |
| --- | --- | --- |
| `brief_decoder` · goal, deadline and budget rows | Bakery website request with a vague holiday deadline. Show evidence, gaps, risks, four clarifying questions and a usable brief. Explain entering the request, reading the analysis and clarifying gaps. | ProposalAI |
| `proposal_ai` · short letter | Yoga landing page in Figma, client Anna, relevant experience and tone. Show a full client proposal in paragraphs. Keep editorial advice separate. Explain supplying the task and experience and reviewing the reply. | Client Update Writer |
| `client_update_writer` · decorative mode labels and reply bubble | Three working tabs. A homepage progress update for Friday, a draft reply to the extra blog request and earlier deadline, and a 50% advance request. Give each its own input, context and finished message. Explain mode choice and review before sending. | Acceptance Builder |
| `acceptance_builder` · summary rows | Two working tabs. Draft criteria for the yoga brief with assumptions, deliverables and open questions. Check partial work against four criteria, including the missing mobile result, and show the verdict and fixes. Explain the different inputs. | Brief Decoder |
| `document_summary` · excerpt and task-oriented bullets | Retain the article about the AI support assistant pilot. Give one illustrative summary in three points. Open an article or PDF in desktop Chrome, click the extension icon, select a mode and read the side panel. | Prompt Optimizer |
| `prompt_optimizer` · compact prompt and changes | One “Improve prompt” example. Turn the rough Instagram course request into a structured prompt. Explain the edits separately. Enter text, improve it, inspect explanations when available and copy the prompt. Omit the demo check mode. | Document Summary |

- Extend the existing typed product entries with presentation references, next ID and confirmed external links. Reuse `findTool`, `workshopTools`, `ToolCard`, `useLocalizedTools` and `ToolCollection` where appropriate. Next stays in the same workshop with a single localized description action, no data transfer. Preserve search, filters, one-action cards, workshop return, mobile menu and history scroll. Web primary “View example” targets the local example. No work form.
- Use `shared/ui/SegmentedTabs` only for three and two modes, including roving focus, arrows, Home/End, connected panels and active content. Keep one localized source for visible result blocks and plain-text serialization, including list markers and blank lines. “Copy” copies the active result alone, including only the improved prompt for Prompt Optimizer. Await clipboard success before announcing “Copied” via a live status. On rejection or insecure/unavailable clipboard keep selectable text and give manual instructions. Reset feedback on tab/product change and ignore late writes to inactive examples.
- In `web/messages/{ru,en,de,es,fr,it,pt}.json` keep parity, localized quantities, plural rules, labels and errors. Scope long example messages to details so discovery does not ship the full set. Conditions cover usage, supported modes, confirmed free and paid terms, privacy and supported interface languages. Use the Portal language registry for web interfaces, including Brazilian Portuguese. Hide unconfirmed extension lists. Do not infer output languages from interface locales.
- Use one localized disclosure on all six pages. Explain that **using the tool** sends content to the service and AI provider. Warn against passwords, keys and payment card details. Link via `shared/config/legal-links.ts::CANONICAL_LEGAL_PATH_BY_SLUG.privacy` with a normal anchor to `/ru/privacy`, mark it as a Russian-language draft in every locale. Leave legal sources untouched.
- Both extensions use a user-activated external link only. Desktop “Install extension” leads to the store. Explain adding the extension there and launching from Chrome's extensions menu, including for existing installations. On phones show “Open in Chrome Web Store” and explain the desktop Chrome requirement. Keep examples and eligible purchase actions on mobile. No prefetch, install detection, redirects or auto-launch. Use the exact [Prompt Optimizer](https://chromewebstore.google.com/detail/promptoptimizer-%E2%80%93-ai-prom/fbageijibmjblopdbgpdcpkojhnjjbpe) and [Document Summary](https://chromewebstore.google.com/detail/document-summary/ecjphjfehkdpkbppifhaacdeepcaglbk) destinations. Check PromptTune `backend/app/api/v1/auth.py`, `extension/shared/portal-url.ts` and `extension/entrypoints/popup/components/{AccountControl,OptimizerResult}.tsx`. Its bare localized description URL has no query or fragment and stays separate from extension authorization.
- **Document Summary correction.** Keep `document_summary` as the provisional route key. Its store ID proves no commercial identity or access. Show “Free quota information is currently unavailable” with a source TODO to connect the future API and remove the placeholder. Replace speculative text in `Catalog.products.documentSummary`, the shared preview, Home C and catalog cards, `Welcome.ai` (the workshop description actually renders on `/welcome`), and `Workshop.ai.documentSummary.step` on `/workshops/ai`. Audit the task labels, hero and Next card too. Keep the generic Home note. No TXT upload, dedicated extraction of numbers, dates, tasks or owners, open-question lists or guaranteed result length. Three points describe this prepared example only.

## Sequential Implementation Steps

One cumulative branch and one future PR. Each step leaves a usable journey. Keep all new automated coverage with its change. Document contract and behavior changes as they land. Read the relevant decision sections and verification instructions before each step. The proposed titles below do not authorize Git operations.

### Check commands for the steps

Run from the Portal root in the prepared environment. Use the filenames listed in each step as filters, adding any new suites. The examples below show the exact invocation forms.

| Check | Invocation |
| --- | --- |
| API contract | `npm run generate` then `npm run generate:check`. Review all generated differences. |
| API static | `python scripts/repo.py lint api` and `npm run architecture:check` |
| Fast API | `npm run test:api:fast -- --pytest-args apps/api/tests/test_source_composition.py apps/api/tests/test_architecture.py -q` |
| PostgreSQL | `npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_catalog_api.py -q` |
| Web components | `npm --workspace @anytoolai/web run test:components -- tests/components/CatalogPreview.test.tsx` |
| Web static | `npm run test:boundaries:web`, `npm run typecheck:web`, `npm run lint:web` and `npm run architecture:check` |
| Browser | `npm run test:e2e -- catalog-preview.spec.ts` using `apps/web/e2e/` specs. Check the Playwright harness, target and ports before starting it. |
| Docs and diff | `npm run docs:check`, `git diff --check`, review changed and new files and `git --no-optional-locks status --short --untracked-files=all` |

Follow `docs/engineering/TESTING.md`, the test runner, Makefile and harness. Apply the existing format conventions to touched code only. Check environment overrides, isolated targets, preinstalled dependencies, available images and local browser before running tests. Use `make test_db_up` and `make test_db_stop` only for a fresh dedicated instance owned by this run. No shared reset or blanket cleanup. Keep raw mail, traces and credentials private. Record unavailable checks with commands to rerun. No package installation, network access, image pulls or external writes are implied by a check.

### Step 1 — Serve the independent public quota contract

**Start and result.** Verify the dedicated DEV-1089 worktree and follow **Implementation handoff**. Verify this active plan and its portable references before implementation. Read A and both peer plans in full. Neither peer merge is required. A browser can request one public policy from Portal on either PromptTune version without a commercial or personal dependency.

**Work.** Extend `api/composition/sources.py`, the integration boundary and `domains/catalog/router.py` as in A. Keep the public pool uninitialized without configured sources. Retain the owning origin alongside the selected technical source without exposing its secret. Add a `web/shared/api/catalog.ts` adapter using the generated response type. Document the public contract, trust boundary and failures in `docs/integrations/{platform-kernel,external-backend-integration}.md`.

**Proof.** Run API contract, API static, fast API (`test_source_composition.py`, `test_any766_technical_sources.py`, `test_architecture.py` and focused new quota cases), web static, `CatalogTransport.test.ts` and docs/diff. Use injected HTTP transports and ASGI to assert the full A matrix, exact paths and absence of credentials on successive reads after Set-Cookie, including with inbound Portal auth. Test a changed count, both dimensions, calendar versus anniversary semantics, legacy, null, malformed, wrong ID, oversized, timeout, redirect, 404, 5xx and recovery. Verify custom owner, empty scope, no legacy PromptTune fallback and no DB, manifest, LBX, guest or personal calls. Assert exact generated success and error shapes.

**AI execution prompt**

```text
Execute only Step 1 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Read A and both peer plans from Implementation handoff in full.
Inspect the actual peer worktrees, including uncommitted and untracked changes.
Check PromptTune's quota_policy.py, public config and tests for the new field.
Cover both updated and legacy responses. Confirm Kernel's required nullable
quota_summary against its runtime-config tests and Portal integration guide.
Inspect composition/sources.py,
integrations/kernel/client.py and domains/catalog/router.py under apps/api/app.
Neither peer merge is required. Reuse configured owner selection with a separate
anonymous transport. Generate the contract and typed catalog read, document it and
prove source semantics, isolation, failures and retries with the Step 1 checks.
Check the active plan and portable links with npm run docs:check. Keep checkout
and visible pages unchanged.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

**Proposed commit**

`DEV-1089 - Expose anonymous product quotas through the Portal catalog`

### Step 2 — Publish periodic allowances and gate new sales

**Start and result.** Build on Step 1's contract generation. The current page still supports complete purchases. An incomplete periodic offer cannot expose a new-sale price or start a review.

**Work.** Implement B in `catalog/{router,admission,product_link,technical_offer}.py` and the published terms binding where required. Share the typed sale decision at a layer usable by Catalog and Billing without a circular feature import. Use it for `CatalogPreviewClient` rendering and `onOfferAvailability`, the existing new-review path and later checkout. Keep the ID and commercial flag in one dependency-neutral registry shared by presentation and checkout. Leave icons, content and other presentation mappings in Catalog. Update `docs/product/ru-mvp.md` with actual sale evidence requirements.

**Proof.** Run API contract and static, fast `test_catalog_admission.py` and `test_any765_purchase_terms.py`, PostgreSQL `test_catalog_api.py`, `test_any766_technical_sources_postgres.py`, `test_any766_purchase_terms_postgres.py`, `test_any765_purchase_terms_postgres.py` and `test_any937_one_time_purchase_postgres.py`. Compare preview, review and confirmation for v3/v4, exact decimals and scale, technical quantity different from commercial quantity, zero, missing pair, absent, disabled or mismatched metric, owner, unit and simulated provenance. Keep legacy v2 and development history tests. Assert unchanged one-time JSON, admission and replay.

Extend the purchase HTTP cases using `test_any766_purchase_terms_postgres.py` and the ASGI client pattern in `test_any766_technical_sources_postgres.py`. After a successful review, change one controlled source at a time and confirm the reviewed request through `POST /api/purchase-intents`.

- Keep the product enabled and make the offer incomplete for `409 purchase_offer_unavailable`. Separately disable the selected metric for `503 purchase_technical_terms_unavailable`.
- Disable the product, then test its removal in a separate valid manifest fixture. Keep each manifest internally consistent and refresh its version. Assert `GET /api/catalog/products/{id}` returns 404 and confirmation returns 503, both with `detail.code = catalog_product_not_found`. Preserve the API behavior.
- For each rejection verify `service.pin_purchase` was never called and no intent, consent, hold or external create resulted. In a separate accepted case disable or remove the product and replay the original key and body. Verify the saved snapshot returns before live preflight without a duplicate.

Run web static, `CatalogTransport.test.ts`, `CatalogPreview.test.tsx`, `any766-purchase-terms.test.tsx`, existing purchase suites, `catalog-preview.spec.ts`, `catalog-stored-preview.spec.ts`, `any709-purchase.spec.ts` and docs/diff. The existing `apps/web/tests/fixtures/catalog.ts::simulatedProduct` lacks a periodic allowance. Keep this negative case. Use a separate complete configured fixture for positive prices, exact money formatting and buy actions. Update price-only stored-preview expectations while retaining raw legacy API coverage. Confirm a held purchase remains visible in every negative case.

**AI execution prompt**

```text
Execute only Step 2 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Start with Step 1 integrated. Follow B and C's Confirmation outcomes. Inspect
domains/catalog/router.py, admission.py, composition/purchase_terms.py and
domains/purchases/technical_terms.py. Reuse published validation for preview and
checkout. Generate the contract and share one web gate with CatalogPreviewClient
and ProductBilling. Run Step 2 checks for exact money, zero, legacy, one-time
compatibility and held purchases. After review, prove pre-pin refusals for
409 purchase_offer_unavailable and 503 purchase_technical_terms_unavailable.
For a disabled or missing manifest product, assert catalog GET 404 versus
confirmation POST 503 catalog_product_not_found, no pin and no writes. Preserve
these statuses, accepted same-key replay and the working public review path.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

**Proposed commit**

`DEV-1089 - Require published allowances for periodic offers`

### Step 3 — Complete verified checkout in the existing account

**Start and result.** Step 2 is available. A verified buyer entering by product or intent can review, confirm, prepare, resume, see accepted terms and explicitly pay entirely in the account. The existing product path can still prepare and link to that selection.

**Work.** Implement C and apply the ownership rules in **Overlap with ANY-951**. Characterize the old flow first. Extract the shared Billing state and display from `ProductBilling`, then wire the account route, `AccountClient` and `AccountBilling.Cabinet`. Keep the session wrapper on the product until Step 5. Integrate inventory, poll, guarded actions and explicit Widget opening as one change. Preserve both authentication guards and the server purchase boundary. Update the purchase walkthrough in `docs/engineering/ANY-709-billing-runbook.md`, including the limits of simulated legacy previews.

Handle the notice-plus-product account route now. Reserve its product before inventory resolution, including empty and failed current reads. Keep the notice in the original tab through verification. In the shared `ProductBilling` confirmation handler implement C’s **Confirmation outcomes** for both hosts. Retain the current server replay and pin boundaries.

**Proof.** Run web static and component cases in `any709-{cabinet,step2,step4}.test.tsx`, `any709-billing-timeouts.test.ts`, `any766-purchase-terms.test.tsx`, `any765-paid-access.test.tsx`, `any766-paid-usage.test.tsx`, `any766-kernel-launch.test.tsx`, `AccountClient.test.tsx` and `SessionRaces.test.tsx`. Exercise `any709-purchase.spec.ts` and `any765-paid-access.spec.ts` on desktop and mobile. Replace automatic opening assertions with zero bootstraps before the account click, one correct target after it and separate account-only viewing. Keep existing delay, scrolling, focus, SDK cleanup and session assertions.

Extend `AccountClient.test.tsx` and `any709-cabinet.test.tsx` with notice plus product, the selected unfinished hold, a sole unrelated purchase, delayed list and failed current. Migrate the confirmation cases in `any709-step4.test.tsx` and `any766-purchase-terms.test.tsx` to exercise the shared handler. In `any709-purchase.spec.ts` capture review count, keys, bodies, advances and bootstraps. Exercise all three pre-pin codes, including `503 catalog_product_not_found` for a disabled or removed product. Assert removal of the rejected form and retry action, a new review, unchecked consents and a new key after restoration. Also test a lost response followed by that typed refusal on retry, a late saved intent, a generic 5xx and `billing_busy`. Keep the earlier unresolved request frozen and the accepted intent recoverable. Verify the refusal and uncertainty rows below. Run the combined ANY-951 status and labeling cases on this base.

Run PostgreSQL `test_any709_{step3,cabinet,product_identity}_postgres.py`, `test_any766_purchase_terms_postgres.py`, `test_any937_one_time_purchase_postgres.py` and `test_paid_access_read_postgres.py` plus docs/diff. Prove the selection, race, outage and refusal cases in Final Verification, including both `price_before_widget` and `unsellable_before_widget`. Keep the old link path runnable until Step 5. Do not start the switch if direct account checkout or recovery is broken.

**AI execution prompt**

```text
Execute only Step 3 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Start after Step 2. Read C, Overlap with ANY-951 and the billing authority chain.
Reuse ProductBilling, PurchaseTerms, AccountBilling, useAccountPurchases, status
polling and useBillingWidget. Deliver verified account checkout through explicit
pay and separate LBX viewing. Accept product plus purchaseUnavailable=1 without
another product's default. For definitive confirmation refusals handle
409 purchase_offer_unavailable, 503 purchase_technical_terms_unavailable and
503 catalog_product_not_found. Discard stale form and key, then require fresh
review, consent and key after recovery. A GET 404 or a refused retry cannot
settle an earlier uncertain submission. Test frozen same-key recovery, contention
and adoption of an existing intent without duplicates. Keep the old public path
with selection-only handoff. Run Step 3 checks. Test combined status and SIMULATED
parity with the integrated ANY-951(#213). Leave public cutover and mail for later.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

**Proposed commit**

`DEV-1089 - Complete purchase review and explicit payment in the account`

### Step 4 — Carry product and language through verification

**Start and result.** Step 3 resolves an explicit product. A guest can reach the same checkout after sign-in, registration, verification, resend or a new authenticated session, including the mail tab.

**Work.** Implement D through the current auth service, mail construction, typed adapters, account and verification screens. Include the original-tab refresh and header entry. Regenerate HTTP contracts. Document the optional navigation hint, privacy properties, old links and manual test mailbox setup. Retain ordinary authorization and recovery journeys.

**Proof.** Run API contract and static, fast `test_api_email_verification.py` and `test_email.py`, PostgreSQL `test_email_verification_persistence_postgres.py`, web static and docs/diff. Run `AuthContractValidation.test.ts` and `{AccountClient,AuthForm,HeaderAccount,EmailVerificationClient,LocaleSwitcher,SessionRaces,BackendAuthorization}.test.tsx`. Exercise `email-verification.spec.ts`, `auth-keyboard.spec.ts`, `auth-legal-links.spec.ts`, `password-reset.spec.ts`, `session-races.spec.ts` and `any766-backend-authorization.spec.ts`. Test both mail types and old bodies, encoded IDs, rejected hints, token scrubbing, invalid/expired link, wrong user, no session, two tabs, two products, relogin and route changes. Confirm both tabs recover without automatic checkout commands. Test an actual mail link on the isolated stack in Step 7. Start a guest on the marked return with a sole unrelated purchase in the account. Verify `purchaseUnavailable=1` remains in the original tab’s URL and the notice stays visible after registration, resend and “I verified my email”. Inspect both mail flows. The checkout context consists of the locale in the path and product in the fragment. Assert no notice flag in either mail link or the new tab’s account URL, and no replay of the old notice there. Both tabs must resolve the chosen product in the selected language without defaulting to the unrelated purchase.

**AI execution prompt**

```text
Execute only Step 4 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Start after Step 3. Follow D and C's routing rules. Reuse the identity router,
email_verification service, mail URL builder, AccountClient, AuthForm,
HeaderAccount, EmailVerificationPending and EmailVerificationClient. Add only the
optional product hint and localized checkout return. Generate contracts and run
Step 4 checks. Prove both tabs, resend, old mail, session guards and ordinary
auth. For a marked Kernel return, keep purchaseUnavailable=1 and its notice
in the original tab through verification and recheck. Pass only product and
locale as checkout context in both mail flows. Verify the new tab returns to
that product without the old notice or an unrelated default purchase.
No general auth redesign or automatic financial action.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

**Proposed commit**

`DEV-1089 - Preserve checkout selection through email verification`

### Step 5 — Switch product pages to a read-only handoff

**Start and result.** Require working Steps 1–4, including direct account recovery and the email path. From every existing description, all purchase operations now take place in the account. Free, commercial and continuation reads can fail independently.

**Work.** Implement the read model and purchase block in E. Keep both existing product and account routes. Render identical public Conditions, the common warning and legal link, and sale/continue anchors for the six IDs. Retire the old public checkout mount and obsolete exports after migrating its tests. Implement E’s Kernel denial return using the product-aware account destination from Step 3. Update the ANY-934 route description in `docs/product/ru-mvp.md` and check its reference from `docs/integrations/platform-kernel.md`. Preserve generic ID fallback and the Document Summary guard. Reuse Step 2 presenters and Step 3 navigation. Update all seven catalogs. Preserve the compact content until Step 6.

**Proof.** Run web static, catalog and billing components, `SessionRaces.test.tsx`, `any766-kernel-launch.test.tsx` and browser `catalog-preview`, `catalog-stored-preview`, `any709-purchase`, `any765-paid-access`, `portal-ru` and `public-routes` specs plus docs/diff. Update request allowlists precisely. Assert independence across A, B and E, including stale navigation and delayed success. Inspect browser requests from anonymous and verified sessions. No review, consent, advance, Widget, generation or direct peer call on detail. Follow the localized CTA all the way through account confirmation with the synthetic Widget. Confirm old product-page billing guarantees have an account test owner.

Update both existing redirect assertions. In `apps/web/tests/components/any709-step4.test.tsx` replace the notice-only `router.replace` expectation with the localized destination containing `purchaseUnavailable: "1"`, `product: "proposal_ai"` and the billing anchor. In `apps/web/e2e/catalog-preview.spec.ts` replace the end-anchored notice-only URL check. Verify the Portuguese account pathname, both query values, anchor and visible translated notice individually, without depending on parameter order. Add both Kernel return cases in the matrix and retain marked transient, non-sellable and ordinary unmarked controls. Check that a quota miss alone never redirects.

**AI execution prompt**

```text
Execute only Step 5 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Require working Steps 1–4 before cutover. Follow A–E. Reuse ProductDetailContent,
CatalogPreviewClient, read-only session lookup, shared terms and account links.
Move all public checkout commands into the account. Preserve dynamic IDs and
independent public terms. For from=paid-start-denied plus commercial 404
catalog_product_not_found, keep both purchaseUnavailable=1 and the original
product in the localized account. Update any709-step4.test.tsx,
catalog-preview.spec.ts and route docs. Prove selected hold recovery, no unrelated
single-item default and no redirect on other outcomes. Run Step 5 checks including
request allowlists, guest parity, outages, fresh consent versus frozen replay and
synthetic completion.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

**Proposed commit**

`DEV-1089 - Route public purchase actions to the localized account`

### Step 6 — Deliver six complete Bundle 3 descriptions

**Start and result.** Step 5 handles live terms and handoff. All six descriptions now match the agreed layout and content across seven locales. Guests can use all nine examples. Document Summary promises are consistent throughout discovery.

**Work.** Implement the visual and editorial map in E. Reuse the typed registry, shared cards and workshop navigation, accessible tabs and translation providers. Adapt full examples to real capabilities, map each Next action, implement store behavior and cross-page corrections. Update `docs/{DESIGN,PRODUCT}.md` and `docs/product/ru-mvp.md` to distinguish delivered 1.4 behavior from later stages and unresolved sources.

**Proof.** Run web static and `npm run build:web`, `{ToolCatalog,Workshop,DiscoveryControls,LocaleSwitcher,CatalogPreview}.test.tsx` plus new example/copy cases. Run `portal-ru`, `public-routes`, `portal-font`, `locale-routing`, `workshops`, `header-responsive`, `catalog-preview`, `shared-ui-keyboard`, `any709-purchase` and dedicated product-detail specs. Run docs/diff. Automate the navigation, nine exact clipboard results, tab behavior, failure fallback, locale coverage, corrected claims and no automatic external requests. Complete the visual and accessibility matrix below using rendered pages. Record intentional deviations from the demo.

**AI execution prompt**

```text
Execute only Step 6 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Start after Step 5. Read E and the design evidence. Use docs/DESIGN.md, Bundle 3,
the six local about pages, presentation.ts, ToolCard, ToolExample, WorkshopLink,
SegmentedTabs, Welcome and ToolCollection. Complete six layouts, nine examples,
copying, next links, seven locales, extension actions and all Document Summary
corrections. Preserve account handoff and the product-aware Kernel return. Run
Step 6 checks and the visual and accessibility matrix. Keep later stages and demo
claims out.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

**Proposed commit**

`DEV-1089 - Build six localized pages with examples and next steps`

### Step 7 — Verify Portal and assemble stage 1.4 evidence

**Start and result.** Steps 1–6 are present on DEV-1089. The reviewer can distinguish verified local behavior, peer delivery, real test payment, combined-branch evidence and outstanding launch requirements. No additional feature work or planned commit.

**Work and proof.** Execute **Final Verification & Review** below, including the two handoffs, three-service stack and separate LBX procedure if authorized and available. Investigate regressions, correct in-scope defects with their owning tests, rerun affected checks and refresh evidence on the resulting revision. Keep independent checks moving if a peer or environment is unavailable. Prepare the PR evidence in the report without publishing or updating Linear. Check the dedicated worktree and approved active plan in the proposed PR delta. Run the two Kernel return paths and compare definite pre-pin refusals with uncertain submissions. Apply **Overlap with ANY-951** on the actual integrated revision or record pending checks and their owner if the branches are separate.

**AI execution prompt**

```text
Execute only Step 7 of DEV-1089, Portal PR 3 of 3.
Work in the dedicated payments-portal worktree on codex/DEV-1089.
Verify inherited DEV-1071 (f6221069) and ANY-951 (3e714500) as ancestors of HEAD.
Verify the Git root, branch, base, HEAD and tracked and untracked changes.
Never edit the predecessor or shared runtime checkout. If the dedicated
worktree or base is missing, defer edits and report why.
Read docs/exec-plans/active/DEV-1089-implementation-plan.md in full.
Follow Implementation handoff for the DEV-1071 and ANY-951 integration checks.
Respect existing edits. Follow root and applicable API, web and docs AGENTS.md,
ARCHITECTURE.md and the plan's Implementation rules and non-goals.

Start with Steps 1–6 on DEV-1089. Read Final Verification & Review, Overlap with
ANY-951, both peer handoffs and the integration and billing runbooks. Check the
active plan and scoped PR delta. Run all nine Portal criteria, local checks,
paired regression and three-service matrix. Verify both Kernel 404 cases and
the original-tab notice versus the product-only localized email return. Test
all three pre-pin refusals including POST 503 catalog_product_not_found, renewed
consent after recovery, frozen retries and accepted replay. On the combined
revision test list 503 with selected card and summary parity, unaffected neighbor
and SIMULATED in both views. Separate pending or failed launch checks from
DEV-1089 regressions. Do not port ANY-951(#213). Use real test LBX only with
explicit authorization and prerequisites. Keep missing evidence open. Prepare
sanitized PR evidence without publishing or marking the ticket complete.

Preserve the stated contracts. If a prerequisite is missing, defer only dependent
work. Investigate failures or drift first. Resolve routine issues within scope. If
a material decision is needed, explain the evidence, ask one question with options
and a recommendation, and continue independent work. Fix regressions caused by
this change and rerun affected checks. Report behavior, files, limitations, manual
QA and passed, failed and unrun checks with reasons and acceptance impact.

This task grants no staging, commit, push, branch change, merge, rebase or edits
to other worktrees. Follow the user's data and local check rules. Require explicit
permission for installs, external access and any real external or production
mutations. Do not publish or edit Linear.
```

## Final Verification & Review

These are execution requirements. Only the baseline observations in **Evidence and boundaries** were performed during planning.

### Acceptance coverage

| DEV-1089 criterion | Step and required evidence |
| --- | --- |
| PR 1, both checkboxes | 1 and 7. Check PromptTune handoff, revision, anonymous non-mutating config, matching initial and renewal grant, separate bonus and unchanged extension compatibility. Require the updated live read before accepting the new field. |
| PR 2, all three checkboxes | 1 and 7. Check Kernel handoff, four real policies against serving configuration, no identity or spend, shared modes, null and independence from sale. No Kernel runtime or admission change. |
| Portal 1 · navigation and design | 6–7. Six URLs, Home C, catalog, both workshops, all locales, keyboard, tabs, copy, six Next edges and visual matrix. |
| Portal 2 · Conditions | 1–2, 5–7. Compare both audiences, live sources, both billing modes, no sale, outages, recovery and Document Summary 404. |
| Portal 3 · price without allowance | 2–3, 5, 7. Price-bearing incomplete response with and without an existing intent, no new action even by direct account URL. |
| Portal 4 · extensions | 6–7. Exact store hrefs, desktop and phone instructions, bare PromptTune return, no side effects. |
| Portal 5 · Document Summary | 6–7. Content audit across Home, catalog, Welcome, AI workshop and detail in seven locales. |
| Portal 6 · account checkout | 2–5, 7. Login, registration, re-login, original-tab notice and localized email return without that notice, multi-product choice including Kernel return, fresh consent after all three pre-pin refusals and `terms_changed`, frozen retry on uncertainty and click-only payment. |
| Portal 7 · recovery and tariff refusals | 3, 5, 7. Same saved terms and ID through catalog failure, including marked 404. Distinguish pre-pin refusal from changed price and withdrawal after preparation. |
| Portal 8 · local proof | 1, 7. Dedicated DEV-1089 delta with the active plan, commands, revisions, sanitized screenshots, joint results, substitutes and missing dependencies. Report combined ANY-951 status and labeling checks separately as launch conditions. |
| Portal 9 · integrated 1.4 | 7. One explicit test LBX payment and server-confirmed activation on the changed flow. **Open until proven.** |

### Local automation and browser review

- Follow the check table and run `npm run typecheck:web` separately. Use `npm run check:fast` during iteration if useful. On the final source state run `npm run check` including build and PostgreSQL, then `npm run test:e2e` and `npm run test:e2e:react-runtime` on the appropriate prepared harness. `RUN_E2E=true npm run check` can include the ordinary browser run. Avoid duplicate runs on unchanged inputs. Check `playwright*.config.ts` and `scripts/repo.py` for actual stack ownership. `npm run repo:up` can build images and fetch dependencies. Use it only when authorized. No tests against shared or production data.
- Compare all six RU and EN pages at **1280×600 and 390×844** against the December 19 pages and earlier captures. Save 24 first-screen comparisons and representative full-page, active-tab, unavailable, review, payment and narrow screen evidence. Wait for font and layout stabilization. Check content order, hierarchy, icon, accent, spacing, alignment, sticky navigation, cookie banner, readable price at the purchase target, task focus, wrapping, no horizontal page scroll and no clipped buttons. Include the mobile workshop re-entry case from DEV-1071.
- Visit all 42 localized direct routes and switch language in place. Verify route, metadata and translated examples without fallback keys. Exercise Home C, filtered catalog, both workshop paths, back/forward restoration, all Next edges and privacy links. Use keyboard-only and touch interaction. Check visible focus, skip/anchor targets, semantic headings, accessible names, active tab state, status announcements, WCAG AA contrast, zoom and reduced motion. Test every copy result and rejection. No request to a model, store, execution or checkout endpoint from these interactions. Inspect destinations locally. External store availability requires authorized access.
- Verify PromptTune's `/v1/auth/config` purchase destination and extension URL validation. Follow the bare URL through the installed test extension when available, independently from its authorization button. Otherwise record link validation and mark extension interaction unverified. Exercise phone and desktop actions for both products. Compare the seven localized Document Summary claims on all surfaces in E.

### Joint Portal, Kernel and PromptTune run

1. Record the exact three revisions, worktree differences, deployment profile, origins and health. Compare peer tests and documentation with both plans listed in **Implementation handoff**. Confirm the running PromptTune instance serves the updated `free_quota` field before claiming integration coverage. Keep an injected legacy response for regression. Report any missing live evidence separately.
2. Use a dedicated prepared Portal web/API instance from **the dedicated DEV-1089 worktree** with isolated test DB, mail sink and matching `APP_PUBLIC_BASE_URL`, web API origin and CORS. Use `local-runtime/run.py` in the research workspace as a wiring reference only. Its hardcoded Portal path and ports select the other checkout. Keep the existing stack intact. Use free ports and corresponding peer callbacks for a separate stack. Check actual process roots and build revision. Route the four IDs via the configured Kernel API/ingress and `prompt_optimizer` to PromptTune using `BACKEND_CONSUMERS`. Use matching isolated tenant, region and service configuration for commercial and paid reads. No credentials in evidence. Confirm readiness separately for each operation. Anonymous checks can proceed during DB failures. Auth and payment need a healthy isolated environment.
3. Compare anonymous source JSON and schemas, Portal JSON and browser text. For each ID repeat the read and compare the serving policy, never a client constant. Use the following paths with the tested origins. Observe outbound requests through test transport assertions or sanitized local instrumentation. Check that the browser contacts only Portal for quota data.

   | Product set | Peer | Portal |
   | --- | --- | --- |
   | Four Kernel IDs in A | `/v1/products/{id}/runtime-config` on Kernel API and ingress | `/api/catalog/free-quota/{id}` and `/api/catalog/products/{id}` |
   | Prompt Optimizer | `/v1/config` on both API versions | Same two Portal paths with `prompt_optimizer` |
   | Document Summary | No quota request | Commercial 404 leaves description, store link and placeholder available |

4. Compare the loaded Conditions for guest and verified owner, including one with an active purchase. Check no policy for Client Update Writer, one shared pool for Acceptance Builder, distinct Kernel calendar grouping and installation-based PromptTune renewal. Capture old, updated and changed-value cases. Compare generated and served OpenAPI for Portal, live Kernel required-nullable fields and both PromptTune versions. Missing updated live evidence blocks only the corresponding acceptance.
5. Supplement the real reads with isolated HTTP test doubles at the peer boundary through the **real Portal API**, then verify browser rendering. Cover every A row including missing fields, null, wrong product, bad type, unsupported unit/period/scope/dimension, malformed body, unknown product, 404, rate limit, timeout and 5xx. Restore a valid response and retry just that source. Delay the previous route's response. With a valid offer, quota errors must preserve price and checkout. With valid free terms, independently exercise disabled commercial admission, absent manifest product, unmapped offer, incomplete or unsupported terms, commercial 404/503, LBX absent and failing. Restore catalog independently. Include successful package and periodic cases through review. Label all substitutions. Do not disable real peer services or change product YAML for fault injection.
6. With the real Portal session and test mail sink, exercise account entry and the checkout cases below. Use an isolated approved LBX substitute where needed for local command coverage. If only browser intercepts or API fixtures are available, identify their exact boundary and leave unobserved joint behavior pending. Never count a mocked payment as activation. For Kernel, verify the denial destination generated by `portalPaidDenialDestination` against `apps/web-mirror/test/paidProductJourney.test.tsx` and follow the marked link in the tested locale. Exercise a commercial 404 in an isolated fixture for each ownership case. Record whether the denial itself was observed or simulated.

**Additional Portal–Kernel regression.** Follow `docs/integrations/platform-kernel.md` and `tools/joint_paid_runtime/README.md`. On the intended clean pair with prepared environments and local test images, set `ANY766_KERNEL_ROOT` to the matching checkout. Use `./.venv/bin/python tools/joint_paid_runtime/runtime.py --browser` for verified login, paid access, Kernel launch, execution and Portal usage. Use the guide's fresh private `TMPDIR` procedure with `./.venv/bin/python -m pytest -q tools/joint_paid_runtime/tests` for HTTP coverage. Do not run another Next build/dev server against that checkout concurrently. Verify `sources.json` and record external substitutes. The existing dirty Kernel worktree is unsuitable for clean-pair evidence. Use a prepared clean pair when available or mark Pending. This harness covers neither PromptTune nor test LBX.

### Checkout and recovery matrix

| Scenario | Required observations |
| --- | --- |
| Guest to account | Retain language and product from link to login, registration, mail, resend, same/new tab, re-login and original-tab recheck. For a marked Kernel return, verify the original tab retains `purchaseUnavailable=1` and its notice after recheck. Registration and resend links carry product and locale only as checkout context. The mail tab returns to that product without the old flag or notice. No extra consent, purchase or Widget request on entry. Access a valid mail link after sign-out and confirm explicitly. Guard expired links and account changes. |
| Only Brief Decoder held, open ProposalAI | ProposalAI remains selected before and after late inventory. Review ProposalAI only when current is confirmed empty. Repeat with an existing ProposalAI hold, multiple pages, absent list, list 503, exact stale/released ID and deliberate account-only choice. Never select Brief Decoder implicitly. |
| Kernel marked 404 with an unfinished ProposalAI intent | Follow `/[locale]/products/proposal_ai?from=paid-start-denied`. Verify the notice, locale, product and billing target. Verify current is read for ProposalAI despite the 404. Show that intent’s accepted terms and authorized actions. Continue by its ID without another review, confirm or automatic advance or payment. |
| Kernel marked 404 with only Brief Decoder held | Return for ProposalAI. Verify the notice and explicit product before and after the single Brief Decoder result. With current empty show unavailable for ProposalAI. With current failed offer a scoped retry. Never auto-select, advance or pay Brief Decoder. Repeat after sign-in and reload. |
| Review and confirmation | Compare preview, review, accepted snapshot and documents. Missing consent blocks submit. Change price, mapping, technical meaning or legal version before confirmation in controlled tests. For `terms_changed` require a new valid review and all consents again. No new review for missing periodic quantity or unit. |
| Definitive rejection before pinning | After a valid review, confirm separately against `409 purchase_offer_unavailable`, `503 purchase_technical_terms_unavailable` and `503 catalog_product_not_found`. For product disablement and removal verify the paired catalog GET 404 and confirmation POST 503 with the same code. Assert no `pin_purchase` call. Remove the old form and retry-confirm action. Confirm no persisted consent, intent, advance or Widget. Restore the offer, including a case with unchanged terms. Require another current check, a second review, unchecked documents and a new key. Only explicit renewed consent and confirmation can submit the new body. If a hold appeared meanwhile, resume it. |
| Concurrency and uncertainty | Double click, two tabs, timeout or lost response after commit, generic 5xx, empty early read, failed catalog refresh, interrupted advance, stale poll, session refusal and identity change. Include a lost confirmation followed by `503 catalog_product_not_found` on explicit retry. Neither that response nor a catalog 404 resolves the first attempt. No new review or key while unresolved. If a saved intent appears, adopt it without resubmission. Otherwise assert disabled consent controls, one review and identical key and serialized body on explicit retry. Test `503 billing_busy` separately for same-key recovery. Assert one hold, one accepted consent set, no duplicate create and no cross-user UI. Preserve pause, refresh and safe recovery. |
| Catalog loss after preparation | Enter from account selection, product continuation and saved ID with 404/503 or incomplete current offer. Inspect original amount, unit, period and accepted terms. Reuse that intent. Verify same-key replay still returns the accepted snapshot if the product is disabled or removed. Server may still allow its original tariff. Catalog loss alone never authorizes payment or forces a new purchase. |
| Original one-time price changed, then separate withdrawn case | With controlled LBX responses after preparation, click Pay once. Check refusal, exact status re-read, held `manual_review` and reason, unchanged accepted snapshot, one agreement, no subscription or assignment, no SDK host and no second purchase. Retry a failed status read. Distinguish temporary offer verification failure from definitive rejection. |
| Widget lifecycle | Zero payment bootstrap calls on review completion, load, selection, history or focus. Exactly one targeted request per explicit allowed click. Verify periodic and pre-subscription package states, SDK failure, close/dispose, retry, selection loss and refresh. Check separate account-only bootstrap without intent or purchase writes. No optimistic activation. |
| Combined ANY-951 · fallback card and summary | Return 503 for `GET /api/purchase-intents` while the exact held purchase, explicit targeted bootstrap and paid read succeed. Supply two products through paid data so the fallback cards actually render. At eligible Widget READY the selected card and summary both show checking. The neighboring product keeps its own status. Verify parity on return, timeout, confirmed access and list recovery. Require `purchase_progress.status = confirmed_package` for the selected purchase ID plus a grant and allowance for its product. No other product or older intent can confirm it. A changed selection or session clears stale status. |
| Combined ANY-951 · allowance provenance | For a confirmed package with `SIMULATED` allowance, independently assert the visible test label, product, quantity and unit in both the selected card and `FirstPackageSummary`. Check fallback and normal list rendering. A configured allowance has no simulated label. Record both integrated cases using the launch rules above. |

### Separate test LBX acceptance

**Pending at planning time.** The local stack has no configured LBX. A synthetic Widget, a previous ANY-951(#213) payment, a linked intent or passing local tests cannot close this criterion.

1. With explicit permission for the test systems and payment, follow **Local purchase through paid access** in `docs/engineering/ANY-709-billing-runbook.md`. Verify a non-production Portal, approved test buyer, SMTP sink, test LBX seller, account, credentials, Widget origin, payment method and current offer. Check `BILLING_WORKER_ENABLED=true`, explicit `PAID_ACCESS_CLOCK_SKEW_SECONDS` from 1 to 299, readiness and billing `running`. Use an enabled product with a matching enabled metric, unit, approved published quantity and working backend ownership. Prefer an already prepared offer. Any required publication or test setup writes need separate authority. Do not infer sellability from local Kernel overrides.
2. Open one of the **six actual descriptions** with a configured offer. Record the locale and product. Follow the localized CTA to the account, sign in or register and verify, review the confirmed amount and technical terms, consent and confirm once. Check the saved purchase and target. Verify no Widget until explicit Pay. Use the official test Widget to pay the intended agreement. Close or return and refresh through the normal account flow.
3. Confirm the recorded test payment, correct agreement and active unblocked subscription in test LBX. Observe server reconciliation through exact purchase status and `/api/paid-access`. Verify the selected product in `grants`, `products[].status = confirmed` and the matching metered allowance, metric, quantity and unit. Check the account displays the same access after reload. Preserve package funding order and verify no duplicate intent. Record sanitized before/after evidence and timings. If pending, inspect the worker and server facts without another payment. Report the last proven transition and remaining dependency.
4. One confirmed offer meets this gate. Leave all-product activation and return coverage to 4.2. If unavailable, state the missing permission, configuration or failed transition and the exact continuation point. Keep stage 1.4 open.

### Final diff and handoff

Review the DEV-1089 worktree delta against the inherited DEV-1071 base (`git diff f6221069` plus untracked files). Separately compare with main to identify inherited changes. After DEV-1071 lands, recheck the actual PR delta against main and rerun affected checks. Flag any predecessor-only changes still present after integration. Check that the proposed PR contains `docs/exec-plans/active/DEV-1089-implementation-plan.md`, preserves its approved decisions, has no broken peer links or private machine paths and attributes the workshop work to DEV-1071. Inspect untracked files, generated schemas and any integration changes from ANY-951(#213). Apply `docs/engineering/review-checklists/correctness.md` and applicable risk checklists. Inspect sanitized local runtime errors and request counts. Check for accidental unrelated edits, secrets, leaked mail fragments, duplicated quotas, alternate payment triggers, legal edits, migration drift or later-stage work. Rerun affected checks after changes.

Prepare evidence for one high-risk PR titled `DEV-1089 - Publish six product pages and complete checkout in the account`. Use `.github/pull_request_template.md` with exactly [the DEV-1089 URL](https://linear.app/paveldik/issue/DEV-1089) on its own line in **Linear issue**. Include the baseline, passed, failed, blocked and skipped criteria, commands, revisions, timings, visual and accessibility evidence, test doubles, peer PRs and remaining dependencies. Refresh affected evidence after integration. Keep raw logs private. Report local verification, real test LBX acceptance and combined-branch launch checks separately. For each unresolved ANY-951 case give its evidence, owner, launch impact and exact retest. Leave publication and merge to the authorized owner.

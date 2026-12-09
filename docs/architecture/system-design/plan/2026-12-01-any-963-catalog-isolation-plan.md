# ANY-963 Catalog Isolation Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for native execution. Steps use checkbox syntax (`- [ ]`) for tracking.

**Goal:** Keep products from healthy backends discoverable and eligible for the existing purchase flow when another backend fails.

**Architecture:** Read live manifests independently inside the Portal API. Per-source admission lanes bound concurrent work while a request deadline bounds aggregation. A source outage affects only that request's list. Every new request attempts the applicable sources again, subject to normal admission and deadlines.

**Tech stack:** FastAPI/Pydantic settings and response models, asyncio/HTTPX, generated TypeScript, Next.js/next-intl, pytest, Vitest and Playwright.

**Spec:** [ANY-963](https://linear.app/paveldik/issue/ANY-963) and the [team lead decision dated 2026-12-02](https://linear.app/paveldik/issue/ANY-963#comment-e8ffe343-e75b-4fc0-b877-7f20453d38ab). The initial [implementation proposal](https://linear.app/paveldik/issue/ANY-963#comment-272ec984-12b3-4f39-b80b-bc5ad1236676) and [observability proposal](https://linear.app/paveldik/issue/ANY-963#comment-8523141b-4909-4a06-beb0-888de86baa69) preceded this decision. The first local implementation included a breaker and experimental Docker log delivery. Those decisions are superseded. New metrics, traces and alerts belong to [ANY-971](https://linear.app/paveldik/issue/ANY-971).

## Global constraints

- Continue on `codex/any-963-catalog-isolation` at base `7826d696a9a0aa6c69b0a395053201e7d08efd29`. Use the existing D: harness and preserve parallel work.
- Preserve source ownership, validation, stable order, no-store, Bundle 3 and the existing seven locales. Preserve fresh selected-owner and commercial checks, immutable accepted terms, financial recovery, rights and history. Apply the [billing ownership ADR](../../decisions/0005-external-billing-boundary.md) and [live-source amendment](../../../superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md).
- Keep Redis, circuit breakers, new telemetry and developer notifications outside delivery. Preserve log rotation, existing instrumentation, and existing production sales gates. Real Optimizer acceptance stays with [ANY-833](https://linear.app/paveldik/issue/ANY-833).
- Keep local changes and ignored evidence in the fork. Publishing, Linear mutations and deployment require separate instructions.

## List results

| Applicable source outcomes | API and UI |
| --- | --- |
| All respond validly | `200 complete`, ordinary list or valid empty |
| A configured registry contains only empty allowlists | `200 complete` with an empty list and zero source calls |
| No registry or legacy Kernel connection is configured | `503 catalog_unavailable` with reason `kernel_not_configured` and Retry |
| At least one valid response and at least one unavailable response | `200 partial` with available products and a localized warning. A valid empty response still counts as a success. |
| All applicable sources unavailable | `503 catalog_unavailable` with reason `catalog_sources_unavailable` and Retry |

## Budgets and ownership

| Environment variable | Default | Scope |
| --- | --- | --- |
| `CATALOG_SOURCE_TIMEOUT_SECONDS` | `2.0` | Each admitted source, including HTTP retries and cleanup |
| `CATALOG_TOTAL_TIMEOUT_SECONDS` | `3.0` | Whole list, including queueing and cleanup |

Both values must be finite and between 0.001 and 120 seconds inclusive. The existing preflight cleanup allowance is capped at half of each catalog budget. Small valid catalog budgets remain usable and preserve a positive cleanup allowance. The overall clock starts before spawning any source reads. At admission, each source gets the earlier of the existing overall deadline and its own deadline. Either configured value may be smaller. The API retains completed healthy results and cancels request-owned unfinished work. Preflight keeps protected HTTP cleanup attached to its original budget and releases the slot when cleanup exits.

`Settings` owns the values and composition supplies them once to `CatalogDiscovery`. The route calls `CatalogDiscovery.read()` and joins its disconnect watcher. Per-source lanes use up to four active budgets and four FIFO waiters, capped by the existing preflight capacity values. Across 16 configured sources, a process can admit at most 64 active and 64 queued discovery budgets. An expired waiter starts no HTTP. A full lane refuses only its source. Existing selected-owner admission, purchase, and usage paths retain their existing budgets. A successful response is formed from results completed in the current request.

Keep safe, bounded `catalog_source_outcome` events through the existing logger. Restore the original Compose logging configuration. Existing 10 MB by three file rotation stays in place. Configure deadlines in both environment examples and forward them through development, agent, and production Compose and the local harness.

## Review focus

- Retry a failed source on the very next admitted request and include its result if it recovers.
- Keep a complete healthy result when its sibling expires. Track protected cleanup through expiry and actual client disconnect.
- Run a shorter overall budget alongside a longer source budget. Show that each separate setting controls its deadline.
- Exercise both owner directions through catalog, current detail and purchase. A selected-owner outage blocks new acceptance without changing history.

## Execution

Run commands from `D:/Devpy/payments-portal-any963` after loading `. .\.harness\activate.ps1`.

### Task 1 — Characterize the new contract

- [x] Add failing next-request recovery and configured deadline regressions in `apps/api/tests/test_any766_technical_sources.py`. Add Settings validation and local harness/Compose forwarding assertions. Keep established failure, concurrency, and completeness coverage.
- [x] Run the focused red regressions and confirm failures arise from old source pause or hard-coded settings.

### Task 2 — Remove the pause and wire deadlines

- [x] Modify `apps/api/app/core/settings.py`, `apps/api/app/composition/catalog_discovery.py`, `apps/api/app/composition/sources.py`, and `apps/api/app/domains/catalog/router.py` to implement the budgets above. Keep counted preflight cleanup. Remove the breaker implementation and its dedicated tests. Remove the breaker-specific timing callback from `apps/api/app/integrations/kernel/client.py`. Keep pool saturation classification and existing default retry behavior.
- [x] Update `.env.example`, `.env.production.example`, `scripts/repo.py`, and all three supported Compose paths. Remove the earlier delivery override from development and production Compose. Preserve rotation and bounded structured outcome logging.
- [x] Adapt the old probe integration scenario into actual middleware disconnect and expiry checks. Retain the purchase and history scenarios while removing their dependency on clock-controlled source pauses.
- [x] Run focused Settings, deployment, discovery, preflight, client, API contract, purchase and web component checks. Check generator freshness. Regenerate only if the owning API schema changes. Run documentation, architecture and lint checks proportionate to this revision.

### Task 3 — Record handoff

- [x] Record focused results and any limitations in the ignored diary. Retain the existing plan as the sole authoritative document. Keep public review and publication pending.

## Evidence from the superseded implementation

The original execution established red source isolation cases and passed focused concurrency, preflight and current-owner purchase cases. It passed 561 components, 43 web boundary checks and 36 production-build catalog Playwright cases. The previous API-fast suite reported 2,725 passed, 52 skipped and two Uvicorn readiness failures. Both exact readiness tests also failed on the unchanged base on this host. A separate health probe returned HTTP 200 on both revisions.

Docker Desktop's WSL engine stopped during the previous test stack build. A disposable native PostgreSQL 18.4 server supported a focused 20-case rerun. The earlier broad PostgreSQL run was interrupted before an aggregate report and remains incomplete. Earlier fixture evidence includes the Windows `os.geteuid` failure. The previous runtime and its logs stayed local.

## Scope correction verification

- The focused API-fast run passed all 300 settings, harness and deployment, discovery, preflight and HTTP-client cases. The focused PostgreSQL run passed all 20 cases covering the catalog wire contract, no-store, detail, selected-owner purchase admission, history and rights. The native test server was stopped after the run.
- All 64 focused web component and transport checks passed. The generated OpenAPI and TypeScript contracts passed the freshness check. The scope correction did not change their owning schemas.
- Development, agent and production Compose resolved both the 2.0/3.0 defaults and the 1.25/0.8 override. The development harness forwarding checks passed. Documentation, architecture and API lint/format checks passed.
- The previous broad PostgreSQL run remains interrupted. This revision did not repeat the broad API, PostgreSQL or browser campaigns. The earlier baseline observations above remain separate from this revision's results.

Local evidence is recorded in workpaper session WP-20261202-963-scope-184508.

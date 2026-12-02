# ANY-934 — Explain paid start refusals in Kernel

## Final Expected Outcome

A signed-in Portal user starts a Kernel web product, such as ProposalAI or Brief
Decoder. When Kernel returns a definitive `403 paid_access_denied` for a new
start, the screen explains that paid access is currently unavailable for this
start and offers **Open product in Portal**. The link opens the selected product
card when it is visible in Portal. The card supports purchase when an offer is
available. A hidden product leads to the Portal account with a purchase-unavailable
notice. A short hint directs
users who have already paid to **My products** in their Portal account to check
access. The user stays signed in, and the refused request leaves zero new jobs,
reservations, and quota debits.

When the final start response is `503 paid_access_unavailable`, the screen
explains that the access check is temporarily unavailable and offers Retry. Retry
keeps the original request and idempotency key. A later `403` for a previously
unresolved send stays in recovery, with the same request and key. Quota exhaustion,
temporarily reserved capacity, and reauthorization retain their existing handling.

## Status and baseline

- State: active
- Owner: agent
- Created: 2026-11-30
- Last updated: 2026-11-30
- Review date: 2026-11-30

This plan covers the shared start screen in `gushinets/anytoolai-platform`
and the [Portal destination](#rev-1-portal-destination) in
`gushinets/payments-portal`. Use the authorized checkouts based on compatible
`main` revisions. The clean local Kernel `main` used for the initial reproduction
was ANY-766 (`de7c1cd9`). Its Portal peer was ANY-897 (`0fad850b`).
Before editing, confirm the start and recovery paths on the selected base. ANY-766
already supplies delegation and paid admission, and the existing Portal routes
supply the destinations for this task.

The [ANY-934 ticket](https://linear.app/paveldik/issue/ANY-934) defines the
shared start UX. Its [acceptance clarification](https://linear.app/paveldik/issue/ANY-934/srednij-lyogkaya-obuyasnyat-otkaz-pri-zapuske-neoplachennogo-produkta#comment-60ea4148-c3c8-45ea-a74f-f22916c9dd56)
defines the link and distinct `503` message. The original
[ANY-504 J04 report](https://linear.app/paveldik/issue/ANY-504/realizovat-ru-external-billing-i-paid-access-arhitekturu-lbx-payments#comment-3ab59fe4-7e7c-4c96-a4ac-8b923e035f43)
passed paid admission and recorded the UX gap. The
[30 November browser rerun and screenshot](https://linear.app/paveldik/issue/ANY-934/srednij-lyogkaya-obuyasnyat-otkaz-pri-zapuske-neoplachennogo-produkta#comment-fb541797-71ff-423b-a79c-2ee509d1453a)
reproduced the gap against both local apps. Both products returned
`403 paid_access_denied` and displayed the generic Retry error. The browser
retained the Portal-backed session, and PostgreSQL showed zero jobs, reservations,
and quota debits. The rerun covered the pre-change `403` path only.

## Step 1 — Explain paid start refusals on the shared web screen

Read [AGENTS.md](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/AGENTS.md), the
[frontend recovery rules](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/docs/architecture/frontend-boundaries.md), and the
[Portal integration map](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/docs/integrations/payment-portal.md). Work in the
ordinary start path in
[`ProductRunPage.runStart`](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/web-mirror/src/products/runtime/ProductRunPage.tsx),
which both products use. Use the existing
[`PlatformApiError` classifiers](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/packages/frontend/ce-kit/src/api/errors/classify.ts),
[host messages](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/web-mirror/src/i18n/messages/index.ts), and
[error presentation](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/web-mirror/src/components/ErrorState.tsx).
The [paid API](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/platform-api/src/anytoolai_platform_api/paid_access.py)
uses the same `403` for several admission failures, including an absent or
expired grant and a missing applicable allowance. The copy describes access for
the attempted start.

- Add typed predicates for the exact backend error code and HTTP status to the
  existing CE-kit classifier. In the paid new-start path, handle the definitive
  denial after the existing unresolved-send guard. Use the safe cleanup already
  used for definite rejections, retain editable input, and present the Portal
  action in place of the generic Retry prompt. Preserve the original pending
  request, key, and locks for an earlier unresolved send or restored pending start.
- For a final typed `503 paid_access_unavailable` in the paid start path, select
  a dedicated retry reason wherever that response remains after the current
  automatic retry. Keep the existing retry count, request/key reuse and recovery
  rules. Preserve existing handling for unrelated responses, guest starts,
  result polling, handoffs, quota, and expired authentication.
- Use [the configured Portal authorization URL](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/web-mirror/src/lib/portalAuthorization.ts)
  as the source of the trusted origin and configured Portal locale. Reuse its
  parsing and validation for a link to
  `/<portal-locale>/products/<encoded-product-id>?from=paid-start-denied`, using
  the canonical product ID already passed to the shared screen. Exclude
  authorization parameters, tokens, and form data. Render the denial safely
  with the link omitted if the configuration is missing or invalid. Verify the
  marked link for `proposal_ai` and `brief_decoder`. The Portal's
  [existing route contract](../../product/ru-mvp.md#current-routes)
  provides the purchase card and account cabinet. See the
  [REV-1 Portal destination](#rev-1-portal-destination) for catalog handling.
- Add the copy to the shared host message bundles following their locale parity
  rules. Use the Russian wording in the linked acceptance clarification for the
  denial, product link, and temporary-unavailability message. Reuse the accessible
  error and action styling.

**Focused checks**

Add a failing regression before the fix, using the existing paid browser-component
fixture in [`paidProductJourney.test.tsx`](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/web-mirror/test/paidProductJourney.test.tsx).
Cover the clean denial and exact link for both product IDs, a missing or invalid
Portal URL, repeated exact `503` with Retry on the same key and request, and
lost response or restored pending start followed by `403` with recovery and
no purchase action. Exercise unrelated-code classification in
[`classify.test.ts`](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/packages/frontend/ce-kit/test/api/classify.test.ts)
and keep the existing quota and reauthorization regressions green.

Run `python scripts/agent/runner.py doctor` before coding. With the Kernel
workspace already prepared, run the installed tools directly from the Kernel
root. This avoids pnpm's automatic dependency check before package scripts.

```bash
(
  set -e
  cd packages/frontend/ce-kit
  ./node_modules/.bin/vitest run test/api/classify.test.ts
  ./node_modules/.bin/tsc --noEmit
  ../../../node_modules/.bin/eslint . --max-warnings=0
  node scripts/generate-api-types.mjs --check
)
(
  set -e
  cd apps/web-mirror
  ./node_modules/.bin/vitest run test/paidProductJourney.test.tsx \
    test/paidRecoveryContinuity.test.tsx test/paidRecoveryAvailability.test.tsx \
    test/ProductRunPage.test.tsx test/i18n.test.ts --maxWorkers=1
  ./node_modules/.bin/tsc --noEmit --incremental false
  ../../node_modules/.bin/eslint . --max-warnings=0
)
```

For the build, confirm the prepared workspace has Next's platform SWC binary
and the required TypeScript packages. From `apps/web-mirror`, run
`NEXT_IGNORE_INCORRECT_LOCKFILE=1 ./node_modules/.bin/next build`. Use an existing
offline Next font fixture when external network access is unavailable. The
canonical `frontend-check` and `full-check` invoke dependency installation.
Record any checks that the prepared environment cannot run.

**Proposed commit**

`ANY-934 - Explain paid start refusals in Kernel`

**AI execution prompt**

> Implement Step 1 of ANY-934 in the authorized `gushinets/anytoolai-platform`
> checkout based on current compatible Kernel `main`. Read
> `docs/exec-plans/active/ANY-934-implementation-plan.md` in the Payment Portal
> `ANY-934` worktree. Follow Kernel's root `AGENTS.md`, frontend rules, and
> Portal integration rules linked from the plan. The local replay
> baseline is Kernel ANY-766 (`de7c1cd9`) with Portal ANY-897 (`0fad850b`).
> Check the actual base, working tree, prepared dependencies, and existing paid
> start and recovery before editing. Run the repository doctor and use the
> existing regressions to establish a failing case before the fix.
>
> In Kernel, update the shared `ProductRunPage` start-error presentation and
> its tests. Reuse CE-kit's error classifiers, the existing Portal URL
> validation and the host error presentation and translations.
> For a definitive `403 paid_access_denied`, display the scoped access message
> and account hint, and link to the canonical Portal product with
> `?from=paid-start-denied`. Use the
> [REV-1 Portal destination](#rev-1-portal-destination) to handle that entry in
> the Portal checkout. For a final `503 paid_access_unavailable`, show the
> dedicated message and use the existing retry path. Preserve same-key recovery after
> ambiguous or restored sends, existing quota and identity handling, and the
> API, storage, billing and deployment contracts.
>
> Run the focused checks and paired acceptance described in this plan. Diagnose
> failures and plan discrepancies first. Resolve issues within the accepted
> scope, fix regressions introduced by the change, and rerun affected checks.
> If a missing dependency or genuine decision prevents a part of the step,
> explain the evidence and request clarification while continuing independent
> work. Report behavior, changed files, manual QA, and passed, failed and unrun
> checks, with reasons and impact on acceptance.
>
> This prompt supplies no authorization for staging, commits, push, branch or
> checkout changes, merge, rebase, editing someone else's working tree,
> dependency installation, or mutation of real external or production
> systems. Follow the applicable data-access rules and use only disposable
> synthetic test data.

## Final Verification & Review

1. Repeat J04 after implementation using the real local Portal and Kernel web
   and API processes, separate disposable PostgreSQL databases, and a locally
   verified Portal account with zero purchases, grants, and allowances. Use the
   Portal [joint-runtime guide](../../../tools/joint_paid_runtime/README.md)
   and the attached pre-change evidence. Its default fixture has purchases, so
   register a separate fresh test user. Keep `proposal_ai` and `brief_decoder`
   enabled in Kernel. Before the local apps start, set
   `commercial_admission_enabled: false` for `proposal_ai` in its
   [temporary product profile](../../../tools/joint_paid_runtime/kernel.py).
   Keep `brief_decoder` commercially enabled and omit it from the run's
   [Portal offer-publication seed](../../../tools/joint_paid_runtime/portal.py).
   Confirm catalog detail returns
   `404 catalog_product_not_found` for `proposal_ai` and `200` with `UNMAPPED`
   for `brief_decoder`. Submit valid input for both products in Kernel, verify
   the actual `403`, and read the access message and account hint.
   Follow each marked link and verify the
   [REV-1 destination](#rev-1-portal-destination). Cover the two product links
   and the catalog retry behavior in the component suites. Check the session
   before following the link, and compare Kernel jobs, reservations, and
   paid/guest usage before and after the refusal. Payment or an LBX account is
   unnecessary for J04.
2. Run a controlled temporary access failure in the local pair. Keep Portal
   sign-in and delegation available and withhold the internal snapshot response
   for a fresh user or expired snapshot using a local fault control. Confirm
   the actual Kernel response is `503 paid_access_unavailable`, check the
   dedicated message and Retry, and confirm a retry reuses the request and key.
   An outage with an unexpired cached snapshot cannot establish this result.
   The component suite separately covers an unresolved send followed by `403`.
3. Review the diff against the three Linear criteria. The shared screen owns
   changes to presentation and navigation. Existing API admission retains the
   zero-job/zero-reservation guarantee covered by
   [these PostgreSQL regressions](https://github.com/gushinets/anytoolai-platform/blob/de7c1cd90ceeb3f3777bc146348425b4a42b3dd1/apps/platform-api/tests/test_paid_access_admission_postgresql.py).
   Check the quota and reauthorization regressions and record the browser and
   controlled-failure results separately from the completed pre-change baseline.
   If the local pair or fault control is unavailable, record what remains
   unverified and keep the corresponding acceptance item pending.

## REV-1 Portal destination

For a link marked with `from=paid-start-denied`, use the existing product-detail
catalog request. Only `404 catalog_product_not_found` triggers a redirect to the
localized account with `purchaseUnavailable=1`. The notice says that purchase is
unavailable and directs users to **My products** to check existing access.
A visible product without an offer stays on its card. A temporary catalog error
keeps the retry action. Ordinary product links and purchase admission keep their
existing behavior.

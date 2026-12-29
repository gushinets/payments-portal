# ANY-951 — Show the paid package about 30 seconds after test Mastercard payment

## Final Expected Outcome

A verified buyer opens the official LBX payment Widget for an owned purchase
awaiting first activation. The relevant cabinet card immediately shows the
activation-check message specified in DEV-951 while the buyer uses the embedded
checkout or on the first visible return from a separate payment window. If the
package is already confirmed at return, the card shows the package immediately.
The message describes a check and makes no claim about payment or access.

The visible cabinet reads only the local paid-access endpoint every two seconds
during a bounded wait. It replaces the visible check message with the selected
purchase's confirmed product and full metered allowance, or shows the existing
unconfirmed message when the wait expires. The full package is visible without
scrolling or manually refreshing. Focus and visibility recovery work for a
separate checkout window. Another agreement for the buyer keeps its own state.

When an authenticated `create_subscription` notification identifies this
purchase, Portal durably records it and advances the existing first-activation
reconciliation when equivalent work is still needed. Only the authoritative
read, first-primary selection, and committed paid projection can establish
access and issue quota. Scheduled checks still converge with a closed cabinet,
an early or late delivery, or a missing notification. On LBX 043, the product
and its full purchased allowance should first be visible **about 30 seconds
after the checkout Pay click** for each successful payment in the acceptance
set. A result around 32 seconds meets the target. A delay around 45 seconds
falls outside it.

## Baseline and constraints

- Linear uses [DEV-951](https://linear.app/paveldik/issue/DEV-951/show-the-paid-package-about-30-seconds-after-mastercard-payment-using).
  The Portal branch is `ANY-951`, clean at `ad44f0db` on 2026-12-14 and based on
  the locally observed `origin/main`. Use `ANY-951` for repository commit and
  PR titles. The direct predecessor [DEV-897](https://linear.app/paveldik/issue/DEV-897/reduce-the-wait-for-paid-access-after-lbx-payment)
  is merged as `0fad850b` through PR #194. Linear lists no formal blocker.
- DEV-951 recorded 46.99–50.01 seconds to display at `0fad850b`. Its agreement
  155 received `create_subscription` at +22.372 seconds and the first active
  REST response at +22.684. The existing worker committed at +33.66–34.16.
  This establishes one delivery and one useful timing opportunity. LBX calls
  the event [subscription creation](https://docs.lbxbilling.ru/api/webhooks/list_webhooks/).
  The actual authentication transport and timing across fresh Widget purchases
  still require verification.
- Local QA on `ad44f0db` used fresh Proposal AI test purchases with the real
  LBX 043 Widget and YooKassa Mastercard sandbox, separate checkout windows,
  isolated PostgreSQL, and simulated metering terms. Agreement 190 recorded
  REST active / commit / UI at +19.884 / +38.418 / +63.287 seconds. Agreement
  193 recorded +19.262 / +27.464 / +34.722. Agreement 192 rendered at +30.009
  while the checkout popup was still open, so its checkout-success and return
  timings are unsuitable for comparison. The agreement 190 and 193 runs show
  distinct delays before commit and after commit. They provide baseline evidence
  for the proposed changes, with no demonstrated VPN routing effect. DEV-897
  also recorded provider activation as late as 304 seconds after credit in
  separate test runs.
- A two-second cabinet interval could have helped agreement 193, which already
  had a committed quota before +30 seconds. Agreement 190 also needed an earlier
  commit. Measure both stages on the candidate before attributing any gain.
- Read [repository instructions](../../../AGENTS.md), [web instructions](../../../apps/web/AGENTS.md),
  [API instructions](../../../apps/api/AGENTS.md), [delivery workflow](../../engineering/AGENT_WORKFLOW.md),
  [testing strategy](../../engineering/TESTING.md), and [architecture](../../../ARCHITECTURE.md).
  Apply [ADR 0005](../../architecture/decisions/0005-external-billing-boundary.md),
  the [billing design](../../superpowers/specs/2026-09-15-external-billing-boundary-design.md#webhooks),
  the [Portal–Kernel access contract](../../superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md),
  and the [live-source amendment](../../superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md)
  in that order. The scope is the existing RU cabinet and Portal worker. Kernel
  admission, quota enforcement, purchase creation, renewals, and commercial
  policy stay under their current contracts.
- Use about 30 seconds as the live acceptance target. Late provider activation,
  late or missing delivery, and a delayed return to the cabinet affect the
  end-to-end result. Keep those runs and record separate stage timings.
  A universal latency guarantee across such cases
  requires a separate product decision and provider evidence. [B14](../../superpowers/phase0/2026-10-14-any-634-lbx-evidence-handoff.md)
  and the [current polling-only mode](../../engineering/billing-background-operations.md#polling-only-operation)
  gate webhook enablement. They do not gate Step 1.

## Webhook decision from DEV-504

[DEV-504](https://linear.app/paveldik/issue/DEV-504/realizovat-ru-external-billing-i-paid-access-arhitekturu-lbx-payments)
records the B14 decision of 2026-10-14 and the Step 8 handoff. A webhook is a
signal to reread the authoritative LBX API. Scheduled reconciliation remains
the independent correctness path. The design could pass Phase 0 on documented
evidence. Actual authentication, delivery, receipt and API visibility remained
open for the real receiver's pre-enable check. DEV-504 also records the vendor
report about retries on transport errors. An HTTP `4xx` or `5xx` response is no
promise of redelivery. [DEV-715](https://linear.app/paveldik/issue/DEV-715/8-establish-background-work-webhooks-reconciliation-and-recovery)
shipped the polling-only option in `576c2d88` (PR #161). The route
`POST /api/billing/lbx/webhook` currently has no handler. The earlier PR #154 and
retained inbox history provide historical context. [Current operation and archived inbox](../../engineering/billing-background-operations.md#polling-only-operation)

DEV-951 proposes `POST /api/billing/lbx/webhook` for the LBX `create_subscription`
event. This is the LBX-to-Portal subscription notification. It is independent of
YooKassa's payment confirmation to LBX and of browser return. The documented
event carries `agreement_id` and `subscription_id` in `parameters`. The receiver
uses those IDs for correlation after authentication and persists a minimal
receipt plus the queue decision before `2xx`. The worker makes the existing LBX
REST reads after acknowledgement is possible. Even when a notification carries
`state` or `current_blocking`, paid access and the allowance come from the
existing reconciliation and committed projection. [LBX event payloads](https://docs.lbxbilling.ru/api/webhooks/list_webhooks/) · [Accepted webhook flow](../../superpowers/specs/2026-09-15-external-billing-boundary-design.md#webhooks)

The test operator selects **Subscription creation** in LBX **Settings → Parameters
→ Webhooks → Add**, supplies the approved test HTTPS destination and a dedicated
token for that account, then enables delivery only during the approved test
window. The token field is documented. The actual header or other transport is a
Step 2 observation. Keep the runtime opt-in off until the isolated receiver test
and approval. With delivery disabled or unavailable, the existing scheduler
handles both activation and missed signals. [LBX webhook setup](https://docs.lbxbilling.ru/api/webhooks/set_webhooks/)

## Step 1 — Show and refresh the selected purchase's activation state

**Outcome.** The buyer gets the immediate, bounded cabinet experience using
the existing local read. This step can ship with provider polling alone.

- Arm the UI after a successful payment Widget mount only when its typed Portal
  bootstrap target has `first_activation_pending: true` for the selected
  `purchase_intent_id`. Add this optional flag to
  [`WidgetPaymentTarget`](../../../apps/api/app/domains/billing/router.py).
  Derive it in [payment admission](../../../apps/api/app/domains/purchases/widget_admission.py)
  from the freshly verified waiting proof, the matching local hold and binding,
  the existing [`awaiting_first_activation`](../../../apps/api/app/domains/purchases/widget_activation.py)
  policy including first-primary history, and accepted metered terms. Reuse the
  existing eligibility facts. The metering predicate applies only to the new
  DTO and cabinet behavior. Preserve the existing post-response enqueue and its
  write-time eligibility for unmetered as well as metered purchases. The
  presentation flag is available before the best-effort enqueue.
  Account-only opens, previously activated subscriptions including temporary
  financial blocks, and legacy unmetered purchases follow the ordinary path.
  Opening alone conveys no activation state. The [Widget runbook](../../engineering/ANY-709-billing-runbook.md#browser-operation-and-diagnostics)
  records that the SDK exposes no supported Pay or payment-completed event.
- Add optional typed, purchase-scoped package progress to each authenticated
  product entry in the Portal-only [`GET /api/paid-access`](../../../apps/api/app/domains/billing/paid_router.py)
  response. Use one `purchase_progress` object with `purchase_intent_id` and
  an enum of `waiting_for_first_package` and `confirmed_package`. Resolve it in
  [`paid_read.py`](../../../apps/api/app/domains/billing/paid_read.py) under the
  same shared user lock as the committed projection. The waiting value belongs
  to the exact current held linked purchase, validated with the same first-
  activation facts and review guards. Include the active and unblocked interval
  after authoritative reconciliation and before the first primary is selected.
  Once selected, a matching committed grant with an incomplete allowance can
  keep an already armed first-activation wait pending. A previously activated
  purchase cannot start a fast wait from this local view. For confirmation use the existing
  [`grant_purchases`](../../../apps/api/app/infrastructure/queries/paid_read.py)
  primary-to-purchase lookup and the issued allowance row. Require both entries
  in the committed document, the same local subscription, and the immutable
  accepted metric, unit and quantity. Omit progress on ambiguous or ineligible
  evidence. An omitted field may reflect temporary incompleteness. Retain the
  bounded wait in that case. Stop on a confirmed session refusal, a different
  current purchase identity, explicit hold loss/ineligibility, or expiry. The
  frontend completes the wait only when the progress UUID matches the opening
  UUID. Reuse the existing app routes and DTO generation. No
  provider IDs, new request parameters, or Kernel snapshot fields are needed.
- Reuse [`AccountBilling`](../../../apps/web/src/features/billing/AccountBilling.tsx),
  [`useBillingWidget`](../../../apps/web/src/features/billing/use-billing-widget.ts),
  [`useAccountPurchases`](../../../apps/web/src/features/billing/use-account-purchases.ts),
  and [`PaidProductAccess`](../../../apps/web/src/features/billing/PaidProductAccess.tsx).
  Keep the selected card's neutral status through checkout, focus changes,
  Widget close and temporary local loading while eligible. Put the status in a
  billing summary that stays in the viewport while the embedded Widget occupies
  the screen. Replace that same visible status with the confirmed product and
  quantity automatically, even if the matching product card is below the iframe.
  On return show the complete package immediately if already present. Reuse one
  status presentation with a single live announcement and verify it within the
  desktop/mobile viewport rather than only in the DOM.
- Reuse [`usePaidAccess`](../../../apps/web/src/features/billing/use-paid-access.ts)
  and the single-flight machinery in [`usePaidRead`](../../../apps/web/src/features/billing/use-paid-read.ts).
  Select a two-second background cadence only for paid access during this wait.
  Coalesce immediate visible/focus/close reads with an in-flight request and
  preserve the current session fences, finite expiry, and ready-state behavior.
  During a regular refresh, keep a still-current package visible through
  popup return until the response replaces it or the access deadline expires.
  Suspend new fast reads while hidden and read immediately on return. Leave
  usage, Widget bootstrap, purchase status, and ordinary 30-second paid reads
  on their existing paths. Use the exact DEV-951 wording in `ru.json` and keep
  all locale catalogs in parity with accessible status semantics and Bundle 3.
- Start a five-minute wall-clock fast-read window from the first successful
  eligible Widget mount. Count hidden time against the cap. An observed absence
  followed by the first return for that payment Widget (reuse visibility/focus
  handling) always triggers an immediate local read. If the original deadline
  leaves less than 30 seconds, allow that return once per opening to renew the
  fast wait up to 30 seconds from return, while the same purchase still awaits
  a complete package. Use the saved pending presentation immediately on return,
  then apply the local paid response. Session loss, selection changes, ineligible
  progress, and a matching complete package stop the wait. Repeated focus,
  polling and account-only opens cannot extend it. At final expiry show the
  existing unconfirmed message and return to ordinary reads. A new explicit
  eligible payment opening can start a new window after expiry.
- **Embedded checkout after expiry.** Without a supported Pay signal, Portal
  cannot restart fast reads on the actual embedded Pay click after five minutes.
  The proposed behavior keeps the unconfirmed status and ordinary fallback
  until a fresh explicit opening or a confirmed package arrives. Obtain the
  product owner's agreement to this late-embedded behavior before finalizing
  that part of Step 1. If live testing shows a supported signal, review whether
  it can safely anchor the wait instead. If the owner requires a fast restart
  for an arbitrarily late Pay, retain this case as a blocker until a supported
  signal or a different approved bound is available. Record the full timings
  against the live acceptance target, including late returns and delayed
  embedded checkout. The correlation, display and ordinary in-window changes
  can proceed independently.

**Checks.** Establish failing API/component regressions on the base for eligible
bootstrap, exact purchase completion, immediate pending and the two-second
interval. Test unchanged legacy unmetered enqueue, previously activated/blocked
subscriptions, the active/unblocked interval before first primary, transient
missing progress, stale holds and grant-only and wrong-purchase reads under
concurrent state change. Use a
controlled clock to verify loading and busy reads, hidden/return, a single late
return rearm, session change, close, expiry and ordinary fallback. Extend the existing
[component suite](../../../apps/web/tests/components/any765-paid-access.test.tsx)
and [cabinet browser suite](../../../apps/web/e2e/any765-paid-access.spec.ts)
for an embedded view and separate-window return with controlled responses.
Assert viewport visibility for pending and the full package before any scroll.
Collect desktop/mobile and accessibility evidence. With the local stack as
required by the testing guide, run:

```bash
npm run generate
npm run generate:check
npm run test:api:fast
npm run architecture:check
python scripts/repo.py test api-postgres --workers 1 --pytest-args apps/api/tests/test_paid_access_read_postgres.py apps/api/tests/test_any709_cabinet_postgres.py
npm --workspace @anytoolai/web run test:components -- tests/components/any765-paid-access.test.tsx tests/components/any709-cabinet.test.tsx
npm run typecheck:web
npm run lint:web
npm run test:e2e -- any765-paid-access.spec.ts
```

**AI execution prompt**

> Implement Step 1 only of DEV-951 in `gushinets/payments-portal`, on the
> assigned `ANY-951` checkout based on `ad44f0db`. Read
> `docs/exec-plans/active/ANY-951-implementation-plan.md`, root, API and web
> `AGENTS.md`, and the Step 1 sources. Establish failing regressions first.
> Reuse payment admission, `awaiting_first_activation`, `grant_purchases`,
> `AccountBilling`, `usePaidAccess`, and `PaidProductAccess`. Add only the planned
> optional Portal DTO fields, generate the web contracts, and implement the
> purchase-scoped visible status and local-only two-second wait. Complete it only
> on exact committed package progress. Apply the specified viewport, late-return,
> timeout, and session rules. Obtain the recorded product decision before
> finalizing the late-embedded branch. Preserve the paid authority and Kernel
> contracts. Run the listed checks
> and collect desktop/mobile evidence. Diagnose failures or plan discrepancies
> before escalating. Fix failures caused by the change and rerun affected
> checks. Continue independent work if a contract decision blocks part of the
> step. Report behavior, files, passed/failed/skipped checks with impact, and
> remaining manual QA. This task authorizes no staging, commit, push, checkout
> change, merge, rebase, work in other checkouts, or real external/production
> writes without separate permission.

**Proposed commit**

`ANY-951 - Show pending activation and refresh paid access during checkout`

## Step 2 — Verify the LBX 043 notification contract

**Outcome.** Portal billing owns the probe and produces the evidence required for
Step 3. The authorized LBX 043 operator provides the test window, event settings,
test seller, offers and YooKassa Mastercard method. The test infrastructure
operator provides an isolated reachable HTTPS destination and read-only access
to the necessary test traces. Start independently of Step 1. Confirm the named
owners and approvals before changing test-provider settings or making test
payments. The local `127.0.0.1` cabinet used for baseline playback is suitable for
the browser and DB checks. Use a separately approved destination for the inbound
probe.

- Confirm which header or equivalent authenticator the actual sender supplies,
  whether it can be bound to the configured account, and how replay can be
  recognized. Verify positive delivery and rejection of missing or wrong
  credentials. Record header names and structure without credential values.
- Correlate the real event's external agreement and subscription IDs with local
  saved bindings. Observe whether the event arrives at initial creation, first
  activation, or both on this configuration. Compare receipt with the last
  waiting REST response and the first active/unblocked REST response. Record
  uncertainty from observer intervals and distinguish early, useful, late, and
  missing delivery. Use an isolated capture endpoint with no access/queue writes.
  The probe establishes the sender contract. Its agreement does not count
  toward the final candidate's three payments. Return to the operator-owned
  pre-probe settings and close the temporary ingress when the capture ends.
- Save the sanitized result as `B14-webhook-probe.md` beside the Step 4 artifacts
  or link its approved evidence location from the handoff. Record the 043
  environment, test configuration and responsible roles, authentication transport
  shape, sample times and uncertainty, binding verdict, and Step 3 decision.
  Treat a previously recorded sample as input only where its provenance and
  environment are enough for the same decision. Keep credentials in the test
  secret store and identifiers in evidence only when safe and necessary.
- A verifiable authenticator and safe correlation unblock Step 3. If payloads
  are routinely too early or late for meaningful acceleration, or if the event
  cannot be securely authenticated and correlated, keep polling-only and surface
  the evidence for a decision about the trigger. Keep the cabinet change and
  record which availability or timing acceptance remains unmet.

**AI execution prompt**

> Execute Step 2 only of DEV-951 using the plan and the B14 contract it links.
> Work against the assigned Portal `ANY-951` base `ad44f0db` or its Step 1
> successor. Check the repository and API rules and test environment. With
> explicit permission for external test changes and payment, obtain a narrow
> real LBX 043 trace for `create_subscription`, safe authentication, pair
> correlation, and event-to-authoritative-REST timing. Record sanitized evidence
> as `B14-webhook-probe.md` in the approved QA evidence location, with the named
> owners and conclusion. Pass its location to Steps 3 and 4. The capture cannot
> substitute for final receiver acceptance. Keep ordinary enablement disabled
> if the proof is missing.
> Diagnose failures using available facts and report the required decision along
> with the completed checks and remaining live QA. Continue independent work
> within the step. No staging, commit, push, checkout change, merge, rebase,
> changes to other checkouts, or real external/production writes are authorized by
> this prompt alone.

## Step 3 — Coalesce an authenticated activation hint into existing work

**Outcome.** With the Step 2 contract established, implement opt-in receipt of
the single verified event on the proposed `POST /api/billing/lbx/webhook` route.
Default deployments continue in polling-only mode. The receiver joins the same
queue and authoritative application path as the Widget. Step 3 delivers a
candidate for the isolated Step 4 real-receiver test. Ordinary enablement needs
the Step 4 B14 result and its own operator approval.

- Keep HTTP parsing/authentication in the appropriate Presentation/Integration
  boundaries. Use the proven credential transport, bounded body and parsing,
  typed `create_subscription` correlation, and server-selected LBX account and
  contour. Use application code to recheck the stored canonical subscription
  and agreement IDs together after taking the existing user/customer/purchase
  locks in their documented order. Require the current held linked purchase,
  correct scope and binding, and first-activation eligibility. Reuse the policy
  and invariants in [`awaiting_first_activation`](../../../apps/api/app/domains/purchases/widget_activation.py)
  and [`first_activation.py`](../../../apps/api/app/domains/billing/first_activation.py).
  An unbound, mismatched, foreign, already-selected, terminal, or review-blocked
  subscription produces no activation work. Ignore non-target events safely.
- Use [`ExternalBillingWebhookDelivery`](../../../apps/api/app/models/billing_operations.py)
  for new redacted receipts with versioned evidence. Keep retained historical
  deliveries inert. Deduplicate exact redelivery in the new account scope using
  the verified provider event identity or a stable payload fingerprint. Detect
  conflicting reuse of a provider event ID. Treat the agreement/subscription
  pair as a work identity. A distinct useful delivery can still advance work
  after an earlier delivery led to an inconclusive read. Apply a narrow forward
  PostgreSQL constraint only if needed for race-safe receipt deduplication.
  Acknowledge only after the receipt and queue decision commit together. Retries
  after commit reuse the durable result. An early event without a valid binding
  or usable REST evidence still has the existing scheduled recovery path.
  Exclude raw payloads, tokens, headers, and payment fields from logs and records.
- Give [`first_activation.py`](../../../apps/api/app/domains/billing/first_activation.py)
  ownership of the common coverage decision for both webhook and ANY-897 Widget
  handoff. Route `hint_widget_reconciliation` from [`work.py`](../../../apps/api/app/domains/billing/work.py)
  and the receiver through that decision before any generation-changing queue
  upsert. Under the existing locks use the same `subscription_reconciliation`
  key by account and local subscription. Preserve any live subscription/queue
  lease and capture the ordinary due time and priority once for an early
  advance. Record the source and relevant time of the trigger for diagnostics
  and coverage. Existing `widget_wakeup` data and in-flight Widget claims stay
  readable across the change. The Widget's scheduled point read can still run
  in its ordinary slot. Its handoff joins existing reconciliation or inventory
  work when covered instead of starting another full reconciliation.
- In either arrival order, attach a trigger to an already due attempt or to an
  in-flight attempt able to establish the needed proof. Matching fresh positive
  authoritative proof and linked first-primary inventory satisfy both triggers.
  A positive Widget point read can advance an attempt, with the full worker
  proof still required. A negative or incomplete source read begun before the
  newest distinct relevant trigger can leave one pending follow-up on the same
  key after the current lease releases. An authoritative read begun after the
  newest trigger, even if still waiting, covers that queued check. Coverage
  is evaluated against signals attached to the queue when the read commits.
  A delivery delayed before taking the user lock can cause an extra read
  if the worker has already committed. Do not scan observation history on
  webhook ingress. At [worker pickup](../../../apps/api/app/domains/billing/activation_pickup.py),
  reuse a matching live inventory attempt and recheck coverage before taking
  the subscription lease. Keep the cabinet's bounded checking status for
  a pending immediate follow-up on the same Widget window. Preserve the
  earlier ordinary check while activation remains unconfirmed. For the same
  activation generation, full first-primary proof replaces both the saved
  check and the provisional busy retry with the urgent schedule measured
  from the start of the successful read. Carry the covered signal on the
  linked inventory so its own full proof can refresh that schedule even
  after a long backlog. Match both job generations before doing so. Preserve
  independent enrollments, ANY-897 Widget slots, and paid deadlines. Keep
  REST and access writes in existing worker paths.
- Add default-disabled configuration and narrow boundary tests. Update the
  [polling-only regression](../../../apps/api/tests/test_billing_polling.py)
  to enforce default behavior and specifically allow the new opt-in surface.
  Record opt-in, disable/rollback, redacted evidence, and queue diagnostics in
  the [billing operations guide](../../engineering/billing-background-operations.md).
  Use existing request/worker telemetry with enough safe correlation to split
  ordinary, Widget, and webhook-triggered work for QA. Keep it possible to
  distinguish independent QA observer reads from application reads.

**Checks.** Add failing HTTP/auth and targeted PostgreSQL regressions before
implementation. Cover disabled, malformed, wrong credentials and binding,
historical or early event, identical/parallel duplicates, already due and
running work with both covered and uncovered hints, lost delivery, commit
failure before acknowledgement, replay after commit, and restart. Exercise both
Widget-first and webhook-first arrival against idle, due, running and linked
inventory attempts, with covered positive proof and uncovered old or incomplete
proof. Assert generation, lease and saved due time ownership and verify the
bounded follow-up case. Delay inventory across both superseded deadlines
and the next urgent interval. Check both commit orders for the HTTP read
and the busy retry, a picked-up check, and an independent enrollment with
the same due time. Verify one
eligible first grant and expected allowance, unchanged sibling agreement and
ordinary fallback, and zero LBX calls from the receiver itself. Run:

```bash
npm run test:api:fast
npm run architecture:check
npm run generate
npm run generate:check
npm run docs:check
```

With isolated PostgreSQL started per the testing guide, run the new targeted
PostgreSQL tests and the relevant existing scenarios in
[`test_billing_bound_subscription_postgres.py`](../../../apps/api/tests/test_billing_bound_subscription_postgres.py)
and [`test_paid_access_read_postgres.py`](../../../apps/api/tests/test_paid_access_read_postgres.py).
Include migration coverage if a constraint is added. Before handoff run
`npm run check` at the broadest level the local environment supports.

```bash
python scripts/repo.py test api-postgres --workers 1 --pytest-args apps/api/tests/test_billing_bound_subscription_postgres.py apps/api/tests/test_paid_access_read_postgres.py
```

**AI execution prompt**

> Implement Step 3 only of DEV-951 in the assigned Portal `ANY-951` checkout
> based on `ad44f0db` plus completed Step 1. Start the provider-facing portion
> only with the Step 2 `B14-webhook-probe.md` or its approved evidence link.
> Read the implementation plan, root and API
> `AGENTS.md`, ADR 0005, and the linked worker and persistence code. Establish
> failing regressions before implementing a default-disabled, scope-bound,
> authenticated, redacted receipt that coalesces first-activation work in the
> existing queue. Route Widget and webhook advances through one coverage decision
> and verify both arrival orders. Retain historical receipts, worker ownership, ordinary cadence,
> and authoritative grant rules. Run the listed checks, fix changes that break
> them, and rerun affected coverage. Investigate discrepancies first. If a
> security or compatibility decision remains, pause the affected work and finish
> independent checks. Report behavior, files, test outcomes with impact, and
> outstanding live QA. The prompt alone authorizes no staging, commit, push,
> checkout change, merge, rebase, edits to another checkout, or real external or
> production writes, including migration application.

**Proposed commit**

`ANY-951 - Advance first activation from an authenticated LBX webhook`

## Step 4 — Final Verification & Review

**Outcome.** Portal billing and the authorized 043 operator can sign off the
receiver's B14 gate and the final user-visible timing result independently.
Start with Steps 1–3 and the Step 2 `B14-webhook-probe.md` or its approved link.
Use the [local purchase checklist](../../engineering/ANY-709-billing-runbook.md#local-purchase-through-paid-access)
and the Step 2 roles. Portal QA owns candidate revision, timing and trace
collection. The test infrastructure operator controls the isolated candidate's
HTTPS route, worker and DB, and the Portal opt-in. The LBX operator controls
the temporary 043 webhook destination, test seller and payment configuration.
Store sanitized `candidate-acceptance.md`, stage timings and trace summaries
under `.harness/any-951/<run-id>/` or an approved shared QA location. Provide
the exact approved evidence link on handoff. Never include secrets or card data.

1. Deploy the candidate on isolated test infrastructure with the receiver
   disabled. Check ordinary behavior. For the authorized test only, enable its
   verified credential and route, then configure just `create_subscription` on
   LBX 043 against that destination. Record a known reachable endpoint and the
   owning operators. This limited test enables B14 verification and is not
   ordinary rollout. To end the test, disable the LBX destination and receiver
   opt-in, then verify the scheduled path still works. Keep any wider rollout
   disabled until the B14 evidence is approved and separate rollout approval
   is granted.
2. For the real B14 receipt, correlate a sanitized request/receipt ID in the
   deployed handler with the DB transaction commit containing its receipt and
   queue decision. Record that the successful commit precedes response emission
   with ordered timestamps from the same handler trace. Use a follow-up DB
   read to confirm durability. A controlled commit-failure test must show no
   success acknowledgement. Use a real authenticated delivery to verify the
   selected binding and event-to-authoritative-REST visibility. A probe capture
   alone is insufficient for this verification.
3. Run the timed candidate series through the official Widget. Exercise the
   in-frame checkout in place and use the official provider checkout in a
   separate window with actual departure and return. Record how each mode was
   reached and use the same checkout Pay action as the start. Verify the selected
   test agreement before each payment. Capture the first package visibly in
   the cabinet's viewport, not its unseen render behind the popup or below the
   iframe. If one mode is unavailable on 043, record the missing live case as
   blocked. Browser fixture evidence is useful for diagnostics only.

| Requirement | Evidence on the candidate revision |
| --- | --- |
| Immediately visible, purchase-scoped pending | Step 1 browser and live evidence for embedded checkout and first visible popup return while still waiting. Already confirmed packages display immediately. Check the sibling agreement and startup before receipt. Exercise the bounded-window boundary in a controlled test and verify the approved late-embedded behavior. |
| Local two-second reads and bounded fallback | Step 1 fake clock, browser, and request traces. Confirm no outbound LBX calls attributable to `/api/paid-access`. Compare scheduled and Widget source intervals with DEV-897. Count ordinary/Widget reads, webhook-triggered reads, and QA observer reads separately. |
| Authenticated, reliable acceleration with safe recovery | Steps 2–3 contract and PostgreSQL checks plus the isolated test of the actual receiver before ordinary enablement. Correlate durable receipt, queue decision, `2xx`, and authoritative proof. Verify both trigger orders and duplicate and lost delivery in controlled tests. Confirm normal polling after disabling delivery. |
| Purchased product plus full allowance visible about 30 seconds after Pay | At least three distinct fresh unpaid agreements on 043 on the final candidate, both Brief Decoder and Proposal AI, embedded checkout and popup return, and a buyer with multiple agreements. Write down expected products and quantities beforehand. Check every successful payment and the other agreement. No manual refresh. |

For each live run record the Pay click, first visible pending, credit, debit,
event receipt, authoritative active/unblocked REST observation, grant-and-quota
commit, and first visible confirmed package. Use one clock or document offsets
and sampling bounds. Report the total and stage splits. If timing uncertainty
prevents judging a run against the target, record the range as inconclusive.
Keep all slow runs and flag late provider activation or delivery. Simulated cases
can prove deterministic failure paths, never live timing. Record receive-before-
ack durability and provider authentication separately. If a required execution
is blocked, state the reason, affected criterion, and what is needed to finish.

Review the final diff against this plan and the accepted billing contracts. Check
RU UI/accessibility, default-disabled deployment, grant and quota provenance,
retained historical receipts, duplicate and fallback behavior, unchanged Kernel
wire, generated schema freshness, and the broadest canonical check including
any justified skips. Follow the [delivery workflow](../../engineering/AGENT_WORKFLOW.md)
for evidence and prepare the handoff under the repository ticket/PR naming rule.

**AI execution prompt**

> Execute Step 4 only of DEV-951 on the assigned Portal `ANY-951` candidate
> containing Steps 1 and 3 over `ad44f0db`, with the approved location of
> `B14-webhook-probe.md` and the named 043 and infrastructure operators.
> Follow the root, API and web instructions, test strategy, and this plan's
> acceptance matrix. Verify the controlled regressions and, with explicit
> authorization, test actual receipt/commit before `2xx` on the isolated
> candidate, perform rollback checks, and run three or more real LBX 043 test
> agreements on that candidate. Record both checkout modes and true viewport
> visibility at return. Distinguish simulated from live evidence, retain every timing miss,
> and prove the local-read and scheduled-fallback properties. Check the diff,
> report exact revision, changed files, passed/failed/skipped checks and impact,
> and outstanding manual QA. Diagnose unexpected results first, rerun recoverable
> verification, and continue independently if a decision blocks one part.
> Escalate implementation defects for correction and repeat affected checks
> after an authorized fix. Pass the `candidate-acceptance.md` evidence location
> and separate B14 enablement verdict to the rollout owner. This prompt alone authorizes no staging, commit,
> push, checkout change, merge, rebase, edits in other checkouts, or real external
> and production writes or deployment.

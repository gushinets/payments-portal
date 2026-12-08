# ANY-937 — One-time allowance without a commercial expiry, Part 1

## Final Expected Outcome

An operator can publish an evidence-backed one-time offer in the test Portal for
an enabled product and metric. On the ordinary product purchase page, a verified
buyer sees the product, quantity, unit, total one-time price, and the terms that
the package has no expiry or automatic payments. Acceptance freezes those terms
for this purchase. Once a server-side LBX read confirms the exact purchase as
paid, ordinary Portal reconciliation issues one allowance. The same
`allowance_id` and purchased quantity appear in the cabinet and the authorized
backend's `AccessSnapshot`. Another buyer cannot see them. Delayed confirmation
can complete the purchase later. Replay and concurrent reconciliation leave
one allowance. After the next billing run and after any ordinary end of the
LBX subscription without reversal, successful reconciliation still exposes
the same ID and quantity in a current `AccessSnapshot`. The separate product
backend remains the source of usage and remaining capacity.

Part 1 delivers live evidence from LBX 043 and the working Portal path with a
contract test backend. Part 2 of [ANY-937](https://linear.app/paveldik/issue/ANY-937)
owns the live Chrome and PromptTune run and the observed `100 → 80 → 80 → 79`
balance. Repeat purchases, stacking, simultaneous sale with a periodic offer for
the same product, and enabling production sales are outside this plan. Both
steps below belong to the same ticket.

## Status, baseline and decisions

- Active. Prepared on 2026-12-03 against clean branch `ANY-937`, Portal
  `a6c4258629963581bb71a5359954b91620346520` (ANY-932). Confirm the worktree and
  relevant base when executing. No live one-time probe or implementation checks
  were run during planning.
- Follow [repository rules](../../../AGENTS.md), the
  [API rules](../../../apps/api/AGENTS.md), [web rules](../../../apps/web/AGENTS.md),
  [architecture](../../../ARCHITECTURE.md),
  [delivery workflow](../../engineering/AGENT_WORKFLOW.md), and
  [internal contracts](../../engineering/CODING_CONVENTIONS.md#internal-contracts).
  Billing authority starts with [ADR 0005](../../architecture/decisions/0005-external-billing-boundary.md),
  its [external billing baseline](../../superpowers/specs/2026-09-15-external-billing-boundary-design.md),
  [access contract](../../superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md),
  and [live admission amendment](../../superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md).
  The baseline covers periodic commercial eligibility. An evidence-backed update
  to the owning decision is needed for the new provider-specific eligibility
  rule before it is enabled.
- LBX documents a one-time service charged at assignment within a subscription.
  Its ledger distinguishes this charge from a connection fee on a recurring
  service. The Widget can fund a selected agreement. Its displayed recurring
  subscription price excludes one-time services, so verify the amount and the
  exact agreement through the payment flow and server reads. The live 043 probe
  proved the prefunded active-subscription path through the official test
  Widget and server API. The same purchase survived a scheduled daily run
  with one charge, then exposed a full reversal through the server API.
  [Tariffs and services](https://docs.lbxbilling.ru/tariffs/) ·
  [Charge history](https://docs.lbxbilling.ru/subscriptions/charges/check_charges/) ·
  [Widget](https://docs.lbxbilling.ru/integration_lbx/widget/) ·
  [Refunds](https://docs.lbxbilling.ru/payments/return_payment/)
- The starting hypothesis is one dedicated agreement and one subscription with
  one one-time service. This preserves Portal's bound subject, first-primary
  selection and existing financial recovery if 043 proves they fit. The
  allowance remains tied to the accepted purchase and verified funding across
  LBX calendar changes. Use the existing paid-read V3 wire and its finite
  freshness rules. The current writer requires an active primary subscription
  and applies its access deadline. The tested one-time provider profile is
  configured without an automatic end. Changes to payment collection,
  source authority or public backend wire require a separate decision if the
  selected evidence cannot fit.
- [Phase 0 evidence](../../superpowers/phase0/2026-10-14-any-634-lbx-evidence-handoff.md)
  supports the dedicated-agreement Widget path for the tested periodic profile.
  [ANY-767](https://linear.app/paveldik/issue/ANY-767) verified natural renewal on
  043 in a periodic test. [ANY-898](https://linear.app/paveldik/issue/ANY-898)
  observed an active, unblocked subscription with an unpaid daily charge and
  a diagnostic `GET /recommendedpayment/details` response without a movement
  `type` in the sampled rows. Treat that endpoint as a comparison lead until
  the one-time run proves the necessary distinctions. [ANY-962](https://linear.app/paveldik/issue/ANY-962)
  is preparing a monthly offer and can proceed in parallel. The real PromptTune
  manifest in [ANY-956](https://linear.app/paveldik/issue/ANY-956) is an input to
  Part 2. An isolated configured contract backend is enough for Part 1 Portal
  checks.

## Step 1 — Prove the purchase and reconciliation facts in LBX 043

**Outcome.** A reproducible, redacted record shows how to determine the terms
before checkout, identify the exact unpaid, paid and refunded purchase, and
revalidate the settled purchase across the next billing run and applicable
subscription lifecycle transitions. The Portal implementer has an agreed
eligibility predicate and can reproduce it from server responses.

Read the [local purchase checklist](../../engineering/ANY-709-billing-runbook.md#local-purchase-through-paid-access),
the [LBX API quick start and linked Swagger](https://docs.lbxbilling.ru/api/api_start/),
and the existing LBX client's [financial reads and creates](../../../apps/api/app/integrations/lbx/client.py).
Use [the financial DTOs](../../../apps/api/app/integrations/lbx/financial.py),
[`read_current_offer`](../../../apps/api/app/integrations/lbx/current_offer.py)
and its [shared selected-source reads](../../../apps/api/app/integrations/lbx/selected_offer.py)
to distinguish known fields from fields that need evidence.

### Probe sequence

1. **Isolate and document the profile.** With the authorized 043 operator,
   select a test-only buyer and dedicated agreement with the agreed seller, one
   one-time service, known starting balance, and no other charges, credit,
   promised payments or saved autopayment for this agreement. Use the approved
   sandbox payment method. Record the deployed API/build if available, checked
   permissions, tariff/service/period identifiers if applicable, status and
   blocking policy, effective unit price, commercial multiplicator, currency,
   tax treatment, and final payable amount. Keep LBX commercial quantity distinct
   from the Portal allowance of 100. Reuse an isolated test buyer if the 043
   customer limit prevents creation. Pick a documented next calculation window
   before payment so the same offer can be checked across it.
2. **Prove the offer before `CREATE`.** With the server credential intended for
   Portal, capture the selected tariff, period and membership where applicable,
   service list with type and defaults, and effective service-price rows.
   Identify the source for the only required component, eligibility and payment
   policy, exact price, currency and scale, commercial quantity bounds, and tax
   treatment. Record actual field names and account-specific configuration for
   values established outside the payload. Replay the read set at a recorded
   effective date to derive the same selected terms and compare them with the
   assignment in the next probe. Save a redacted sample and the field-to-term
   mapping. If a mandatory fact is missing or ambiguous, identify the supported
   server read that can supply it before declaring the profile sellable.
3. **Prepare and observe unpaid.** Using the intended server create/bind and
   customer payment flow, capture the assigned service and its effective terms,
   customer and seller ownership, agreement and subscription links, and charge
   and payment history before funding. Record whether there is an unpaid
   one-time charge or an assignment pending funding. Identify what the official
   Widget shows for the selected agreement. Verify that viewing or closing the
   Widget can produce no settled proof. Record the readback key and recovery
   lookup for the intended create path. A UI-only preparation can inform the
   probe, with the supported server path still pending.
4. **Fund once and identify the proof.** Make one authorized sandbox payment
   for the exact amount through the intended payment path. Take server reads
   immediately and after the effects settle. Record actual endpoint, credential
   scope, filter/window and completeness rules, HTTP result, and actual field
   names for payment or settlement ID, service charge or allocation ID, movement
   kind and status, amount and currency, and all owner/offer linkage. Verify
   that the record or combination of records uniquely ties funded service to
   this purchase, using the dedicated agreement only if its isolation is proven.
   Compare with the unpaid read and an unrelated payment of the same amount on
   another test agreement or a test payment that remains unallocated. An active
   subscription, zero recommendation, Widget event or positive balance alone
   supplies no qualifying proof. If using `recommendedpayment/details`, verify
   exactly what the 043 response covers and distinguishes before relying on it.
   Capture a second stable settled read and the typed response used while the
   provider is still settling. A clocked fixture can reproduce delayed visibility
   in Portal if timing varies on 043.
5. **Observe the next actual calculation and ordinary end.** Read the same
   history from assignment through the following completed LBX billing run.
   Establish that the run actually happened using a calculation marker or a
   separate same-schedule periodic control. Record provider-local dates and the
   collection time, the original charge and funding identifiers, and the full
   relevant change in charge and payment records. Expect zero additional
   accruals and zero additional debits or automatic payments attributable to the
   package. An isolated settlement that never enters the obligation for that run
   needs affirmative run evidence from the control. A date edit alone proves no
   next-run behavior. Record separately any approved operator-triggered
   recalculation and whether it is equivalent to the scheduled run. Determine
   whether this profile can end routinely without a financial reversal. For an
   applicable ordinary end, observe or read an equivalent finished test case and
   capture whether the exact funded service and its revocation status remain
   available to the server credential. Record retention or lookup limits and how
   a later read can distinguish ordinary end, reversal and incomplete evidence.
   If no ordinary end applies to the supported profile, record the provider basis
   for that conclusion. Mark inaccessible evidence or an unresolved lifecycle
   as open.
6. **Observe cancellation/refund after the boundary.** With the authorized
   operator, capture a full confirmed refund or a provider cancellation that
   reverses the completed payment. Record how the API links the reversal to the
   original payment/service, the balance and charge deltas, and whether reads
   taken later can still distinguish it. Keep pre-payment abandonment, an
   unconfirmed refund request, and a confirmed financial reversal distinct.
   Preserve the non-refunded observations from the preceding probe. If refunds are
   visible only in the admin UI, mark automated revocation proof as open.

### Implementation decision

- Record the supported provider configuration, redacted pre-create and
  before/after payload excerpts, endpoint fidelity and identity bindings. Define
  how the live offer is reconstructed and which exact reads admit, retain or
  revoke the paid purchase across calculation and applicable ordinary end.
  Specify how those reads renew finite source trust, the retention limits and
  behavior for missing, incomplete or expired proof. Use consistent synthetic
  aliases in excerpts. Record how to reproduce the boundary and `PASS`, `FAIL`
  or `NOT RUN` for each material observation. The evidence belongs with this
  plan and the ticket's required handoff when updating Linear has been authorized.
- The product owner confirmed that a tied, confirmed full reversal makes the
  unused balance unavailable for new paid starts and preserves the original
  allowance ID, accepted terms, recorded usage and results. Purchases with
  ambiguous or incomplete settlement stay pending. Confirm the operational
  handling of cases that fail to settle.
- Start Step 2 after proving live offer reconstruction, the supported sale and
  recovery path, exact settlement and reversal, and no additional charge at the
  next actual run. The one-time authority must support revalidation across the
  applicable ordinary end and history retention limits. The product owner must
  confirm the reversal policy. If retaining access requires a departure from
  the ADR's subscription-based eligibility, obtain the owning decision before
  implementing it. Pause the affected implementation if the evidence cannot
  support these outcomes. Record the gap and ask for a decision on another
  documented LBX path or an explicitly approved operational contract. Continue
  independent characterization where useful. Mocked responses support automated
  tests once the provider contract is known.

### LBX 043 evidence on 2026-12-03 and 2026-12-04

**Step 1 — PASS for the tested 043 profile.** The Portal server credential
proved offer reconstruction, API recovery, automatic settlement following
official test Widget funding, unchanged paid evidence after the next daily
calculation, and a full refund on the same agreement. Agreement 163 is the
end-to-end sample. The tested profile has no configured ordinary end.

- **Offer — PASS.** API v1 read tariff 38, the visible period 4 (tariff-period
  membership 88, one day) and its sole component, tariff service 1. Tariff
  `currency_id=1` maps to RUB with scale 2 in Portal. Service
  `periodic_service=0`, `bulk_service=false`, `enabled_by_default=1`,
  `user_available=0`, `user_can_set_mul=0` and both multiplicator bounds
  equal 1. The catalog binding is `catalog_id=5`, `catalog_service_id=20`.
  `GET /tariffs/catalogs/5/services` returned `is_taxed=false` for record 20.
  `GET /tariffs/38/services/1/prices` returned row 299 for period 4
  with `start_date=2025-02-01`, `next_change_date=null`, `price=10.000000`
  and `connection_price=0.000000`. The inline period price agreed. The payable
  amount in the sandbox was RUB 10.00 for one commercial unit.
- **API creation and recovery — PASS for the exact test profile.** Owner
  binding was synthetic buyer 13, test seller 21 and agreement 161. Recover
  the agreement by the exact buyer and agreement number. Submit
  `POST /subscriptions` with `agreement_id=161`, `tariff_id=38`,
  `period_id=4`, `outer_id=ANY937_TEST_API_20261203_01`,
  `activate_by_balance=true`, `activate_manually=false`,
  `demo_period_length=0` and `services=[]`. This returned HTTP 200 and
  subscription 149. Recover by agreement plus `outer_id` in the
  buyer-scoped subscription list, and obtain the instance ID from
  `GET /subscriptions/149/history`. Then use `POST /one_time_services/149`
  with `tariff_id=38`, `tariff_service_id=1`, `multiplicator=1` and
  `service_start_date=3000-01-01` while the instance reports that start
  date and `state=-2`. This returned HTTP 200 and service 145. Recover an
  ambiguous assignment from `GET /one_time_services/` scoped to the
  agreement and require a unique exact match before continuing. Supplying the
  service inline in `POST /subscriptions`, or using today's date in the
  separate POST while the instance was waiting, returned HTTP 500 in the
  respective bounded probes. Each failed POST was followed by readback.
- **Checkout and delayed ledger — PASS for the observed transitions.**
  At 11:59 MSK, agreement 161 had balance and credit zero, no charges,
  no saved methods and recommendation RUB 10.00. Opening the selected
  agreement's Widget checkout produced prepayment 110 with `status=0`
  and `payment_id=null`. A synthetic YooKassa payment converted the same
  prepayment to `status=1` and payment 104 with `status=0`, amount RUB
  10.00 and `cancel_date=null`. At 12:01 MSK the subscription was active
  (`state=2`), the recommendation was zero and the entire RUB 10.00 was
  still on the agreement with no service charge. The service date remained
  3000-01-01 after instance activation. `PUT /one_time_services/149/145`
  with `service_start_date=2026-12-03` and `multiplicator=1` corrected
  it. A later read at 12:03 MSK still showed the full unallocated payment.
  Keep the purchase pending through each of these states.
- **Settlement — PASS with operator recalculation.** Targeted recalculation
  for agreement 161 from 2026-12-03 produced charge 324 at 12:04:38 MSK.
  `GET /charges` linked it to agreement 161, subscription and instance
  149, tariff 38 and service 145. It reported `periodic_service=0`,
  `is_connection_charge=0`, `currency_id=1` and `amount=10.000000`.
  `GET /balance_changes` showed `type=0, record_id=104` and
  `type=1, record_id=324`. The agreement balance returned to zero with
  no credit or saved autopayment. The 12:10 MSK read matched. The current
  candidate predicate joins the original payment and exact service charge
  through the proven isolated agreement and reconciles both ledger
  movements. Require a complete bounded read and preserve those IDs. The
  public Swagger v1.0.11 lacks a recalculation endpoint. The exact tenant
  build remains unverified.
  [Swagger](https://demo.lbxbilling.ru/swagger/swagger.json)
- **Automatic accrual on active assignment — PASS.** Agreement 162 received
  a synthetic RUB 10.00 credit through `POST /payments` (payment 105).
  `POST /subscriptions` with tariff 38, period 4, empty `services`,
  `activate_by_balance=false`, `activate_manually=false`,
  `demo_period_length=0` and
  `subscription_start_date=2026-12-03 00:00:00` created active, unblocked
  instance 150. Its agreement had balance RUB 10.00 and zero charge rows.
  `POST /one_time_services/150` with `tariff_id=38`,
  `tariff_service_id=1`, `multiplicator=1` and
  `service_start_date=2026-12-03` returned HTTP 200 and service 146.
  LBX posted charge 325 for that instance and service at 12:54:06 MSK.
  It was the sole charge, with `periodic_service=0`, `amount=10.000000`
  and a matching debit in `GET /balance_changes` (`type=1, record_id=325`).
  Balance fell to zero and the 12:54:31 MSK read matched. This test used
  no operator recalculation. The credit was a test ledger entry.
- **Widget funding followed by automatic accrual — PASS.** Dedicated
  agreement 163 started at zero with empty financial histories. The
  official Widget created prepayment 111 with `status=0` and
  `payment_id=null`. One synthetic YooKassa payment for RUB 10.00
  changed it to `status=1, payment_id=106`. The agreement then held
  RUB 10.00 and had no charge rows. The server created a blank active
  subscription with the same parameters as the preceding test. Instance
  151 had `state=2, current_blocking=0` and a current-day start.
  `POST /one_time_services/151` with tariff 38, tariff service 1,
  multiplicator 1 and `service_start_date=2026-12-03` returned HTTP 200
  and service 147. LBX posted charge 326 immediately at 13:02:32 MSK
  with `periodic_service=0`, `is_connection_charge=0` and
  `amount=10.000000`. The ledger contained only payment 106
  (`type=0`) and charge 326 (`type=1`). Balance was zero and there
  were no saved methods. A fresh read at 13:02:48 MSK confirmed one
  charge and the same two movements. No manual recalculation was invoked.
- **Next scheduled calculation — PASS.** The existing ANY-767 daily
  control (subscription 75, agreement 86, tariff 31, period 4) advanced
  to 2026-12-04 and posted periodic charge row 331 at 00:00:01 MSK
  (05:00:01 in Ulaanbaatar). It had marker 2026-12-03 and charge row 318
  from 00:00:02 MSK before the boundary. On 2026-12-04 at 15:22:41 MSK,
  the complete agreement 163 histories from the original assignment
  still contained only payment 106, charge 326 and the corresponding
  two balance movements. Balance and credit were zero and no payment
  method was saved. Subscription 151 was still active and unblocked,
  with the same instance and service 147. Its own calculation marker
  remained 2026-12-03. The periodic control provides the run evidence
  in this case. A separate repeat operator calculation on agreement 160
  also preserved its original rows and zero balance. The test
  one-time subscriptions have the end-date sentinel
  `9999-12-31 23:59:59`. Operator closure remains untested.
  [ANY-767 daily test evidence](https://linear.app/paveldik/issue/ANY-767/11-deliver-end-to-end-working-billing-and-configuration-portability) ·
  [LBX subscription lifecycle](https://docs.lbxbilling.ru/subscriptions/subscribe_client/)
- **Full refund after the scheduled run — PASS on the same Widget
  purchase.** The LBX full-return action marked payment 106 on agreement
  163 as returned. Its original `GET /payments` row changed from
  `status=0, cancel_date=null` to
  `status=7, cancel_date=2026-12-04 15:23:53` MSK. The full RUB 10.00
  funding movement disappeared, and the balance became negative RUB
  10.00. The original debit, charge 326 and service 147 remained.
  Prepayment 111 still reported `status=1`. API reads at 15:24:20 and
  15:24:53 MSK matched. The same pattern was previously observed on
  control agreement 160 for payment 103, including a read at 13:07 MSK.
  Use the combined status, cancellation timestamp and complete ledger
  reversal for the proven 043 YooKassa profile. The public Swagger lists
  statuses 0 to 3 and the probe observed the reversal in LBX only.
  Treat other codes, partial evidence and unresolved accounting as
  inconclusive. General refund-code compatibility and the YooKassa
  refund object were outside this probe.
  [LBX full refund](https://docs.lbxbilling.ru/payments/return_payment/)

All financial reads used the Portal server credential. `GET /charges`
used agreement ID, an explicit date span, `charges_type=0` and
`show_zero_charges=true`. `GET /payments` and `GET /balance_changes`
were scoped by buyer, agreement and date span. Revalidation queries must
continue to include the original payment date and the full interval
being compared. `GET /prepayments`, the assignment list and the
recommendation were scoped to the dedicated agreement. The response
windows contained every row for the isolated fixtures. The next-day
read verified the original service, charge and payment remain readable
across the boundary, including the original payment row after reversal.
LBX documents retaining charge and refund history. The REST history
retention horizon and general list limits remain unmeasured.
[LBX charge history](https://docs.lbxbilling.ru/subscriptions/charges/check_charges/)

For the verified profile, fund the dedicated agreement through the official
Widget, create or recover the active instance with the actual provider-local
start date, then assign the one-time service with the current effective date.
Use this tested sequence from agreement 163 for implementation. Admit a paid
purchase after a complete scoped read binds the Widget payment and the single
one-time charge to the dedicated agreement, exact assigned service and accepted
terms. Retain the same purchase identity when fresh reads reproduce these facts.
Incomplete or missing reads leave pending purchases pending and do
not refresh existing source trust. Use the existing finite trust rules
and preserve the stored package and usage history. For the observed
confirmed full reversal, deny new paid starts and retain the allowance
ID, accepted terms, usage and results. Preserve the original provider
IDs and the reversal observation for later reads. The recurring-only
Portal offer and subscription checks still reject `periodic_service=0`
and are Step 2 implementation work.

### LBX 043 follow-up on 2026-12-07

- **Widget closed without payment — PASS.** On new test agreement 170,
  opening the RUB 10.00 checkout produced prepayment 119 with
  `status=0`, `payment_id=null` and `cancel_date=null`. The payment form
  and the Widget tab were closed before payment details were entered.
  The 05:54:51 and 05:55:49 MSK server reads returned the same pending
  prepayment. The balance and credit remained zero. The payment, charge,
  movement and saved-method lists were empty. No subscription or service
  was created. Closing the window leaves an unpaid pending attempt and
  provides no settlement or terminal cancellation evidence.
- **REST history — observed depth recorded.** On 2026-12-07 agreement
  163 still exposed payment 106 with its original 2026-12-03 payment
  date and 2026-12-04 cancellation timestamp, original charge 326,
  service 147, and the debit. The targeted 2026-12-03 to 2026-12-04 window
  and the wider 2026-11-01 to 2026-12-08 window returned the same financial
  records. The separate periodic control returned 16 charge rows from
  2026-11-22 through 2026-12-07. Swagger v1.0.11 specifies date and identity
  filters for charges, payments and balance movements, and identity and
  status filters for prepayments. It exposes no pagination parameters
  or documented retention horizon, maximum date span or row cap for
  these methods. The scoped live responses returned `code` and
  `response` without pagination metadata. Portal's local 100-row
  guard applies to agreement and subscription inventory. Provider
  retention and limits for long-term reconciliation remain open.
  Preserve the original payment and charge IDs and date, use targeted
  lookups, and treat incomplete history under the existing finite
  source-trust rules. [LBX Swagger](https://demo.lbxbilling.ru/swagger/swagger.json) ·
  [LBX charge history](https://docs.lbxbilling.ru/subscriptions/charges/check_charges/)
- **Unconfirmed purchase — proposed operational policy, pending owner
  approval.** Keep the same purchase and agreement pending and continue
  bounded server reconciliation. An unpaid buyer may reopen the Widget
  on the same agreement after fresh evidence establishes that it is safe
  to continue. Route ambiguous or buyer-reported payments that are still
  unconfirmed after two hours to an operator for an audited review.
  The threshold is a proposal for escalation. It does not establish
  expiry, approve another financial operation or release the hold.
  Reconcile a late confirmation against the original purchase. Resolve
  an unpaid purchase and release its hold only with trustworthy
  evidence that no funds or payment effects can arrive for the attempt.
  [Portal recovery and continuation](../../engineering/ANY-709-billing-runbook.md#recovery-and-safe-continuation)

**AI execution prompt**

> Execute Step 1 only for ANY-937 Part 1 in Payments Portal, using
> `docs/exec-plans/active/ANY-937-implementation-plan.md` and the identified
> `a6c42586` baseline. Read the cited rules, ADR, runbook, LBX sources and
> predecessor evidence. With explicit authorization for changes to the isolated
> 043 test resources, run the probe sequence and verify pre-create offer reads,
> exact funding and recovery, the next calculation, ongoing authority at
> ordinary end, and refund evidence. Obtain the required owner decisions and
> record the implementation inputs. Continue permitted read-only work if
> access, a test payment or an operator action is unavailable. Keep provider
> payloads redacted, and keep approvals and secret values out of evidence. Perform
> only the checks justified by the probe. Diagnose deviations first, fix issues
> created in the authorized test setup and repeat affected checks. Ask only for
> the missing decision or permission while continuing independent work. Report
> observations, any changed files, and PASS, FAIL or NOT RUN with reasons,
> impact and required manual QA. This prompt grants no staging, commit, push,
> branch switch, merge, rebase, changes to another worktree, external writes or
> production operations. Follow the user's data access and local test rules.

## Step 2 — Implement the verified purchase in Payment Portal

**Start condition.** Use the verified pre-create offer and the funding, reversal
and lifecycle contract from Step 1. The implementation below assumes the
subscription-backed purchase path was proven. If the evidence changes that
premise, resolve source ownership and compatibility with the owner before
changing affected contracts.

### Commercial admission and buyer terms

- Extend the active `read_current_offer` / `normalize_current_offer` path in
  [current_offer.py](../../../apps/api/app/integrations/lbx/current_offer.py) and
  [`CurrentOffer`](../../../apps/api/app/domains/catalog/product_link.py) for the
  one verified fixed profile. Reuse its shared source reads, with the Step 1
  pre-create evidence driving validation. The active normalizer refuses
  `periodic_service != 1` and requires a positive recurring price, and
  [`TechnicalOffer`](../../../apps/api/app/domains/catalog/technical_offer.py)
  admits `fixed_per_cycle` only. Represent the new commercial and allowance
  meaning explicitly and validate the pair. Retain current periodic validation.
  Carry the LBX selector and provider period internally if the binding needs
  them, with commercial lifetime independent of that period. A connection fee
  on an otherwise periodic service keeps its existing meaning.
- Reuse the operator [mapping CLI](../../../apps/api/app/cli/commercial_mappings.py)
  and [live evaluation](../../../apps/api/app/composition/mapping_operator.py),
  one current product link, technical owner/manifest validation, immutable
  revisions, and consent checks in [purchase composition](../../../apps/api/app/composition/purchases.py)
  and [accepted terms](../../../apps/api/app/domains/purchases/contracts.py).
  Record the one-time price and technical quantity in the accepted snapshot and
  its digests. Keep historical documents and replays readable with original
  fingerprints and terms. Version only affected persisted contracts where the
  new shape requires it. Refuse changed or unproven live terms before new consent.
- Extend catalog/review and history presentation on the ordinary product path.
  Reuse [OfferPreview](../../../apps/web/src/features/catalog/CatalogPreviewClient.tsx)
  and [PurchaseTerms](../../../apps/web/src/features/billing/PurchaseTerms.tsx).
  Show the total price, product, units and commercial promises using existing
  localization and Bundle 3 rules. Preserve review-before-payment, price-change
  re-consent, and old periodic/history display. Generate affected HTTP artifacts
  with `npm run generate` if the API contract changes.

### Settlement, durable allowance and paid reads

- Reuse `PurchaseIntent`, customer/agreement/subscription bindings, the purchase
  scope hold, and the existing prepare/recover and Widget paths. Persist the
  evidence through the existing normalized observation and fenced reconciliation
  path in [LBX reconciliation](../../../apps/api/app/integrations/lbx/reconciliation.py),
  [Portal reconciliation](../../../apps/api/app/domains/billing/reconciliation.py)
  and [billing work](../../../apps/api/app/domains/billing/work.py). Preserve
  discovery-first recovery for uncertain external writes and keep network I/O
  outside database transactions. A UI return or hint can wake reconciliation.
  Only Step 1's scoped complete settlement proof can produce the paid transition.
  Handle a delayed read through the ordinary worker. Apply the agreed reversal
  behavior and stale-read handling under the same write fence.
  Follow the [one-time operations guide](../../engineering/billing-background-operations.md#one-time-package-checkout-on-lbx-043)
  for price changes at Widget opening and after funding, capability checks before
  financial sends, deadline recovery and binding settled history under a block.
  Retain confirmed refunds across binding.
- Keep the external binding for provenance if proven. In
  [PurchasedAllowance](../../../apps/api/app/models/billing_allowances.py) and
  [allowance issuance](../../../apps/api/app/domains/billing/paid_allowances.py),
  add an explicit one-time form with durable database uniqueness by accepted
  purchase and its single metered item. Enforce the proven external funding
  identity within its provider account where necessary to prevent one payment
  being applied to two purchases. Match the saved owner, product, metric, unit,
  and quantity on replay. Keep the one-time form outside calendar classification
  while keeping current constraints and data for periodic and legacy forms.
  Use a forward migration with PostgreSQL upgrade and constraint tests if the
  stored shape changes. Record compatible rollback versions for any new stored
  document format. The existing write lock and transaction should publish at
  most one package and one semantic access change even after concurrent reads,
  restart or loss of acknowledgement.
- Use [apply and commit paid state](../../../apps/api/app/domains/billing/paid_access.py),
  [committed paid reads](../../../apps/api/app/domains/billing/paid_read.py), and
  the existing revision, invalidation and source trust machinery. Keep the
  package identity and acquired quantity durable when the provider data or
  snapshot temporarily becomes unusable. Apply the agreed one-time authority
  rule at both source application and access-state commit. The next billing run
  and an ordinary LBX end without reversal leave the same package available
  in a current snapshot after authoritative revalidation. Keep snapshot expiry
  finite. Handle missing or stale source evidence and confirmed reversal under
  the agreed policy, while preserving existing periodic lifecycle rules and
  source deadlines. Retain consumer/tenant/product scoping and the neutral
  V3 allowance tuple. Review the cabinet's current/historical read and provenance
  handling in [paid usage](../../../apps/api/app/domains/billing/paid_usage.py),
  [activation history](../../../apps/api/app/domains/billing/allowance_activation.py),
  and [exhaustion validation](../../../apps/api/app/domains/billing/allowance_exhaustion.py)
  for existing assumptions about a subscription and cycle. Usage, reservations
  and result replay stay with the backend. Update the relevant authority/runbook
  sections with the verified delta and operator procedure.

### Focused checks

- Add regressions around the changed boundaries before implementing. Base fast
  fixtures on the proven LBX payloads. Exercise the active `read_current_offer`
  with [the current source tests](../../../apps/api/tests/test_any709_step1_sources.py)
  and [offer QA fixtures](../../../apps/api/tests/test_any709_qa_offers.py).
  Cover valid and unsupported profiles, exact price/quantity, unchanged periodic
  normalization, and missing or conflicting pre-create offer facts. Cover wrong
  owner, agreement, service, amount or currency, incomplete history, unmatched
  funding, pending then paid, and confirmed reversal per the agreed decision.
- Exercise the ordinary publish → review → confirm → prepare → reconcile →
  cabinet/V3 path with the isolated PostgreSQL suite. Cover double submit,
  simultaneous/duplicate/stale reconciliation, restart or uncertain send
  recovery, and later fresh snapshot reads after the next billing run, any
  applicable ordinary end without reversal, and source or snapshot expiry
  followed by successful revalidation. Assert that the same ID and quantity are
  in a current, usable V3 allowance with the corresponding grant. Cover
  historical reads, ownership isolation, periodic renewal and accepted terms
  after republication. Verify the cabinet's one-time payment action and periodic
  management action. Check that downgrade refuses saved one-time mappings and
  purchase terms, including before financial preparation.
- Cover funded price and sellability changes and proven identity or commercial
  scope conflicts. Keep accepted terms and the original hold during review.
  Cover a conflict racing deadline escalation and a conflicting tariff with a
  missing period. Agreement or subscription conflicts at Widget opening affect
  only the purchase. A matching reread cannot restart provisioning while a
  blocking review remains open.
- Exercise the original CREATE deadline with and without a recorded candidate.
  Cover explicitly resuming a proven blank under the sole deadline review and
  re-enrolling previously completed work for a recorded candidate. Ensure the
  assignment reservation retains its review link. Cover pre-dispatch cancellation
  for agreement CREATE, subscription CREATE and assignment, including
  cancellation during the subscription claim. Retry assignment after a
  connection failure proving no send. Recover uncertain writes through readback.
- The [one-time checkout PostgreSQL tests](../../../apps/api/tests/test_any937_one_time_purchase_postgres.py)
  cover checkout on a retained provider account, original customer-key
  conflicts and competing subscriptions on another agreement before CREATE.
  They exercise late cancellation after lease turnover, delayed assignment
  visibility, explicit recovery after the readback deadline, terminal inventory
  candidates and blocked history on a settled, closed agreement.
  The [cabinet component tests](../../../apps/web/tests/components/any709-cabinet.test.tsx)
  check polling across recovery, operator review and completed provisioning.
- Prove that recovery and customer inventory retain a confirmed refund before
  first binding, including budget expiry during binding or the operator's
  inventory check and a concurrent review or binding. Deliver stale paid
  evidence afterwards and verify that it cannot grant or restore access.
  An incomplete read with positive payment evidence at an ordinary end
  preserves the prior finite trust deadline.
- Adapt the [mixed-owner usage contract scenario](../../../apps/api/tests/test_paid_usage_postgres.py#L351)
  using a second synthetic `product_id` with a different `metric_key` and a
  separate allowance. Configure and buy both one-time offers using the same
  contract. Verify that each authorized V3 response carries its own package and
  that cabinet usage is routed and attributed by product and `allowance_id`.
  Exercise the existing refusal for a foreign `allowance_id`. Also return a
  foreign product or metric for the expected ID and verify that the affected
  item's counters are rejected without contaminating the other item's result.
  A confirmed refund preserves that package's usage history and the other
  package's availability.
- Use [Testing Strategy](../../engineering/TESTING.md#commands) for new tests and
  relevant existing modules. Run the smallest command during iteration. The
  following commands select existing tests, with the worktree test DB started
  according to the runbook before PostgreSQL tests.

```bash
npm run test:api:fast -- --pytest-args apps/api/tests/test_any709_step1_sources.py apps/api/tests/test_any709_qa_offers.py apps/api/tests/test_paid_access_policy.py -q
npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_any766_purchase_terms_postgres.py apps/api/tests/test_lbx_monthly_allowance_postgres.py apps/api/tests/test_access_snapshot_postgres.py apps/api/tests/test_paid_usage_postgres.py -q
npm --workspace @anytoolai/web run test:components -- tests/components/CatalogPreview.test.tsx tests/components/any766-purchase-terms.test.tsx
```

**AI execution prompt**

> Implement Step 2 only for ANY-937 Part 1 in Payments Portal. Read
> `docs/exec-plans/active/ANY-937-implementation-plan.md`, its cited sources and
> the Step 1 evidence and owner decision. Check the authorized worktree against
> the `a6c42586` baseline. If the exact 043 contract is incomplete, defer the
> affected change and continue independent characterization. Implement the
> evidenced one-time profile through ordinary publication, buyer review,
> immutable acceptance, existing prepare/recovery, fenced reconciliation and
> current cabinet/V3 reads. Reuse the active `read_current_offer` path and preserve
> the prior periodic, ownership, freshness and recovery contracts. Verify the same
> current allowance after revalidation across the next calculation and applicable
> ordinary end without reversal. Cover the agreed reversal behavior and test
> usage isolation with another product, metric and allowance. Add targeted tests
> including real PostgreSQL where storage or concurrency changes. Run the
> focused checks and final verification from the plan, fix regressions caused
> by the change and rerun affected checks.
> Diagnose discrepancies and proceed independently within the agreed contract.
> For an unresolved decision, pause only its affected changes, explain evidence
> and request the decision. Report behavior, changed files, limits, manual QA
> and PASS, FAIL or NOT RUN with causes and impact. Follow repository and user
> rules. The prompt grants no staging, commit, push, branch switch, merge,
> rebase, changes to another worktree, external writes or production operations.

**Proposed commit**

`ANY-937 - Support one-time non-expiring allowances in Payment Portal`

## Final Verification & Review

- **Live LBX evidence.** Verify Step 1's pre-create offer, settled purchase,
  tied reversal, completed calculation with no new charge or debit, and
  revalidation across any applicable ordinary end. State the exact tested
  profile and what remains unobserved. Test through the ordinary Portal browser
  path with an isolated buyer, a configured contract backend and 043 when
  authorized. Confirm review and saved terms, wait for normal worker readback,
  then compare the cabinet and V3 for the buyer, check the second account and
  verify that successful revalidation preserves the current package. Use the
  runbook's isolated test environment and billing worker preflight. Mark a
  fixture-backed or manual admin observation as such. Part 2 owns live
  PromptTune/Chrome consumption.
- **Automated acceptance.** Step 2 covers the Portal path, retry and restart,
  current allowance after the next calculation and ordinary end where applicable,
  agreed reversal behavior, periodic renewal/historical terms, and the second
  product and metric with cross-package isolation. Check desktop and mobile
  buyer terms and accessibility. Run `npm run check` on the final implementation
  if the local environment supports it, else the broadest supported canonical check. Use
  `npm run generate:check` for changed generated contracts and the repository
  [testing guidance](../../engineering/TESTING.md#verification-and-evidence).
- **Review and handoff.** Check the source binding, DB uniqueness, transactional
  access revision, historical decoding and rollback compatibility, consumer
  isolation and log redaction. Give Part 2 the tested Portal revision, configured
  offer fields and redacted live evidence, stable package and usage contracts,
  and the billing-boundary reproduction method. On the live backend, Part 2
  verifies accumulated usage, reservation/replay/exhaustion and
  `100 → 80 → 80 → 79` on the same ID, then records full ticket acceptance.

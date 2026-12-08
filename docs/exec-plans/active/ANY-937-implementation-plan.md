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
  exact agreement through the payment flow and server reads.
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
  or `NOT RUN` for each material observation in the
  [LBX 043 verification report](../../engineering/evidence/ANY-937/lbx-043.md).
  Use that report for the ticket handoff.
- Use the LBX 043 fixed prepaid profile (seller 21, tariff 38, period 4,
  tariff service 1). Fund the dedicated agreement through the official Widget,
  create the active subscription, then assign its one-time service. To reproduce
  the calculation boundary, wait for a daily control subscription to record its
  next charge and reread the original agreement across the same interval. Its
  original payment, service charge and two balance movements must remain the same.
- The product owner confirmed that a tied, confirmed full reversal makes the
  unused balance unavailable for new paid starts and preserves the original
  allowance ID, accepted terms, recorded usage and results. Purchases with
  ambiguous or incomplete settlement stay pending. The proposed two-hour
  threshold for escalating an unconfirmed payment still needs owner approval.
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

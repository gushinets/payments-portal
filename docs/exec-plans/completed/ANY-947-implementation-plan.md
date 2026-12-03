# ANY-947 — Grant first paid access despite an unrelated unknown LBX status

**Status** — **DONE**. Implementation and local acceptance are complete.

## Final Expected Outcome

The normal Portal customer-inventory worker commits first paid access for a
customer's Proposal AI subscription when its authoritative paid evidence is
complete and discovery is stable. An additional subscription on an open
agreement with an unknown lifecycle can coexist in the same LBX response when
the evidence assigns it unambiguously to Brief Decoder. The additional candidate
stays incomplete and supplies no eligibility. A request to create a new
financial subscription still requires complete customer-wide inventory.

Ambiguous ownership and failures in shared customer evidence continue to block
grants that depend on that evidence. Acceptance checks the committed paid state
for both products in PostgreSQL after the actual background reconciliation path.

## Baseline and scope

- Plan prepared on 2026-12-03. The clean Portal branch `ANY-947` was at
  `a6c4258629963581bb71a5359954b91620346520`. The ticket's two code links point to
  ANY-897 (`0fad850b`). The affected collector and first-access decision are
  present on the planning baseline.
- [ANY-947](https://linear.app/paveldik/issue/ANY-947) is required before sales.
  Record verification in the [ANY-106](https://linear.app/paveldik/issue/ANY-106)
  readiness go/no-go evidence for the release candidate used by
  [ANY-107](https://linear.app/paveldik/issue/ANY-107). There is no implementation
  blocker in Linear. The team deferred [ANY-832](https://linear.app/paveldik/issue/ANY-832).
  This plan uses the current Portal base and has no dependency on ANY-832.
- The change belongs to the collector's handling of a candidate's unknown
  lifecycle. Keep the existing `subscription_lifecycle()` mapping and exception
  contract, financial admission scope, evidence schemas, persistence model, and
  Portal–Kernel wire contract. General cross-product attribution improvements,
  new LBX lifecycle mappings, and the ANY-832 calendar work are outside this
  ticket.

The ticket records a PostgreSQL audit with controlled LBX responses. The raw
response and its origin are unavailable. Live incidence remains unknown. The
planning probe executed the real collector in memory with controlled input and
substituted paid-source receipts. On the baseline, the stable scenario marked
both products incomplete. A local catch alone let Proposal AI stay complete
when the final listing changed the extra candidate's tariff to Proposal AI's
tariff while retaining the Brief Decoder agreement. Among cases with a relevant
unknown candidate, the guarded variant kept Proposal AI complete only with
stable discovery and unambiguous attribution to Brief Decoder. It retained
financial refusal and skipped the point request for a row unrelated to every
held purchase. The five existing unknown-lifecycle normalization cases passed.
The planning probe established collector behavior. The implementation and
follow-up were verified through committed PostgreSQL grants.
[Local verification](#local-verification)

## Step 1 — Scope the unknown lifecycle and verify the first grant

**Status** — Complete, including the P2 attribution fix and local verification.

Read the [API guide](../../../apps/api/AGENTS.md),
[billing architecture](../../../ARCHITECTURE.md#billing-architecture-status),
[ADR 0005](../../architecture/decisions/0005-external-billing-boundary.md) and
its linked authority chain, the [internal contract rules](../../engineering/CODING_CONVENTIONS.md#internal-contracts),
the [billing worker rules](../../engineering/billing-background-operations.md#writers-reads-and-transaction-ownership),
and the [testing guide](../../engineering/TESTING.md). Use the
[Kernel integration map](../../integrations/platform-kernel.md) to confirm the
consumer boundary. The local eligibility decision continues to publish through
the existing paid-state writer.

### Implementation

- Add and run the positive control and the stable unknown-status PostgreSQL
  regression before editing the collector. Record the control's two committed
  grants and the expected regression failure on the missing Proposal AI grant.
  Reuse `claim_inventory()`, `run_inventory()` and `effective()` from the
  [existing PostgreSQL harness](../../../apps/api/tests/test_paid_access_rebase_postgres.py).
  Use one customer with two held purchases, separate open agreements and
  distinct accepted tariffs. Give both bound subscriptions otherwise sufficient
  proof and start with no committed grant for either. Return an additional
  subscription on the Brief Decoder agreement with an unrecognized pair in the
  controlled point response. Set up distinct tariffs explicitly. The
  [historical fixture helper](../../../apps/api/tests/test_billing_worker_postgres.py)
  models a shared tariff by default.
- In [`collect_inventory()`](../../../apps/api/app/composition/purchase_inventory.py),
  handle `LbxResponseInvalid` around the additional candidate's call to
  `subscription_lifecycle()`. Keep the independent agreement-closure check and
  its existing error behavior. Use the existing listing, point response,
  agreement owner and original purchase bindings. Localize the exception only
  for an additional, unbound candidate whose list and point agreement and tariff
  agree and whose agreement belongs to the customer. Require the tariff to
  identify exactly one product among the held purchases. This also covers an
  open LBX agreement without a local binding. When a local agreement binding
  exists, its product must match the tariff's product. A known conflicting
  subscription binding prevents localization.
- Keep the localized candidate's existing `INCOMPLETE` conclusion and continue
  scanning. Retain enough information within the attempt to distinguish these
  lifecycle errors from other incomplete evidence until the second discovery
  returns. Permit the per-product result to stay complete only when the full
  listing identity comparison in `_identities()` is stable, the ordinary scan
  would otherwise return customer-wide `complete=True`, and `pending` is empty.
  Apply the localized error's effect on customer-wide `complete` after evaluating
  that condition. For an attempt with a localized error and unstable or otherwise
  incomplete evidence, retain the previous whole-customer refusal for first
  selection. Preserve existing per-product completeness and conflict handling.
- Return customer-wide `complete=False` for any locally handled unknown
  lifecycle. Reuse [`InventoryResult.require_clear()`](../../../apps/api/app/domains/purchases/inventory_contracts.py)
  and the existing [`inventory_customer()`](../../../apps/api/app/composition/billing_background.py)
  and [`select_primaries()`](../../../apps/api/app/domains/billing/discovery.py)
  paths. Keep the current scheduling, evidence validation and transactional
  access writer. The fix uses the existing LBX calls and persisted evidence.

### Focused acceptance

- **Positive control with both grants.** On a fresh instance of the same
  two-product fixture, return only the two bound, eligible subscriptions in
  both lists. Run the same inventory worker and read the saved effective state
  through `effective()`. It contains first grants for both Proposal AI and
  Brief Decoder. This control also passes before the fix and establishes that
  the Brief Decoder source can receive a grant on its own.
- **Stable and unrelated.** The second discovery request completes. The saved
  effective state includes a first Proposal AI grant and no Brief Decoder grant,
  using the same two bound sources as the positive control. The ordinary
  `require_clear()` check for Proposal AI on the stable scenario's collector
  result still raises `PurchaseInventoryIncomplete`, with Proposal AI complete
  and customer-wide inventory incomplete.
- **Unique tariff without a local agreement binding (P2).** Both listings and
  the point response agree on the extra subscription's open agreement and Brief
  Decoder tariff. The agreement point response confirms the customer owns the
  agreement. The worker commits only the Proposal AI grant. The additional
  candidate remains `INCOMPLETE` without a linked purchase, and `require_clear()`
  refuses financial admission.
- **Ambiguous on the first read.** On the extra record, a Brief Decoder agreement
  and a Proposal AI tariff disagree. The worker commits no first Proposal AI
  grant. Keep the existing customer-wide failure behavior for account ownership,
  discovery and similar shared evidence errors.
- **Changed final read.** The extra record starts on the Brief Decoder agreement
  and tariff. The second list gives the same record a Proposal AI tariff and
  retains the agreement ID. The worker commits no first Proposal AI grant and
  the financial check remains closed. This control distinguishes the final guard
  from an exception catch alone.
- **Stable lists with a separate conflicting point response (PLAN-1).** Keep
  the unambiguously Brief Decoder candidate with an unknown status from the
  stable scenario. Add a second unbound record with a different subscription ID
  whose two list entries both carry the Brief Decoder agreement and tariff. Its
  point response for the same ID retains that agreement and gives the Proposal
  AI tariff. Verify that the worker reads the conflicting point and completes
  both discovery reads with identical identity tuples. The worker commits no
  first Proposal AI grant. This control exercises independent customer-wide
  incompleteness while the final list comparison succeeds.

These cases run through the real worker entry point with fresh database state
for each case. Existing tests cover ordinary first activation, shared evidence
failures, known-sibling conflicts and strict lifecycle normalization.
[`test_paid_access_primary_scope_postgres.py`](../../../apps/api/tests/test_paid_access_primary_scope_postgres.py)

```bash
python scripts/repo.py test api-postgres --workers 1 --pytest-args apps/api/tests/test_paid_access_primary_scope_postgres.py -k any947 -q
python scripts/repo.py test api-fast --pytest-args apps/api/tests/test_billing_subscription_reconciliation.py -k 'unknown_lifecycle or unrecognized_lifecycle_is_incomplete' -q
npm run check
```

### Local verification

Verified on 2026-12-03 in the working tree based on
`a6c4258629963581bb71a5359954b91620346520`. The tested API diff has SHA-256
`53bed2a34e28257061681299bb307553b5c4822beaf6946b61a053d567e1b6e1`
from `git diff HEAD -- apps/api`.

- On the original baseline, the positive control committed both first grants.
  The stable unknown-status regression failed at the missing Proposal AI grant.
  Before the P2 correction, the new tariff-only regression failed at the same
  assertion while the positive control passed.
- All six PostgreSQL acceptance cases passed after P2 through the inventory
  worker. Both grants were committed in the positive control. The stable and
  tariff-only cases committed only the Proposal AI grant and refused financial
  admission. The agreement/tariff conflict, changed final listing, and PLAN-1
  committed no first grant.
- The P2 follow-up reran all six cases successfully. In two PostgreSQL
  diagnostics, temporarily disabling the agreement/tariff conflict guard or
  the independent completeness guard in memory caused its respective test to
  fail at the persisted Proposal AI grant assertion. For PLAN-1, both decoded
  listings had identical identity tuples and the second unbound subscription's
  point read returned the conflicting tariff.
- All 92 fast subscription-reconciliation tests passed.
  `python scripts/repo.py test api` passed 4,163 tests, including 1,428
  PostgreSQL tests, with one Windows-only test skipped. Ruff, documentation,
  architecture, generated-contract, and `git diff --check` checks passed.
- `npm run check` stopped at the package-manager version check
  (`EBADDEVENGINES`). The environment had npm 11.11.1 and the repository requires
  11.19.1. The API and static check results above come from separate runs.

### Original AI execution prompt

> Implement only Step 1 of ANY-947 in the Payment Portal repository. Read this
> plan, including its baseline, sources and focused acceptance cases. Confirm
> the current checkout is the authorized ANY-947 base or a compatible
> descendant with the same collector behavior. Preserve existing worktree
> changes. If a required base differs, inspect the difference and defer
> dependent edits if the agreed behavior cannot be verified. ANY-832 is
> deferred and is not a prerequisite.
>
> Follow `AGENTS.md`, `apps/api/AGENTS.md` and the linked billing and engineering
> sources. First prove the two grants in the PostgreSQL positive control and
> reproduce the missing committed Proposal AI grant in the stable unknown-status
> case in `apps/api/tests/test_paid_access_primary_scope_postgres.py`.
> Use the existing `claim_inventory()`, `run_inventory()` and `effective()`
> helpers with controlled LBX responses. Record the expected failing grant
> assertion on unchanged production code. Then make the collector change in
> `apps/api/app/composition/purchase_inventory.py`. Preserve the classifier
> exception, existing claims and writes, and full customer inventory requirement
> for financial admission. Localize only proven single-product candidate errors.
> Preserve the final full identity comparison and keep first access closed after
> an unstable reread, unresolved original operation, or other incomplete evidence
> in an attempt that used the local handler. Reuse the existing primary selector
> and paid-state commit. Run the positive control, the stable unknown-status
> case with financial refusal, the ambiguous and changed-list controls, and
> PLAN-1 with stable lists and a separate conflicting point response. Assert
> persisted grants through `effective()`.
>
> Use the focused commands and the broadest supported canonical check. Diagnose
> failures or deviations from the plan using the available sources. Fix failures
> caused by this change and rerun the affected checks. If a necessary decision
> falls outside the agreed scope or contracts, explain the evidence, pause the
> affected work, ask for the decision, and continue independent authorized work.
> Report changed files, observed behavior, checks that passed, failed or were
> skipped, and any manual QA still needed. Explain each failure or omission and
> its impact on acceptance. The prompt grants no permission to stage, commit,
> push, switch branches, merge, rebase, or edit other worktrees. Follow the
> user's data access and local test rules. Obtain explicit approval for mutations
> in live external or production systems.

### Proposed commit

`ANY-947 - Preserve first paid access on unrelated unknown LBX status`

## Final Verification & Review

Step 1 local acceptance is complete on the tested working diff. Local review
confirmed the exception scope, the full listing comparison, and preservation
of the wire and persistence contracts. [Local verification](#local-verification)

The acceptance run uses synthetic customer data and controlled LBX responses
through the actual Portal worker and PostgreSQL writer. Attach its result for
the release-candidate SHA to ANY-106 evidence before the ANY-107 sales launch.
Retain the existing Phase 0 and release requirements. The controlled regression
establishes the Portal behavior for the documented scenario. Production incidence
and the origin of the extra LBX record remain separate evidence questions.

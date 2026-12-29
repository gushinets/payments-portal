# DEV-1076 — Faster billing work selection in PostgreSQL

## Final Expected Outcome

An embedded Portal worker calling `BillingWorker.tick()` gets the first eligible, unlocked item for its lane or a prompt empty result. With two urgent callers and one normal caller, the full `work.claim_work()` path must work reliably through 5,000 stored subscriptions under the original database limits. A successful call returns one committed owner and lease. An empty result starts no processing. A failed commit grants the caller no authority to start HTTP.

Accept the change with comparable PostgreSQL plans, repeated measurements and correctness tests. Show lower selection cost at 1,000 and 5,000, no material regression at 100, zero timeouts after the fix, and correct recovery under contention. Require a separate fast empty result for each source lane at every size using the local benchmark rule in Step 1. This removes a delay **before** a queued activation or scheduled check can run. Payment-to-access latency and LBX throughput have separate inputs.

## Scope and starting point

- [DEV-1076](https://linear.app/paveldik/issue/DEV-1076/uskorit-vybor-zadach-billinga-v-postgresql-i-ustranit-tajmauty) is a standalone high-priority child of [DEV-820](https://linear.app/paveldik/issue/DEV-820), the billing tracker. Work only in `payments-portal`. This is a proposed implementation as of 28 December 2026.
- The planning checkout was clean on DEV-1068(`0b56eca6`), a UI focus/contrast change. Target Portal `main` or its intended successor. Local `main` at DEV-1077(`4801feb6`), the pilot SDK release, has the same relevant worker, query, model and billing test code. Recheck the actual base before editing. Do not carry over unrelated UI work.
- [DEV-951](https://linear.app/paveldik/issue/DEV-951) covers accelerated activation. [ANY-951(#213)](https://github.com/gushinets/payments-portal/pull/213) is not a prerequisite. The local `ANY-951` branch has `_activation_wait_is_live` with activation signals and a Widget fallback. The inspected `main` uses `_widget_wait_is_live`. Preserve the helper and signal semantics on the implementation base. If these change between runs, repeat the affected baseline and comparisons on the integrated version.
- Leave purchase preparation to [DEV-1075](https://linear.app/paveldik/issue/DEV-1075), UI polling to [DEV-1088](https://linear.app/paveldik/issue/DEV-1088), duplicate LBX reads to [DEV-1091](https://linear.app/paveldik/issue/DEV-1091), check intervals to [DEV-1092](https://linear.app/paveldik/issue/DEV-1092) and worker sizing to [DEV-1093](https://linear.app/paveldik/issue/DEV-1093). Keep trust, ownership checks, webhook handling, grants, public contracts, deployment and timeouts unchanged.

### Evidence and open measurements

The ticket and the [24 December repeat](https://linear.app/paveldik/issue/DEV-1076/uskorit-vybor-zadach-billinga-v-postgresql-i-ustranit-tajmauty#comment-7d5595ca) report synthetic PostgreSQL 18.4 runs on ANY-951(`872262e4`), before the wait fix. Each cell describes three concurrent calls. The counts describe database contents, including waiting subscriptions. They say nothing about simultaneous buyers.

| Subscriptions | Work rows / allowances in original run | Original range or failures | Repeat with 15 ready reconciliations |
| ---: | ---: | --- | --- |
| 100 | 185 / 79 | 111–155 ms | 33–45 ms |
| 1,000 | 1,805 / 799 | 3,008–3,967 ms | 1.16–1.50 s |
| 5,000 | 9,005 / 3,999 | 3 statement timeouts | urgent ~4.4 s each, normal timed out |

A pre-PR query also reproduced the problem. JIT took 912 of 1,036 ms in one repeat at 1,000. Turning it off still left a normal timeout at 5,000. The separate ~3 ms JIT-off result used a simplified queue. These are leads for investigation. Step 1 must establish comparable distributions on the actual base. The exact original seed and a numerical latency SLA are unspecified.

## Current path and invariants

Follow [ADR 0005](../../architecture/decisions/0005-external-billing-boundary.md#decision), [unified urgent scheduling](../../superpowers/specs/2026-09-15-external-billing-boundary-design.md#unified-urgent-scheduling), the [access contract](../../superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md) and the [live-source amendment](../../superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md). The [data model](../../architecture/payment-portal-data-model.md) makes `billing_work_items` scheduling state. Keep [contour isolation](../../architecture/contours.md#isolation) and [transaction ownership](../../../ARCHITECTURE.md#persistence-boundary) intact.

1. [`billing_worker_resources`](../../../apps/api/app/composition/billing_worker.py) builds the bounded pool. [`BillingWorker.tick`](../../../apps/api/app/jobs/billing.py) submits one claim after lane admission, with local work on its own path. [Worker settings](../../engineering/billing-background-operations.md#embedded-worker-settings-and-resource-limits) reserve independent slots. The pool has four connections with the ticket's source counts and no delivery recipients. Configured recipients add capacity.
2. [`work.claim_work`](../../../apps/api/app/domains/billing/work.py) gets a database timestamp and lane kinds. Source claims use [`connection_account`](../../../apps/api/app/domains/billing/customer_scope.py) and [`connection_accounts`](../../../apps/api/app/infrastructure/queries/billing_customers.py), including both origin lookups and conflict refusal. Keep these in the measured path. Local and delivery use the configured tenant and region. Delivery requires a recipient.
3. [`billing_work.claimable`](../../../apps/api/app/infrastructure/queries/billing_work.py) selects one pending or reclaimable running row. Preserve kind-specific account, exact/prefix key, operation/customer, sweep, user and recipient predicates. Preserve both `RESOLVED_PURCHASE_STATES` exclusions for the current operation and subscription kind sets. A missing lease or expiry at or before `now` permits selection. A live queue lease, an actual row lock and a live source wait are distinct reasons to skip work. A subscription lease alone does not exclude every reconciliation.
4. Keep the Widget key check and the generation, inventory owner, source fence, window and ordinary deadline checks from the base. Preserve ordering by `(is_widget, next_attempt_at, work_item_id)`. Priority determines lane membership. It does not reorder rows within a lane. Apply all predicates and [`FOR UPDATE SKIP LOCKED`](https://www.postgresql.org/docs/18/sql-select.html#SQL-FOR-UPDATE-SHARE) to the ordered selection with `LIMIT 1`. Lock only the queue row. An arbitrary candidate limit before filtering or locking can return false empties.
5. `claim_work` retains the reclaim payload rule, fresh owner, I/O timeout plus 30 seconds, generation, running state and attempt bookkeeping including the Widget exception. It commits before returning `WorkClaim`. [`coalesce`](../../../apps/api/app/infrastructure/persistence/billing_work.py), `verify_claim` and `finish` preserve newer signals and reject stale owners. Leave the transaction and HTTP boundary here.

## Step 1 — Reproduce the slowdown and freeze selection behavior

**Result.** The unmodified implementation has an executable PostgreSQL regression, an isolated timing series with plans and stable expected item IDs for each lane. Only test code changes in this step.

### Characterization and test ownership

Read [API rules](../../../apps/api/AGENTS.md), [delivery workflow](../../engineering/AGENT_WORKFLOW.md), [test fixtures and factories](../../engineering/TESTING.md#test-fixtures) and the current path above. Use [`migrated_database` and `postgres_session_factory`](../../../apps/api/tests/conftest.py) backed by [`PostgresTestDatabase`](../../../apps/api/tests/support/postgres.py), [`step1_settings`](../../../apps/api/tests/support/any709_step1.py) and [`work_factory`](../../../apps/api/tests/factories/billing_worker.py) where its defaults fit. Set priority, scope, owner and deterministic identifiers explicitly. Use committed data visible to independent sessions.

Add missing deterministic cases in `apps/api/tests/test_billing_work_claim_postgres.py`. Keep existing test owners below, under `apps/api/tests/`. Do not import helpers from other `test_*.py` modules. Share new setup in `factories/` only when reused.

| Existing coverage to run | Additional assertions where missing |
| --- | --- |
| `test_paid_access_cadence_postgres.py`, `test_billing_inventory_scheduling_postgres.py`, `test_billing_worker_postgres.py` | Check exact due, 30-minute and five-minute boundaries with a controlled DB clock. Include due versus future, priority/trust alone, paid early promotion, fallback read time, missing time, non-primary, multiple cycles, equal issuance times and latest calendar-only end. Check both lanes and tied item IDs. |
| `test_billing_retained_scope_postgres.py`, `test_purchase_resolution_postgres.py`, `test_any937_one_time_purchase_postgres.py` | Exercise foreign and ambiguous account, escaped account prefix, operation fallback, both resolved states by kind, one-time and mixed references. Include canonical, noncanonical and non-UUID text. A failed match must keep the old eligibility outcome without a cast error. |
| `test_billing_bound_subscription_postgres.py` | Ordinary normal work wins over an earlier Widget check. Check live and released waits, stale generations and an independent ordinary deadline. Exercise activation signals only where implemented. |
| `test_billing_worker_postgres.py`, `test_billing_background_recovery_faults_postgres.py` | Race independent owners for one item, then multiple items. Hold a leading row lock from a separate transaction through selection. Cover a long leased/filtered prefix, all busy, release with work due, expiry/reclaim, stale completion, a newer hint during processing and lost commit acknowledgement. Assert persisted owner, generation, attempt and next due as well as return values. |
| `test_billing_trust_expiry_postgres.py`, `test_allowance_exhaustion_receiver_postgres.py`, `test_access_invalidation_recipients_postgres.py` | Check local sweep, trust expiry, create deadline, exhaustion and delivery. Exercise a foreign tenant/region and wrong or missing recipient. Source urgency predicates must stay absent here. |

Use barriers and held transactions, never sleeps. Assert exact winners in serial cases and a valid set of distinct winners in races. Keep wall-clock performance assertions out of the routine suite. For the worker journey, build on `test_billing_worker_two_products_link_hint_reconcile_and_restart`, `test_billing_worker_local_expiry_is_provider_free_idempotent_and_refresh_wins` and `test_recipient_failure_ack_n_plus_one_and_cli_are_independent`. Add any missing checks for the first outbound call at the simulated transport boundary.

### Reproducible comparison

Add `apps/api/tests/benchmark_billing_work_claim.py` as an explicitly selected pytest module outside default discovery. Reuse the migrated fixture for all physical database ownership. For measured calls use the real `billing_worker_resources` pool pointed solely at that fixture's scenario URL. Follow the `BillingWorker.start` substitution in `test_billing_worker_http.py` to suppress loops only in this benchmark. Use synthetic configuration, no recipients and fail-on-use external transports. Close resources before fixture teardown. Verify that explicit selection collects cases and ordinary collection excludes the benchmark.

1. Seed 100, 1,000 and 5,000 linked purchase/subscription records with account, customer, user, product scope, reconciliation and applicable trust-expiry rows. About 80% are active primaries with allowances, the remainder await activation. Target the ticket's counts where representative. Record the actual counts, due distribution, deterministic key order and any differences. Avoid artificial filler. Commit, run `ANALYZE` and record the migration head.
2. At each size cover **sparse** (15 ready reconciliations across both lanes, about 2% of subscriptions with active source leases), **empty** (future work, no early promotion), **many ready** and **busy first** (locked, leased and filtered leaders with eligible rows behind). Keep most rows future-dated in the sparse case. Ensure capacity for two urgent and one normal success in nonempty waves. Validate expected eligibility before timing. Measure the all-busy variant of the empty case separately. Expect no claim when every otherwise eligible row is locked or leased.
3. Use PostgreSQL 18.4 as pinned in [test Compose](../../../docker-compose.test.yml). Verify four pool slots, no overflow, 2 s pool and lock limits, 10 s statement limit and JIT on. Start two `URGENT` and one `NORMAL` call together behind a barrier in three independent sessions. Time each complete `work.claim_work()` with a monotonic clock through return or exception. Exclude seeding, barrier waits, plan collection and task execution. Separately race owners from two worker instances sharing the scenario database.
4. Use one warm-up and 20 measured waves per size and case on each revision. Report the warm-up separately and exclude it from percentiles. Restore the same committed fixture state before every wave, including attempts, generations, payloads and leases. Anchor times away from moving boundaries and verify the intended ready counts. Reuse the pool, log cache conditions and preserve the same preparation behavior across versions. Record and clean up every failure. Save the evidence before reporting any timeout, error, duplicate, false empty, wrong selection or failed performance check. Do not count an exception as an empty return.
5. Separately capture the actual bound selector and parameters for each lane, size and case with test-only SQLAlchemy instrumentation. Replay on equivalent data and bindings under [`EXPLAIN (ANALYZE, BUFFERS, SETTINGS)`](https://www.postgresql.org/docs/18/sql-explain.html) and roll back to release locks. Retain timeouts and estimated plans if instrumentation overruns. Obtain missing analyzed plans in a separate, bounded diagnostic transaction on the disposable database, labeling any relaxed diagnostic limit and excluding that run from acceptance. Compare loops, scanned and filtered rows, sorts, buffers, planning/execution time and JIT. Isolate JIT on the full sparse and empty sets at 1,000 and 5,000 with transaction-local `jit = off` on a fresh plan. [JIT decisions occur at planning time](https://www.postgresql.org/docs/18/jit-decision.html). Keep normal runs at the original settings.
6. Save sanitized plans and raw samples under the run's ignored `.harness/` directory. Produce a separate report keyed by revision plus any uncommitted diff identity, harness version, machine/load, storage, settings, seed, case and lane. Include sample counts, median and p95 latency for completed calls, separate successes, empties, errors and timeouts, and committed claims per second over the measured wave wall time. Count each concurrent interval once. Show censored samples explicitly and leave unavailable percentiles blank. Report setup and total test time separately.

### Performance regression and empty results

Apply these checks only in the explicit benchmark. Keep the original pool, lock and statement limits. Use nearest-rank percentiles over individual measured calls, grouping each size, case and lane separately. A complete series has 40 urgent and 20 normal observations.

- **Empty results.** For both the future-only and all-busy cases, require every call to return `None` and p95 below the [worker's one-second idle pause](../../../apps/api/app/jobs/billing.py#L381). Record median, p95 and pass/fail for each group. The pause is a local comparison for idle polling. It sets no production SLA. A missing group, a failed check or a reproducible multi-second delay keeps acceptance open. Investigate noisy samples and repeat matched series, retaining all results.
- **Reproduce before changing SQL.** A selector timeout at the original limits or a reproducible failure of the empty-result check supplies the failing regression. Verify the failure comes from selection on valid data. A broken fixture, a pool setup error or incorrect work is a separate problem.
- **Slow selection without either failure.** Use the initial series to identify a slow lane and case at 1,000 or 5,000 with a repeatable expensive scan or material JIT cost in the real plan. For that group, save the lower quartile (p25) of full `claim_work()` times as a fixed reference in the run's ignored evidence. The focused benchmark assertion is `median(full claim time) < saved p25`. This tests whether a typical call beats the faster quarter of the original distribution without depending on a particular SQL plan. A percentile alone does not establish a defect.
- **Confirm the fallback independently.** Before editing, rerun that group for another 20 waves on unchanged code with the saved reference. Require the assertion to fail and the same expensive work to recur. Replay it after the change with the identical input and reference. Require the assertion to pass and the plan to show the reduction. Never recalculate the reference from the candidate or commit a machine-specific threshold. If the reference is unstable or no bottleneck is evident, investigate the environment and seed. Defer query edits until there is a reproducible failure.

### Checks and handoff

From the repository root, follow [test server lifecycle](../../engineering/TESTING.md#test-environment-and-server-lifecycle). Verify the effective test target is disposable. If needed use `make test_db_up` with the locally available pinned image and `make test_db_stop` only for a server started for this work. Never point migrations at the application database. Use the following after creating the proposed modules. One pytest worker still runs three simultaneous claim calls.

```bash
python scripts/repo.py lint api
npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_billing_work_claim_postgres.py apps/api/tests/test_billing_worker_postgres.py apps/api/tests/test_paid_access_cadence_postgres.py
npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/benchmark_billing_work_claim.py -s
```

Expect lint and characterization to pass. The Step 1 implementer hands off the failing benchmark output, lane, size, case, seed, plans, raw samples and exact replay command. For the no-timeout fallback include the frozen reference and how to supply it to the benchmark. Keep that input outside source control. Without this evidence Step 2 stays pending. Never lower a timeout to provoke a failure.

### AI execution prompt

```text
Implement only Step 1 of docs/exec-plans/active/DEV-1076-implementation-plan.md in payments-portal. Read that step, Current path and invariants, root and apps/api/AGENTS.md, docs/engineering/AGENT_WORKFLOW.md and TESTING.md. Check git status, the intended Portal main-based revision and actual activation wait helper. ANY-951 is optional. Defer dependent work if the base or disposable PostgreSQL 18.4 target is unavailable.
Characterize apps/api/app/domains/billing/work.py::claim_work and infrastructure/queries/billing_work.py::claimable without editing production code. Reuse tests/conftest.py, factories/billing_worker.py, step1_settings and composition/billing_worker.py::billing_worker_resources under apps/api. Add the missing PostgreSQL cases and explicit benchmark from Step 1. Preserve scope, priority, paid promotion, waits, ordering, locks, generations, local and delivery semantics. Use synthetic inputs only and no live HTTP. Run the Step 1 commands and the existing suites for affected cases. Apply Performance regression and empty results. Report empty checks separately by lane and size. If neither a selector timeout nor a slow empty result reproduces, confirm the measured bottleneck and the frozen-reference assertion on an independent unchanged run. Hand off the failing case, both lanes' plans, exact replay inputs and command. Defer Step 2 without a reproducible failure. Do not optimize yet.
Investigate discrepancies first and decide from evidence within scope and contracts. If clarification is essential, pause only affected work, state findings and the needed decision, ask and continue independent work. Fix introduced failures and rerun affected checks. Report behavior, files, baseline evidence, limitations, required manual QA and checks passed, failed or not run. Give reasons and acceptance impact for failures and omissions.
Do not stage, commit, push, switch branches, merge, rebase or edit other worktrees. Follow task rules for data access and local checks. Changes to real external or production systems require explicit permission.
```

**Proposed commit**

`DEV-1076 - Reproduce PostgreSQL billing claim timeouts and cover selection invariants`

## Step 2 — Reduce repeated work in the locking query

**Start and result.** Start only with Step 1's failing performance check, plans and replay inputs on the same integration base. Match the environment and seed. If they change, repeat Step 1's affected measurements on unchanged code first. The production change belongs in `apps/api/app/infrastructure/queries/billing_work.py::claimable`. Keep its API and one atomic ordered locking select, with the existing owner update and commit in `work.claim_work`. Stop when the smallest measured change passes final verification.

Read [API and persistence conventions](../../engineering/CODING_CONVENTIONS.md#api--python), [`BillingWorkKind`, `BillingWorkState` and resolved states](../../../apps/api/app/models/enums.py), [`BillingWorkItem`](../../../apps/api/app/models/billing_operations.py), [subscription and scope indexes](../../../apps/api/app/models/billing_subscriptions.py), [allowance indexes](../../../apps/api/app/models/billing_allowances.py) and [`paid_access.latest_paid_allowance_end`](../../../apps/api/app/infrastructure/queries/paid_access.py). Reuse existing SQLAlchemy expressions and enum owners. Preserve the SQLite path.

### Selection rule

Split predicate construction by the existing `urgent` argument in Python. For `None` retain the local/delivery query and ordinary due check. For both source lanes retain all shared filters and wait checks. Use these definitions for the change and its tests.

| Symbol | Existing meaning |
| --- | --- |
| D, W, R | `next_attempt_at <= now`, Widget activation check, subscription reconciliation, respectively |
| P | `priority > 0` |
| T | A same-account subscription matching the work reference has `projection_valid_until <= now + 30 minutes`. Keep T's existing kind coverage. |
| A | A same-account subscription matching the work reference is primary in a product scope and its latest qualifying paid allowance ends by `now + 30 minutes`. |
| old | `coalesce(work.last_attempt_started_at, subscription.last_authoritative_read_at) <= now - 5 minutes` on that same subscription. Missing both timestamps cannot qualify early. |

The current rule requires `D OR (R AND EXISTS(A AND old))` and routes on `U = NOT W AND (P OR T OR (R AND EXISTS(A)))`. Every early candidate is an urgent reconciliation. Therefore use the following equivalent conditions, with one occurrence of the latest-allowance lookup per source statement.

```text
normal  = D AND NOT U
urgent  = NOT W AND (
              (D AND (P OR T))
           OR (R AND EXISTS(A AND (D OR old)))
          )
```

Keep `D OR old` inside the same correlated paid existence test. A future paid reconciliation may qualify early. Priority or trust alone cannot advance a future attempt. An already due paid row does not need to pass the early retry interval. Preserve the latest cycle selected by `calendar:v1` or `timestamp:v1`, then `created_at DESC, allowance_id DESC LIMIT 1`, including a null end. Do not substitute `MAX(period_end)` or discard a latest null.

The planning comparison covered both lanes, three kind groups (reconciliation, Widget, other), every combination of D, P, T and paid eligibility, and three age results (true, false, unknown). The formulas matched in all 288 modeled cases. Requiring D everywhere lost four. This checks the algebra only. Confirm SQL correlation, null behavior and cost on PostgreSQL.

### Plan-driven changes and stopping rule

1. Apply the lane simplification and remeasure the slowest sparse and empty cases. Check generated SQL and actual subplan loop counts. One expression in SQL can still execute for many outer rows. Retain only changes that preserve the contract and improve or simplify the measured path.
2. Where the baseline shows repeated scans from `CAST(id AS text) = scope_reference`, expose the native indexed UUID column to equality. Use a small local SQLAlchemy [`CASE` expression](https://www.postgresql.org/docs/18/functions-conditional.html#FUNCTIONS-CASE) on the PostgreSQL **reference** side. Cast only an exact lowercase, hyphenated 8-4-4-4-12 hex representation of length 36, otherwise yield typed null for that comparison. A separate `AND` guard is insufficient. Preserve exact text semantics for uppercase, alternative spellings and non-UUID keys. Do not filter heterogeneous work globally. Keep the existing JSON and wait guards. Compare plan nodes and regression results for each changed lookup.
3. Recheck the migrated indexes in `apps/api/alembic/versions/20260924_0001_clean_first_install.py` and `20261028_0005_billing_worker.py` against actual plans. Inspect `ix_billing_work_items_kind_state_due`, `ix_billing_work_items_claim_scan`, `ix_billing_product_access_scopes_primary_subscription` and `ix_purchased_allowances_subscription_cycle`. Avoid a speculative migration. If a repeated scan or sort still dominates, test a single targeted index on the disposable fixture. Keep it only with incremental evidence across all sizes, including write cost. In that case pair model metadata with a new Alembic revision and PostgreSQL migration tests for fresh install, upgrade with existing rows and safe reversal. Never edit historical migrations or rewrite references.
4. Keep JIT unchanged by default. Use the diagnostic comparison to separate compilation cost from repeated reads. Only if compilation still prevents acceptance after SQL improvements, evaluate a PostgreSQL transaction-local setting on source claims with fresh and reused plans. Require measured net benefit including the extra round trip and prove settings do not leak on commit or rollback. Avoid global or pooled session changes. If the result still falls short, report the dominant node and remaining gap. Do not increase limits, drop guards, cache ownership or introduce a second claim path.

### Checks

Add regressions for any uncovered cases with the change. Rerun Step 1's focused and benchmark commands unchanged, then the affected consumers. Use these while iterating and the broadest supported final check. The full check includes fast checks, a Next.js build and the PostgreSQL partition. Avoid duplicating complete runs on identical inputs. API lint includes Ruff checks and formatting. There is no separate API type-check script.

Use already installed dependencies and an authorized local test environment. The [full check](../../../scripts/repo.py#L4522) inherits environment settings. Disable Next.js telemetry and browser E2E for this invocation only. If a safe local run is unavailable, report what was skipped, why and the impact on acceptance. Continue the permitted focused checks.

```bash
npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_billing_bound_subscription_postgres.py apps/api/tests/test_billing_inventory_scheduling_postgres.py apps/api/tests/test_billing_background_recovery_faults_postgres.py apps/api/tests/test_billing_retained_scope_postgres.py apps/api/tests/test_purchase_resolution_postgres.py apps/api/tests/test_any937_one_time_purchase_postgres.py
npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/test_billing_trust_expiry_postgres.py apps/api/tests/test_allowance_exhaustion_receiver_postgres.py apps/api/tests/test_access_invalidation_recipients_postgres.py
npm run test:api:fast -- --pytest-args apps/api/tests/test_billing_worker.py
npm run architecture:check
npm run check:fast
NEXT_TELEMETRY_DISABLED=1 RUN_E2E=false npm run check
```

Expect all affected tests to pass. Replay the failing Step 1 check unchanged, including its saved reference when applicable. Require the correct work at the original limits and a passing empty-result check for every group. Inspect the before/after plans and timing report against the table below. An improvement on a simplified fixture alone leaves the ticket open.

### AI execution prompt

```text
Implement only Step 2 and its Final Verification & Review in docs/exec-plans/active/DEV-1076-implementation-plan.md for payments-portal. Read root and apps/api/AGENTS.md, ARCHITECTURE.md, ADR 0005, docs/engineering/CODING_CONVENTIONS.md, AGENT_WORKFLOW.md and TESTING.md. Verify status and the main-based revision, Step 1 failing regression, harness, unchanged baseline, plans and replay input including any frozen reference. Preserve the activation wait helper present there. ANY-951 is optional. Reproduce stale baseline evidence before editing. Defer dependent changes if prerequisites are missing.
Optimize apps/api/app/infrastructure/queries/billing_work.py::claimable using the Step 2 lane rules, paid_access.latest_paid_allowance_end, existing enum owners and measured index access. Preserve early paid eligibility, scoped filters, resolved exclusions, Widget ordering, waits, one ordered SKIP LOCKED query, domains/billing/work.py transaction and generation handling, local and delivery consumers. Keep mixed references safe. No LBX, cadence, worker-count or timeout changes. Follow the plan's evidence gates for any index or JIT adjustment.
Replay the Step 1 failure under identical PostgreSQL 18.4 conditions without changing its criterion. Require fast empty results for both lanes at every size under Step 1's rule. Run the Step 2 checks with installed dependencies in an authorized local environment. Use NEXT_TELEMETRY_DISABLED=1 RUN_E2E=false npm run check for the full run or explain why it is unavailable. Review plans, worker journeys, failures, concurrency and diff against all five criteria. Investigate discrepancies first. Decide independently within scope and contracts. If clarification is essential, pause only affected work, explain the findings and decision needed, ask and continue independent work. Fix introduced regressions and rerun affected checks.
Report behavior, files, both revisions, before/after evidence, limitations, manual QA and checks passed, failed or not run. Give reasons and acceptance impact for failures and omissions. Do not stage, commit, push, switch branches, merge, rebase or edit other worktrees. Follow task rules for data access and local checks. Changes to real external or production systems require explicit permission.
```

**Proposed commit**

`DEV-1076 - Reduce repeated PostgreSQL work when claiming billing jobs`

## Final Verification & Review

The implementer runs the following checks on the final revision and supplies a comparison report. The reviewer checks the raw plans against the report. This plan records the intended tests. Planning covered source, branch and test inspection plus the Boolean comparison. No new PostgreSQL performance or integration result is claimed.

| DEV-1076 acceptance | Required evidence from Steps 1 and 2 |
| --- | --- |
| 1. Reliable and fast selection | Check both lanes at all three sizes and all four distributions. No timeout, error, duplicate or incorrect empty. Require a separate Step 1 pass for each lane and size for future-only and all-busy empties. A repeatable multi-second empty result blocks acceptance even when no timeout occurs. |
| 2. Reduced cost | Show the same Step 1 performance check failing before and passing after, with the frozen comparison input where applicable. Paired timings and `EXPLAIN` plans show the work removed at 1,000 and 5,000. Check 100 against repeat-run variability. Repeat noisy comparisons under equal load. Do not infer a speedup ratio from timed-out calls or accept a repeatable material small-queue regression. |
| 3. Same eligible work | Compare expected IDs and persisted state for scope, resolved exclusions, lane promotion, time boundaries, ordering, active waits and skipped leaders. Recheck the integrated activation helper whenever the base changes. |
| 4. Concurrency and recovery | On real isolated PostgreSQL prove distinct owners cannot claim the same live item. Verify lock release, lease expiry, rejected stale result, a preserved newer generation and no HTTP on failed claim acknowledgement. |
| 5. Shared consumers and I/O | Run source, local expiry and recipient delivery through `BillingWorker.tick` with synthetic transports. Inspect committed state from an independent session before the first simulated outbound call. Empty and failed claims make none. Local expiry remains provider-free and delivery stays recipient-scoped. |

Review worker failures and unexpected retries in test output, check `git status --short --branch --untracked-files=all`, `git diff --check` and the complete diff including new files. Exclude secrets, raw logs, unrelated edits and runtime policy changes. Keep results in a separate verification report or an authorized PR. If the pinned server, baseline or mandatory evidence is unavailable, record the missing cases and rerun the listed commands before sign-off. Live LBX, Kernel, browser and production traffic are outside this database-only check.

# DEV-1076 — Faster billing work selection in PostgreSQL

## Objective and scope

For each source lane, `work.claim_work()` must claim the first eligible,
unlocked item or promptly return an empty result with up to 5,000 stored
subscriptions under the original database limits.

[DEV-1076](https://linear.app/paveldik/issue/DEV-1076/uskorit-vybor-zadach-billinga-v-postgresql-i-ustranit-tajmauty)
covers selection and claim in Payments Portal. The comparison base is
`main` at DEV-1071(`9cdacad3`), including the activation wait behavior
from ANY-951. Polling, activation policy, LBX reads and retry cadence, worker
sizing, database limits, public contracts and deployment are outside scope.
Follow [ADR 0005](../../architecture/decisions/0005-external-billing-boundary.md).

## Step 1 — Reproduce the timeout and characterize selection

### Check claim latency

Run the [opt-in claim benchmark](../../../apps/api/tests/benchmark_billing_work_claim.py)
on [isolated PostgreSQL 18.4](../../engineering/TESTING.md#test-environment-and-server-lifecycle).
The current benchmark prints median and p95 latency for each case, size
and lane. It does not save raw samples or query plans.

```bash
npm run test:api:postgres -- --workers 1 --pytest-args apps/api/tests/benchmark_billing_work_claim.py -s
```

The worker pool uses four connections, no overflow, 2 s pool and lock
timeouts, a 10 s statement timeout and JIT enabled. The benchmark times
the full `claim_work()` call through commit or empty return, without task
execution or HTTP.

Use 100, 1,000 and 5,000 subscriptions. The five cases at each size are
15 ready reconciliations, many ready, blocked or filtered leaders with
ready work behind them, future-only work and all eligible work busy.
Start two urgent callers and one normal caller together in independent
sessions. Run one warm-up and 20 measured waves per case, restoring the
initial queue state between waves.

### Reproduce the before/after query plans

Run the same command at DEV-1076(`8ba0a5b9`) for the baseline selector
and at DEV-1076(`545fdb35`) for the optimized selector. Only the query
differs between these revisions. Both use the same diagnostic benchmark,
which saves raw samples (`waves.jsonl`), per-case summaries (`summary.json`)
and `EXPLAIN (ANALYZE, BUFFERS, SETTINGS)` plans for both lanes under
`.harness/dev1076/<timestamp>/`. It collects plans separately from timing.

Compare median, p95, timeouts, correct claims, empty results and claims
per second. Compare scan loops, buffers and JIT cost in the plans.
Keep relaxed-timeout and JIT-off diagnostics separate from the timed runs.
Run the PostgreSQL regressions on the base to characterize the selection
and ownership rules before changing the query.

## Step 2 — Reduce repeated work in the locking query

Keep a single ordered `LIMIT 1 FOR UPDATE SKIP LOCKED` selection in
[`billing_work.claimable`](../../../apps/api/app/infrastructure/queries/billing_work.py).
Split the source predicates by lane to use one paid allowance lookup per
statement. Normal work must be due and outside the urgent lane. Only paid
reconciliation can run early. Evaluate the early retry interval on the same
subscription used to qualify its latest paid allowance. Due paid work qualifies
independently of that interval. Retain the latest cycle and null-end behavior.

Use indexed UUID equality for the PostgreSQL paid subscription lookup.
Cast only canonical lowercase UUID text inside `CASE` so mixed or
noncanonical references retain their original matching behavior. Retain the
text comparison on SQLite. Use the existing indexes and JIT settings.

Preserve the scope and resolved-purchase filters, activation waits, and
ordering by Widget status, due time and work item ID. Consider the full
eligible set when skipping locked rows. Keep the due-only selection for
local and delivery work. Leave lease, generation and commit handling in
[`work.claim_work`](../../../apps/api/app/domains/billing/work.py).

## Acceptance and verification

1. Both source lanes return correct results across all 15 benchmark cases
   at the original limits, with zero timeouts. For future-only and all-busy
   work, every call returns empty and p95 is below the local worker's
   one-second idle pause for each lane and size. This threshold applies to
   the local benchmark.
2. Before/after timings and plans show less selection work at 1,000 and
   5,000 subscriptions without a material regression at 100.
3. PostgreSQL regressions verify account and contour isolation, resolved
   purchases, due times, promotion by trust and paid allowance, Widget order
   and waits, and selection past blocked or filtered rows.
4. Independent workers cannot claim the same work during a live lease.
   Verify eligibility after release or expiry, rejection of stale results
   and preservation of newer signals during processing.
5. Verify local expiry and recipient-scoped delivery through the worker.
   Task selection makes no LBX call. The worker starts external processing
   only after a successful claim commit.

Run the [PostgreSQL claim regressions](../../../apps/api/tests/test_billing_work_claim_postgres.py),
affected worker suites and the [repository check](../../engineering/TESTING.md)
with `npm run check` as supported by the local environment.
Assert selected item IDs and verify committed state from independent sessions
in the ownership and worker tests.
See the [QA report for DEV-1076](https://linear.app/paveldik/issue/DEV-1076/uskorit-vybor-zadach-billinga-v-postgresql-i-ustranit-tajmauty#comment-541e45bb)
for tested revisions, results and limits.

# Give a coding agent the product integration task

Supply the application's source, the assignment below, the
[shared guide](external-backend-integration.md) and the [checklist](acceptance-checklist.md).
Include the [HTTP contract](../contracts/product-backend-api/README.md),
[OpenAPI](../generated/openapi.json), [schemas and examples](../contracts/portal-kernel-paid/README.md)
and [Manifest V1](../contracts/kernel-capability-manifest/v1/README.md) for
the deployed revision. Replace links to unpublished or inaccessible files
with readable copies. The worked examples are optional.

## Assignment to copy

> Integrate the supplied application with Payment Portal in the
> agreed test environment. Follow the product repository's instructions and
> [the integration guide](https://github.com/gushinets/payments-portal/blob/main/docs/integrations/external-backend-integration.md).
> Use the [backend API](https://github.com/gushinets/payments-portal/blob/main/docs/contracts/product-backend-api/README.md)
> and [versioned schemas](https://github.com/gushinets/payments-portal/tree/main/docs/contracts/portal-kernel-paid)
> as wire authority. Keep execution and settlement in the application.
> Use HTTP directly in any language. For the Python pilot, use the agreed
> SDK release for sign-in and session checks only if it is available and
> compatible. Otherwise continue with HTTP without waiting for the package.
> Do not build an SDK or a new service in the product. Keep conversion to
> atoms and production rollout out of scope.
>
> **Collect the inputs.** Ask the Portal team for the environment and deployed
> revision, `consumer_id`, `technical_source_id`, `tenant_id`, `region`,
> `consumer_policy_revision`, allowed products, permissions in each direction,
> API origin, localized authorization URL, backend origin and fixed HTTPS callback.
> Request directional secret references via the approved channel. Obtain test
> accounts including a control, the supported test offer, card link, authorized
> operator, launch destination and deployment status, and the owner of confirmed
> payment evidence. Keep credentials out of the conversation and repository.
>
> Ask the product team which entry mode to enable, how guests resume and claim
> work, what trial and feature limits apply, which operations consume units,
> what result constitutes success and how long recovery must work. Confirm the
> product ID, metric, unit, package size if applicable, prices and durations
> with owners. Record decisions still open, responsible owners and the checks
> they block. Continue independent login and discovery work.
>
> **Map the code before changing it.** Trace a new request, a replay and a
> worker restart. Follow configuration loading, proxy and log filtering,
> HTTP clients, authorization, session and owner checks, guest state, UI
> entry, callback, history and retries. Find the job admission transaction,
> storage constraints, result publication, cancellation, recovery, cleanup
> and telemetry. Produce a file-by-file map with caller, current behavior,
> proposed change, transaction owner and test for each path. Agree the module
> boundary, retry and revocation responsibilities and tests with both teams
> before merging.
>
> **Implement in this order.**
>
> 1. Run existing checks. Characterize owner isolation and accepted work.
>    Reproduce retry gaps, especially a lost response after commit, before
>    fixing them.
> 2. Fit `integrations/anytoolai` to the existing package. Add validated
>    settings, the chosen server client and error mapping. Register the new
>    consumer for exchange and introspection only. When replacing legacy
>    Kernel discovery with the first registry, include `platform-kernel` and
>    its full intended product scope in that update. Preserve existing
>    entries. Keep the new product scope empty until its manifest is ready.
>    Connect both entry modes to one server setting. Bind a one-use S256
>    attempt to the originating session, exchange through the fixed callback
>    and introspect on every protected request. For a valid V2 response
>    matching the consumer and scoped owner, commit the highest observed
>    `consumer_policy_revision` before checking expiry or running a handler.
>    Return `401` if the session expired in transit. Return a verified owner
>    only for a live session. Handle logout, account switches and late responses.
> 3. Serve a complete authenticated Manifest V1. Enable the agreed products
>    at a higher policy revision and check existing and new catalog entries.
>    Deploy and test the authenticated V1 `access:invalidate` receiver,
>    including durable commit before `204` and failure without acknowledgment.
>    Only then enable `access-snapshot:read` with a higher policy revision.
>    Inspect and retry any parked deliveries after repair. Under lock, validate
>    V3 against both floors and commit the revision and content digest before
>    deciding access, even for empty grants or a session that expired during
>    the fetch. Recheck both floors and expiry under the admission lock.
>    Preserve accepted work and private history. Block new starts when
>    verification fails.
> 4. For both grant-only and metered execution, persist the owner-bound
>    request, target and idempotency key before sending. Block the send if
>    persistence fails. Look up the owner's key before fetching a snapshot.
>    After committing the snapshot, recheck the live session, owner, key and
>    request fingerprint under the admission lock before creating work or
>    returning a grant denial. Reuse a matching job or result without another
>    reservation or debit. Return `409` for changed input or target under the
>    same key. Drop the response after acceptance, reload
>    and retry as the same owner with the saved request and key. Verify
>    one job and one result on each start path, including history.
> 5. For metered packages only, commit reservation with job acceptance.
>    Commit publication, debit and any final exhaustion event together.
>    Release only after a proven terminal outcome that prevents late
>    publication. Settle the original allowance on retry and serve read-only
>    usage. Keep dispatch disabled until Portal installs
>    `allowance-exhaustion:write` at a higher `consumer_policy_revision`
>    across all API and worker processes. Enable dispatch and verify M28.
>    Retry identical events on transient failures with bounded backoff.
>    Accept only `204` as acknowledgment and park permanent failures.
>    After repairing a missing permission that caused `403`, have an authorized
>    operator explicitly requeue parked events with their original payloads
>    and timestamps. Verify receipt without another debit.
> 6. Capture the original entry variant before any redirect. Agree event
>    definitions and match verified test buyers to Portal reconciliation with
>    the evidence owner. Exercise the approved test purchase in both modes,
>    then check cabinet launch when deployed. Record blocked prerequisites
>    separately. Keep product-specific settings, routes, migrations, commands
>    and exceptions in a tracked product document linked from `AGENTS.md`.
> 7. Run the product suites and the applicable
>    [acceptance checklist](https://github.com/gushinets/payments-portal/blob/main/docs/integrations/acceptance-checklist.md).
>    Return changed files, revisions, exact safe commands and outcomes,
>    sanitized evidence, blocked tests and unresolved decisions. Include
>    the client and version used, time per stage, repeated code and gaps in
>    the guide. Flag steps that required help or another repository's source.
>    Never use another product's test results as acceptance evidence.

## Link from the application's AGENTS.md

Add the following navigation and link the actual tracked local document
beside it. Verify the destination is tracked before adding the link.
Keep deployment values and ignored paths out of both documents.

```markdown
For Payment Portal work, follow the
[integration guide](https://github.com/gushinets/payments-portal/blob/main/docs/integrations/external-backend-integration.md)
and [agent assignment](https://github.com/gushinets/payments-portal/blob/main/docs/integrations/agent-instructions.md).
Record results with the
[acceptance checklist](https://github.com/gushinets/payments-portal/blob/main/docs/integrations/acceptance-checklist.md).
```

## Worked examples

For sign-in, choose either the [HTTP protocol and replay data](../contracts/product-backend-api/README.md#identity-and-complete-authaccess-example)
or the [Python SDK and its offline example](../../sdk/python/README.md).
Exercise both the post-exchange verification and a dependency outage before
wiring protected application handlers.

Confirm these proposed test identifiers with each owner before registration.
Neither example selects a production tariff or decides which actions cost a unit.

| Pilot | Consumer and technical source | Product | Metric | Unit |
| --- | --- | --- | --- | --- |
| [Scope Creep Guard](https://linear.app/paveldik/issue/DEV-1058) | `scope-creep-guard` | `scope_creep_guard` | `scope_creep_guard.checks` | `check` |
| [FitCheck](https://linear.app/paveldik/issue/DEV-1020) | `fitcheck` | `fitcheck` | `fitcheck.analyses` | `analysis` |

### Scope Creep Guard

For the [first SDK integration](https://linear.app/paveldik/issue/DEV-1078),
replace the [sign-in client](external-backend-integration.md#choose-the-sign-in-client)
behind Scope's existing `PortalPort` interface. Compare the verified owner's
access to existing projects before and after the change. Complete this
verification before starting the [authorization rework](https://linear.app/paveldik/issue/DEV-1057)
or the FitCheck SDK integration.

Start in [the service tree](https://github.com/gushinets/ScopeCreepGuard/tree/e1ea60a5abd7228f639e1557f376fc719cca6cd6/backend/src/scope_guard/services).
Trace one project from the client's request through a reply, Change Order
and PDF. Map analysis, regeneration, translation, cost recalculation and
agreement preparation individually. For each, record the owner, operation
key, durable result and the team's paid or free decision.
[DEV-1059](https://linear.app/paveldik/issue/DEV-1059) covers replay safety
and locating reservation, debit and release points. The product team still
chooses the billable actions.

1. In [`LlmOperations.admit`](https://github.com/gushinets/ScopeCreepGuard/blob/e1ea60a5abd7228f639e1557f376fc719cca6cd6/backend/src/scope_guard/services/llm/operations.py#L42),
   locate the command and request hash, replay lookup and locked recheck.
   If a check is chosen for the test, reserve with acceptance of that operation.
   Retry the same command after publication advances the draft revision.
   Expect the existing operation with no second reservation.
2. Follow [`process_one`, `publish_check` and `publish_document`](https://github.com/gushinets/ScopeCreepGuard/blob/e1ea60a5abd7228f639e1557f376fc719cca6cd6/backend/src/scope_guard/services/llm/worker.py)
   to the commits that expose the result. Attach settlement to the selected
   publication and inspect every failure path. A retry of an internal model
   stage must not make another charge. Verify a late worker cannot publish
   after release.
3. Inspect [`MetricsService.reconcile`](https://github.com/gushinets/ScopeCreepGuard/blob/e1ea60a5abd7228f639e1557f376fc719cca6cd6/backend/src/scope_guard/services/marketing/service.py#L19)
   for attribution. Preserve the first visit through recalculation and link
   it to the verified test buyer. Count payment only after Portal confirms
   the purchase, independently of Change Order finalization.

### FitCheck

Continue [DEV-1019](https://linear.app/paveldik/issue/DEV-1019) independently.
For the [second SDK integration](https://linear.app/paveldik/issue/DEV-1079),
try the version used by Scope with only FitCheck's source and the supplied
materials. Record missing instructions before consulting another product's code.

1. Reuse `FITCHECK_GUEST_ENABLED` from [configuration](https://github.com/gushinets/fitcheck/blob/3d6a590b2238e75bdbbf3b4598aec8e276bf1d11/backend/src/fitcheck_backend/config.py#L45)
   for UI and API. Test a visitor's own demo, claim and profile, then disable
   guests and retry with the old cookie. Check another owner cannot claim
   or read the demo.
2. Compare [`resumeAnalysis` and `reanalyze`](https://github.com/gushinets/fitcheck/blob/3d6a590b2238e75bdbbf3b4598aec8e276bf1d11/lib/web/server.ts#L216-L237).
   At this revision, resume can reuse a saved key and body. Reanalysis creates
   a fresh key at send time and saves a receipt only after the response.
   Under [DEV-1021](https://linear.app/paveldik/issue/DEV-1021), drop that
   response after acceptance. Persist the original owner, operation kind,
   analysis reference, request and key before sending. Resume against the
   same endpoint and prove one job and one result. Repeat the test for the
   initial analysis and verify that an intentional new analysis uses a new key.
3. Follow [`JobAdmission._start`](https://github.com/gushinets/fitcheck/blob/3d6a590b2238e75bdbbf3b4598aec8e276bf1d11/backend/src/fitcheck_backend/jobs/admission.py#L49)
   through owner locking, request hash lookup and job insertion. Inspect
   [`reserve_job` and `settle_job`](https://github.com/gushinets/fitcheck/blob/3d6a590b2238e75bdbbf3b4598aec8e276bf1d11/backend/src/fitcheck_backend/storage/quota_repository.py)
   and their callers. If analysis is chosen, bind purchased use to the job
   and original allowance through durable result publication. Keep the daily
   quota and model limits separate. Decide how reanalysis is charged.
4. Exercise [`cleanup`](https://github.com/gushinets/fitcheck/blob/3d6a590b2238e75bdbbf3b4598aec8e276bf1d11/backend/src/fitcheck_backend/operations/retention.py#L10)
   across the retention boundary. Verify pruning finished jobs cannot erase
   spend, break required replay or let an old request spend twice.

## Read the Prompt Optimizer example

Use [login and paid execution](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/docs/portal-auth.md)
and [DEV-960 evidence](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/docs/dev-960-acceptance.md)
for context. Trace these transfer points in `backend/app/services/`.

| Source | What to check in your application |
| --- | --- |
| [`portal_auth.py`](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/portal_auth.py#L287) | `require_portal_identity` and its dependency verify the current owner before protected work. |
| [`portal_capabilities.py`](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/portal_capabilities.py#L14) | `capability_manifest` separates product and metric identity from commercial quantity. |
| [`portal_access.py`](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/portal_access.py#L221) | `PortalAccessService.admit` and `invalidate` serialize decisions with durable revision checks. |
| [`paid_improvements.py`](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/paid_improvements.py#L121) | `PaidImprovementService.start` checks replay around admission. `_transition` settles a pending operation once. |
| [`portal_usage.py`](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/portal_usage.py#L26) | `read_usage` isolates owner counters and handles unobserved IDs. |
| [`allowance_exhaustions.py`](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/allowance_exhaustions.py#L22) | `enqueue_exhaustion` joins the result transaction. `ExhaustionDispatcher.deliver_one` retries the saved event outside it. |

The Chrome relay, Redis sessions, worker design, UI and tested offer belong
to Prompt Optimizer. Use the application's own equivalents and capture
[fresh pilot evidence](acceptance-checklist.md#pilot-report).

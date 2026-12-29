# DEV-1022 FitCheck onboarding

Issue: [DEV-1022](https://linear.app/paveldik/issue/DEV-1022).
Status: local login verified, shared acceptance blocked.

## Scope

Verify local login with isolated Portal and FitCheck worktrees and an onboarding
matrix. Do not change runtime code or configure the test deployment in this phase.
The [matrix](../../integrations/fitcheck-onboarding-matrix.md) records baseline
revisions, ownership, parameter mappings, missing decisions and acceptance gates.

## Preparation

- [x] Fetch main and create matching worktrees without changing existing checkouts.
- [x] Inspect DEV-1022, DEV-1019 through DEV-1025, DEV-964 and DEV-961.
- [x] Trace existing FitCheck V2 login and Portal registry/callback contracts.
- [x] Distinguish existing source support from missing reverse/paid endpoints.
- [x] Record shared settings, directional credentials, same-origin ingress and stages.
- [x] Record baseline checks; validate the documentation handoff.

## Delivery checklist

- [ ] Confirm proposed identifiers, environment and private secret references.
- [x] Preserve fixture catalog and register login-only FitCheck locally.
- [x] Run real local login and cross-consumer/replay negative acceptance.
- [ ] Consume DEV-1020 manifest and enable sole product ownership at higher P.
- [ ] Verify DEV-1023 durable receiver before enabling snapshot permission.
- [ ] Verify DEV-1024 usage/exhaustion after replay work and policy installation.
- [x] Record local results and remaining gates against each criterion.

Do not absorb the peer implementation tickets silently. Registration cannot
establish functionality absent from the peer. Keep billing and Kernel ownership
unchanged and leave production enablement and merge approval with humans.


## Implementation sequence

1. Use Portal 5e338f97 (fast-forward from 9cdacad3, DEV-1060 adds controls
   for another consumer) and FitCheck 45e25db8 (current). DEV-1019 is ready
   for acceptance. Its fixture tests and Portal registry tests leave the real
   browser and service path unverified. No application changes planned unless
   a failing regression shows a registration defect.
2. In parallel prepare Portal local configuration and FitCheck migration,
   server settings and website ingress per the matrix. Use one isolated
   Compose project, private network, separate databases, volumes and ports,
   ephemeral synthetic credentials and no paid calls. Record catalog list,
   direct lookups, instance scope and policy history before registration.
   Keep every existing entry and full Kernel scope on first registry cutover.
3. Stage A adds only exchange and introspection to API and workers with
   empty products and the same public callback on web. Use proposed fitcheck
   IDs locally only. Route internal requests to API and callback to website.
   Keep each service direction and FitCheck encryption independent.
   Follow FitCheck start through Portal authorization, callback, V2 exchange
   and immediate introspection. Check second consumer control, verifier,
   replay, expiry, owner, account separation, revocation, outage and redaction.
   Compare catalog again. Track Portal parent storage separately under DEV-1090.
4. Stage B awaits DEV-1020 V1 producer and approval of product and test
   metric/unit. Validate real Portal fetch, version, direction and scope,
   raise policy revision for sole FitCheck ownership and repeat catalog checks.
   Stage C requires DEV-1023 durable invalidation, restart and worker delivery
   before V3 reads, DEV-1021 replay and DEV-1024 accounting plus fleet-wide
   receiver permission before exhaustion. Cabinet launch stays with DEV-1025/964.
5. Run focused and broad checks, independent review and retest. Link Portal
   registration evidence and FitCheck cutover PRs. Neither enables deployment.
   No shared HTTPS target selected. Before rollout obtain matrix inputs,
   authorization and repeat acceptance on recorded deployed revisions.

## Outcome

Passed local Stage A for the tested journeys. See the [criterion results](../../integrations/fitcheck-onboarding-matrix.md#dev-1022-local-results-2026-12-29)
for exact application revisions, fixture boundaries, browser storage failure
and remaining gates. The shared deployment checklist stays open. Operators
must select the HTTPS target before any rollout or private reference exchange.

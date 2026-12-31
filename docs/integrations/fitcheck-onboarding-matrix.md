# DEV-1022 FitCheck onboarding matrix

Local Stage A passed for the journeys below. Shared HTTPS acceptance is blocked.
Issue: [DEV-1022](https://linear.app/paveldik/issue/DEV-1022).

## Initial research baseline and authority

- Portal: `9cdacad37bf6e4fa1418f3d3341895a8bf316d7a` from fetched `origin/main`.
- FitCheck: `45e25db8d5a905cf6a0eab17b6c4a6389e8c19a0` from fetched `origin/main`.
- Both isolated worktrees use branch `codex/dev-1022-integration-research`.
  Existing checkout changes are outside this research.
- Follow [ADR 0005](../architecture/decisions/0005-external-billing-boundary.md),
  the [common backend contract](../contracts/product-backend-api/README.md),
  the [onboarding guide](external-backend-integration.md) and its
  [acceptance checklist](acceptance-checklist.md). This matrix creates no
  contract exception and does not approve production or commercial metering.
- FitCheck source observations below are pinned to
  [its inspected revision](https://github.com/gushinets/fitcheck/tree/45e25db8d5a905cf6a0eab17b6c4a6389e8c19a0).
  Deployed settings, routes and secrets have not been inspected.

Portal owns identity and purchased access ceilings; External Billing owns
financial facts. FitCheck must be the sole execution and usage owner of its
product. It is not a Kernel product or a payment-provider adapter.

## Initial readiness and work ownership

| Area | Observed source state | Owner and next action | Joint acceptance |
| --- | --- | --- | --- |
| Delegated login V2 | FitCheck has a server HTTP client, scoped identity validation, exchange followed by introspection, encrypted credential storage and browser callback | DEV-1019 implementation is present; DEV-1022 supplies the registered environment | Not run against a real Portal |
| Portal registry and callback | Generic support exists; no hardcoded FitCheck registration was found in the inspected tracked configuration | DEV-1022 configures API/worker and web projections together; inspect actual operator configuration first | Pending |
| Capability Manifest V1 | No producer route in FitCheck's registered API routers or exported OpenAPI | [DEV-1020](https://linear.app/paveldik/issue/DEV-1020), currently Planned | Blocked on producer |
| Snapshot V3 and durable invalidation receiver | FitCheck login client exposes exchange/introspection, not paid snapshot retrieval; no reverse invalidation route in inspected API | [DEV-1023](https://linear.app/paveldik/issue/DEV-1023), currently Planned | Blocked; do not enroll as a snapshot recipient |
| Allowance-scoped usage and exhaustion | Existing FitCheck quotas/LLM budgets are not evidence of the Portal allowance contract; no reverse usage route in inspected API | [DEV-1024](https://linear.app/paveldik/issue/DEV-1024), currently Planned; coordinate exact usage/exhaustion endpoint ownership before implementation | Blocked |
| Lost-response replay | Separate work; login alone does not establish paid replay safety | [DEV-1021](https://linear.app/paveldik/issue/DEV-1021), currently Planned | Required before metered acceptance |
| Cabinet launch | Existing Kernel launch path is not a generic FitCheck link | [DEV-1025](https://linear.app/paveldik/issue/DEV-1025) and [DEV-964](https://linear.app/paveldik/issue/DEV-964) | Outside early login registration |

The DEV-1020 module location `integrations/anytoolai` already exists for login.
Extend the established boundary when its owning task is implemented; do not
create a second login client. SDK replacement belongs to DEV-1079 and is not
a prerequisite for the existing HTTP login path.

## Identity and environment decisions

Values marked proposed are not approved deployment values. Unit-test scope
`test/eu` in FitCheck fixtures does not select the Portal deployment scope.

| Parameter | Candidate or requirement | Decision owner | Verification / unresolved input |
| --- | --- | --- | --- |
| `consumer_id` | Proposed `fitcheck` | Portal and FitCheck owners | Confirm against DEV-1020 and actual registry; distinct from every other consumer |
| `technical_source_id` | Proposed `fitcheck` | Same owners | Unique source; resolve to the FitCheck backend |
| `product_id` | Proposed `fitcheck` | Same owners | Exactly one owner; empty scope during login-only stage |
| `tenant_id`, `region` | Candidate `anytoolai` / `ru`, matching the selected Portal instance | Test-environment operator | Inspect actual instance scope; do not infer scope from browser locale |
| Metric and unit | Proposed `fitcheck.analyses` / `analysis` | FitCheck product owner, DEV-1020 | Test vocabulary only; confirm before manifest enablement; no commercial charge rule implied |
| Portal service origin | TBD, HTTPS origin with `/internal/v1/*` routed to API | Portal operator | Record approved test endpoint and deployed SHA |
| Portal authorize URL | TBD, full `/<locale>/backend/authorize` URL | Portal operator | Use an existing supported locale; browser can reach it |
| FitCheck registered origin | TBD, one HTTPS origin for internal routes and website callback | FitCheck operator | Portal's validator requires callback and backend origin equality |
| Fixed callback | `<FitCheck origin>/auth/portal/callback` | FitCheck and Portal operators | Existing website route; exact match in both Portal projections |
| Policy revision P | Inspect stored value first; 1 only for a genuinely new consumer | Portal operator | Increase for products/permissions/source changes; never reset persisted history |
| Two service-key references | TBD in approved secret store, separate per direction | Both operators | Share references privately; no values in docs, issue, fixtures or web build |
| Credential encryption-key reference | Separate FitCheck-only key and key ID | FitCheck operator | Existing setting requires a 32-byte key encoded as 64 hex characters; not a service credential |

No live secret files were read during research. The missing origins, deployed
scope, existing registry/policy values and secret-store references must be
resolved before environment changes. Local loopback tests are supported by the
code but do not satisfy the issue's HTTPS acceptance without an explicit decision.

## Configuration matrix

This maps the [common onboarding parameters](external-backend-integration.md#register-the-service)
to actual FitCheck settings. Reverse receiver names are not implemented;
generic `PORTAL_*` names from another product must not be presented as working
FitCheck configuration.

| Setting / field | Configured on | Direction / purpose | Current state and verification |
| --- | --- | --- | --- |
| `BACKEND_CONSUMERS` | Portal API and worker | Full private registry | Preserve every existing entry, products and permissions; validate uniqueness and installed policy |
| `consumer_id`, `technical_source_id`, `tenant_id`, `region` | Portal registry | Consumer/source/scope identity | Match FitCheck's scope; wrong consumer must not exchange its code |
| `allowed_products`, `permissions`, `consumer_policy_revision` | Portal registry | Product ownership and policy | Enable in stages below; changed digest at the same P or rollback must fail |
| `backend_base_url`, `callback_url` | Portal registry | Reverse service origin and fixed browser destination | Same HTTPS origin, no credentials/query/fragment; callback path is `/auth/portal/callback` |
| `BACKEND_CALLBACKS` | Portal web server | Public `consumer_id` / `callback_url` projection | Match private registry; no keys or extra fields; preserve other callbacks |
| `backend_to_portal_current_secret` | Portal receiver | FitCheck to Portal | Match `FITCHECK_PORTAL_SERVICE_KEY`; server only |
| `backend_to_portal_previous_secret` | Portal receiver | Optional rotation overlap | Portal supports it; FitCheck sender uses its configured current key |
| `portal_to_backend_current_secret`, optional previous slot | Portal sender and FitCheck receiver | Portal to FitCheck | Portal fields exist; FitCheck receiver configuration/authentication remains DEV-1020/1023/1024 work |
| `PAID_ACCESS_CLOCK_SKEW_SECONDS` | Portal API/worker | Introspection clock budget | Required for identity; guide's selected local budget is 5 seconds; confirm deployment budget |
| `FITCHECK_PORTAL_API_URL` | FitCheck API | FitCheck to Portal service origin | Existing client appends `/internal/v1/backend-sessions/{action}`; do not include a path prefix |
| `FITCHECK_PORTAL_AUTHORIZE_URL` | FitCheck API | Browser handoff | Existing client appends consumer/state/PKCE fields to full localized authorize URL |
| `FITCHECK_PORTAL_CONSUMER_ID`, `FITCHECK_PORTAL_TENANT_ID`, `FITCHECK_PORTAL_REGION` | FitCheck API | Identity response validation | All must match registration; partial configuration is rejected |
| `FITCHECK_PORTAL_SERVICE_KEY` | FitCheck API | FitCheck to Portal authentication | Existing server-only secret; do not expose through the website relay |
| `FITCHECK_PORTAL_CREDENTIAL_KEY`, `FITCHECK_PORTAL_CREDENTIAL_KEY_ID` | FitCheck API | Encryption of locally retained delegated credentials | Distinct from directional service keys; migration 0019 before auth cutover |
| `FITCHECK_AUTH_WEB_BASE_URL`, `FITCHECK_ALLOWED_ORIGINS` | FitCheck API | Website origin and browser boundary | Align to registered HTTPS website; auth runtime must be enabled |
| `FITCHECK_BACKEND_URL`, `FITCHECK_WEBSITE_ORIGIN` | FitCheck website server | Existing same-origin cookie relay | Relay forwards browser operations only, not service bearers |
| `FITCHECK_GUEST_ENABLED` | FitCheck API | Independent demo toggle | Test both states; login/guest access does not prove a paid grant |
| Reverse key/permissions, snapshot, usage and exhaustion switches | FitCheck API/worker | Future paid integration | No confirmed setting names at baseline; owning tasks must define and document them |

## Routing and operation matrix

The registered FitCheck origin needs ingress path routing: `/internal/v1/*`
directly to the API, `/auth/portal/callback` to Next.js, and normal website
traffic to Next.js. The existing `/api/backend/v1/*` cookie relay is not the
internal service route: it injects a browser Origin and does not forward the
service Authorization header. Do not solve this by putting service keys in it.
Ingress configuration and TLS must be verified on the selected test host.

| Caller to receiver | Method and path | Credential / permission | Observed readiness and required assertion |
| --- | --- | --- | --- |
| Browser to Portal | `GET /<locale>/backend/authorize` | Portal browser session and PKCE attempt | Existing Portal page; fixed consumer callback, fragment-only code/state |
| FitCheck to Portal | `POST /internal/v1/backend-sessions/exchange` | FitCheck-to-Portal key, `backend-session:exchange` | Both implementations exist; one code/consumer/verifier binding; replay and other-consumer exchange refused |
| FitCheck to Portal | `POST /internal/v1/backend-sessions/introspect` | Same direction, `backend-session:introspect` | Both exist; exact V2 owner/scope/P, parent revocation and outage handling |
| Portal to FitCheck | `GET /internal/v1/capability-manifest` | Reverse key, `manifest:read` on FitCheck receiver | Producer absent; Portal must itself fetch and validate V1 product/metric/unit/version |
| Portal to FitCheck | `POST /internal/v1/access-invalidations` | Reverse key, `access:invalidate` on receiver | Receiver absent; durable revision/eviction before 204, repeated/older event safe, restart tested |
| FitCheck to Portal | `GET /internal/v1/access-snapshots/{user_id}` | FitCheck key, `access-snapshot:read` | Portal exists; FitCheck client/enforcement absent; verified UUID, V3 owner/scope/P/R and deadlines |
| Portal to FitCheck | `GET /internal/v1/usage/{user_id}` | Reverse key, `usage:read` on receiver | Receiver absent; query tenant/region and allowance IDs; immutable tuple, unknown means unobserved, not zero |
| FitCheck to Portal | `POST /internal/v1/allowance-exhaustions` | FitCheck key, `allowance-exhaustion:write` | Portal exists; FitCheck durable event/dispatch absent; exact tuple, duplicate ACK, no automatic financial action |

## Implementation sequence and gates

1. Confirm environment inputs and private secret-store references above.
   Record deployed revisions and catalog/direct lookup baseline. If the Portal
   registry is empty and uses legacy Kernel discovery, the first nonempty
   registry must also include `platform-kernel` with its full current scope.
2. Register FitCheck for login only: exchange/introspect permissions and empty
   `allowed_products` while manifest is absent. Preserve existing registry and
   public callbacks; synchronize API and worker policies. Validate browser login,
   cross-consumer refusal, replay, revocation and dependency outage.
3. After DEV-1020, verify the real HTTPS manifest using Portal's normal client;
   enable `fitcheck` ownership at a higher P. Confirm catalog and direct lookup
   for existing products still work. Do not manufacture a manifest for acceptance.
4. After DEV-1023, verify durable invalidation receipt, failure-before-ACK and
   restart behavior in isolation. Only then add `access-snapshot:read` at a
   higher P and verify actual worker delivery. Registration itself enrolls
   snapshot recipients before their first sale.
5. After replay/allowance work, verify usage and durable exhaustion. Install
   `allowance-exhaustion:write` at a higher P across Portal processes before
   enabling FitCheck dispatch. Paid feature charging remains a product decision.
6. Collect HTTPS environment acceptance against the exact deployed revisions;
   report remaining criteria blocked until their owning tasks are ready.
   Cabinet launch and offer publication have separate ownership and gates.

Use the common checklist for details: C01 catalog preservation; C02 manifest;
C07-C17 credentials/scope/policy; C18-C32 browser and delegated identity;
C33-C46 paid revisions/invalidation; metered-package checks for usage/exhaustion.
Existing mock/unit evidence is not a replacement for joint acceptance.

## Historical evidence before implementation

- Before documentation changes, Portal `python scripts/repo.py docs check`
  passed using the existing local Python environment against this worktree.
- Before changes, FitCheck `tests/auth/test_portal_client.py` passed: 27 tests,
  using the existing backend environment, with dotenv loading and bytecode/cache
  writes disabled. These are HTTP transport fixtures, not a real Portal.
- After documentation changes, Portal documentation checks passed again;
  both worktrees passed `git diff --check`. New document links were checked
  separately, including FitCheck's relative source links.
- Source inventory: FitCheck `integrations/anytoolai/client.py`, `config.py`,
  `api/app.py`, callback route, cookie relay and exported OpenAPI; Portal
  `app/core/backend_consumers.py`, common guide and staged onboarding checklist.
- No production code, generated contracts, settings, database state, credentials,
  Linear comments or PRs changed. Full runtime suites, installation, browser,
  PostgreSQL and real HTTPS acceptance are deferred to implementation; no
  application behavior changed in this research.

## Inputs required before rollout

Portal and FitCheck environment owners must supply the approved HTTPS origins,
deployed scope/revisions, existing private registry and stored policy revision,
and the approved secret-store references. Product owners must confirm proposed
IDs and test metric vocabulary. DEV-1020/1023/1024 owners must establish delivery
and reverse receiver configuration. These gaps block rollout/closure, not this
research or preparation of the early-login implementation.

## DEV-1022 local results, 2026-12-29

Tested application sources at Portal 5e338f9716b65be48b7ec960b79f435dca6f991c
and FitCheck 45e25db8d5a905cf6a0eab17b6c4a6389e8c19a0. The
[local driver](../../scripts/dev1022/README.md) adds disposable configuration
and tests only. No application changes, new credentials for shared use or
operator configuration are required to reproduce this run.

| Ticket criterion | Isolated Docker evidence | Shared HTTPS acceptance |
| --- | --- | --- |
| 1. Identity and ownership | Passed for local login only. Synthetic fitcheck consumer/source in anytoolai/ru, fixed website callback on loopback. Product scope empty. | Blocked on approval of IDs, product, vocabulary, tenant, region and origins. |
| 2. Registry and callbacks | Passed. Started with platform-kernel only. Its full fixture scope, callback and stored revision 1 remained intact. Added fitcheck at 1 on a fresh DB. Neither row enrolled for snapshots. | Blocked on selected instance, catalog baseline and policy history. |
| 3. Credentials and permissions | Passed for login. Separate inbound, reserved outbound and cipher keys. Portal rejected the reverse key as inbound. Reverse delivery, usage and paid calls Blocked. | Blocked on private references, endpoints and DEV-1020/1023/1024. |
| 4. Login and manifest | Passed for V2 login and consumer isolation. Manifest Blocked on DEV-1020. | Blocked on deployment and producer. |
| 5. Evidence and catalog | Passed with simulated Kernel. Complete list and direct responses for brief_decoder and proposal_ai were byte-identical across registration. | Not run against a live catalog. |
| 6. Parameter reconciliation | Passed for implemented settings in the table above. Reverse receiver fields Blocked on peer definitions. | Blocked on operator handoff. |

### Evidence boundaries

- Passed 61 Portal SQLite delegation tests, 61 FitCheck auth tests and three
  local driver tests. These cover fixtures and configuration separately.
- Passed joint.py up with real application images, two migrated PostgreSQL
  databases and local HTTP ingress. The Kernel manifest alone used a fixture.
- Passed journey.cjs --outage in Chromium. Two generated accounts used local
  email verification fixtures. Real sign-in, callback, exchange response shape,
  session cookies, distinct identities, guest-disabled outage denial, recovery,
  parent logout and continued access for the second account passed. The first
  driver read the response after navigation discarded it. Checking the shape
  inside the callback before navigation resolved the test failure.
- Passed probe.py against Portal HTTP. A second consumer successfully exchanged
  its own code. A foreign consumer and wrong verifier failed on the FitCheck
  code before legitimate redemption. V2 scope, owner and immediate introspection,
  foreign introspection refusal, replay and natural expiry passed.
- Failed the general browser storage criterion. Portal retained its parent
  token in local storage (DEV-1090). FitCheck cookie, response and storage
  checks passed. A limited pattern scan of five application and ingress logs
  flagged zero lines. It cannot establish exhaustive absence of secrets.
- Blocked for real manifest, paid V3 reads, invalidation and restart, worker
  delivery, durable replay and metering. Skipped cabinet launch and external
  billing. Guest-enabled Docker variant and full checklist were not run.
  No shared HTTPS deployment has been selected or authorized.

## PR 228 cleanup and browser verification, 2026-12-31

Retested the revised local driver with Portal application code at
`7eda49ba7a1325705c15c9fc3fb99ebca80825a2` and FitCheck application code at
`645f2caa5b0a4938c7a631060f5d3f5a9b8703ac`. These checks supersede the
earlier local journey evidence only. Shared HTTPS acceptance remains blocked.

- Passed 11 Python and five Node driver tests. The original empty marker
  regression failed before the fix. Changed engine IDs were simulated.
- Passed with Docker Desktop. Switching the command context from desktop-linux
  to default blocked cleanup and browser startup. All eight containers and
  both databases remained. This used two context names on one machine.
- Passed a separate disposable project with two volumes. A different run
  label on one volume blocked all cleanup. After removing the test decoy,
  the driver removed the remaining owned volume and marker.
- Passed catalog comparison with simulated Kernel, the Portal HTTP probe
  including natural expiry, and the two-account Chromium journey with API
  pause, recovery and parent logout. Portal parent storage still failed
  the broader browser criterion under DEV-1090.
- Passed normal cleanup. No project containers, networks, named volumes or
  marker remained. See the [driver instructions](../../scripts/dev1022/README.md).

# Connect an independent backend to Payment Portal

Start here to agree ownership and register the service. Give the developer
[the agent assignment](agent-instructions.md) with the product source, then
use the [acceptance checklist](acceptance-checklist.md) for each deployment.
For grant-only execution, skip [Metered packages only](#metered-packages-only).
Keep identity, grant checks, revocation and [request recovery](#recover-a-lost-start-response)
in both paths.

The [common backend API](../contracts/product-backend-api/README.md) defines
the protocol. Use [Portal OpenAPI](../generated/openapi.json) for implemented
Portal routes and errors, the [paid contract bundle](../contracts/portal-kernel-paid/README.md)
for wire versions, and [Manifest V1](../contracts/kernel-capability-manifest/v1/README.md)
for discovery. [ADR 0005](../architecture/decisions/0005-external-billing-boundary.md)
governs billing decisions. Exercise parsers against
[valid](../contracts/portal-kernel-paid/fixtures/backend-valid.json),
[invalid](../contracts/portal-kernel-paid/fixtures/backend-invalid.json) and
[protocol](../contracts/portal-kernel-paid/fixtures/backend-protocol.json)
examples. The older policy digest vectors predate the current
[policy rules](../contracts/product-backend-api/README.md#policy-snapshots-and-durable-backend-enforcement).

## Choose the sign-in client

Every backend can call the [HTTP API](../contracts/product-backend-api/README.md)
directly. Start with the two [session calls](#authenticate-service-calls).
Use the versioned schemas and [portable HTTP sequences](../contracts/product-backend-api/session-examples.json)
to validate responses. Keep the client behind the application's identity interface.

The [Python SDK pilot](../../sdk/python/README.md) provides a local wheel
candidate for Scope Creep Guard and FitCheck. It covers starting
sign-in with PKCE (`begin`), redeeming a code and verifying the resulting
session (`exchange`), and checking it on protected requests (`introspect`).
Use the same pinned release in both pilots once it is available and
compatible. If the release would delay either integration, continue with
HTTP and record the reason in the [pilot report](acceptance-checklist.md#pilot-report).

With either client, the application binds the attempt to the browser,
handles the [fixed callback](#sign-in-through-portal), stores the local
session and persists observed policy revisions. It still serves the
authenticated reverse endpoints, checks paid access and owns execution
and usage. A verified identity alone grants no paid access.

## Agree ownership before the first merge

External Billing supplies financial facts. Portal verifies identity, reconciles
purchases, issues grants and allowances, sets the purchased ceiling and sends
invalidations. Within a contour each product has one configured technical
source and one execution and usage owner. Keep historical purchases with
their original owner.

The product team defines the operation, usable result, unit, guest and trial
rules, feature limits, prices and durations with its owners. The backend
owns execution, results and any spend. Record undecided terms separately.
Start authorization and manifest work while commercial or launch decisions
are pending. Work through this boundary with both pilot teams in parallel
and agree who owns transactions, retries, revocation and tests before their
first integration PRs merge.

Fit these responsibilities under `<application package>/integrations/anytoolai/`
using the application's existing conventions.

| Suggested module | Responsibility |
| --- | --- |
| `settings` | Validate origins, scope, keys, permissions and enabled modes at startup. |
| `client` | Bound HTTP time, validate wire responses and map errors to typed outcomes. |
| `identity` | Own login attempts, exchange and introspection. Return a verified principal. |
| `access` | Validate grants, apply revision checks and handle invalidations. Return a decision or dependency error. |
| `manifest` | Describe the complete product and metric inventory for this deployment. |
| `usage` and `exhaustion`, if metered | Read the existing usage records and deliver committed exhaustion events. |

Keep routes thin and credentials and wire structures inside the adapter.
Call the existing job service with the principal and decision. Reuse its
storage and transaction boundaries for admission and settlement. A second
usage ledger would allow result publication and spend to disagree.

## Register the service

Registration is deployment configuration. Ask the operators for secret-store
references through the approved channel. They resolve the values server-side.
The deployed instance determines tenant and region independently of locale.
The current Portal surface is `ru`.

Record the visible catalog before changing either registry. Keep all existing
entries. **The first nonempty `BACKEND_CONSUMERS` registry replaces legacy
Kernel discovery and product lookup.** If the instance serves Kernel products
through that fallback, register `platform-kernel` with its full intended
`allowed_products` in the same update as the first external consumer.
Follow the [paired cutover procedure](../architecture/deployment.md#paired-compatibility-and-synchronized-cutover)
and [registration rules](../contracts/product-backend-api/README.md#implemented-step-10-settings-and-cutover).
Compare discovery and direct product lookup before and after each change.

| Setting | Configured by | Direction | Visibility | How to verify |
| --- | --- | --- | --- | --- |
| `BACKEND_CONSUMERS` JSON array, `consumer_id` and `technical_source_id` | Portal API and worker operator | Both | Private | Check unique consumer and source IDs, up to 16 entries. The consumer identifies the execution owner. |
| `tenant_id`, `region`, `allowed_products` | Same operator | Both | Private | Match the instance and list only this owner's products. Reject overlapping ownership. |
| `consumer_policy_revision`, `permissions` | Same operator | Product → Portal | Private | Use a positive revision and enable permissions in the order below. |
| `backend_base_url`, `callback_url` | Same operator | Portal → product | Private registry, callback public | Use an HTTPS origin and a fixed callback path on that exact origin. Reject credentials, query and fragment. |
| `backend_to_portal_current_secret`, `backend_to_portal_previous_secret` | Portal receiver and product sender | Product → Portal | Server only | Verify the product's current credential works only for that consumer and direction. |
| `portal_to_backend_current_secret`, `portal_to_backend_previous_secret` | Product receiver and Portal sender | Portal → product | Server only | Verify the product accepts the Portal sender with explicit reverse permissions. Portal sends the current key. |
| `BACKEND_CALLBACKS` JSON array | Portal web operator | Portal web → browser | Public projection | Each entry contains only `consumer_id` and the matching `callback_url`. Verify the selected destination. |
| `PORTAL_API_URL`, `PORTAL_AUTHORIZE_URL`, `PORTAL_CALLBACK_URL` | Product operator | Service calls and browser handoff | Server settings, browser destinations public | Check API origin, localized authorize route and exact registered callback separately. |
| `PORTAL_CONSUMER_ID`, `PORTAL_TENANT_ID`, `PORTAL_REGION` | Product operator | Both | Server configuration | Match the registration against every verified identity and snapshot. |
| `PORTAL_SERVICE_KEY` | Product operator | Product → Portal | Server only | Match Portal's incoming key and test introspection. |
| `PORTAL_BACKEND_SERVICE_KEY`, `PORTAL_BACKEND_PREVIOUS_SERVICE_KEY`, `PORTAL_BACKEND_PERMISSIONS` | Product operator | Portal → product | Server only | Accept current and optional previous keys with `manifest:read`, `access:invalidate` and, for metering, `usage:read`. |
| `PORTAL_PAID_ACCESS_ENABLED` | Product operator | Local | Server setting | Test paid admission disabled and enabled separately from login. |

The `PORTAL_*` names come from [Prompt Optimizer](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/docs/portal-auth.md).
Use equivalent names in your app. Keep the private registry out of web builds.
Configure `PAID_ACCESS_CLOCK_SKEW_SECONDS` on Portal before testing identity.
Without that clock budget, introspection returns `503`.

Use distinct keys across consumers, directions and rotation slots. Rotate one
direction at a time. First deploy the receiver accepting the new current and
old previous key. Switch senders, verify traffic, then retire the previous key.
See the [registry validator](../../apps/api/app/core/backend_consumers.py).

Within a consumer, tenant and region, increase `consumer_policy_revision`
before changing products, permissions or technical source. Changing a key,
callback or backend address alone leaves the policy digest unchanged.
Portal refuses startup on rollback or a changed digest at the same revision.
A stale process can return `503`. Synchronize API and workers and fix the
configuration without resetting stored revisions.

### Enable access in stages

1. Register the new consumer for login with `backend-session:exchange` and
   `backend-session:introspect`. Leave `access-snapshot:read` disabled.
   If the manifest is still under development, use an empty `allowed_products`
   for this consumer. Add its products at a higher policy revision once the
   authenticated manifest is ready.
2. Deploy `POST /internal/v1/access-invalidations` with `access:invalidate`.
   In isolation, send a valid V1 request using the Portal-to-product key.
   Verify that the receiver returns `204` only after commit, that the revision
   survives restart and that storage failure prevents acknowledgment.
3. Only then add `access-snapshot:read` at a higher `consumer_policy_revision`.
   [Installing the policy](../../apps/api/app/infrastructure/queries/backend_policies.py#L28)
   enrolls the consumer for invalidations even before its first sale.
   Verify delivery through the running worker.
4. **Metered packages only.** Keep exhaustion dispatch off while the product
   stores events durably. Add `allowance-exhaustion:write` to the product's
   existing Portal permissions at a higher `consumer_policy_revision`.
   Verify all Portal API and worker processes have installed the new policy
   and are healthy. Then enable dispatch and verify [M28](acceptance-checklist.md#metered-packages-only).
   See [Prompt Optimizer's rollout](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/docs/portal-auth.md#L508-L527).

For invalidations, a missing route (`404`) or denied permission (`403`) parks
delivery as `invalid`. Later revisions do not restart it. After fixing the receiver,
follow the [inspection and retry procedure](../engineering/billing-background-operations.md#any-766-step-7--durable-kernel-invalidations)
for the affected recipient and user. Run `inspect-invalidation`, then
`retry-invalidation` for a parked row on an active recipient and verify
that the worker delivers the pending revision.

## Public free quota (DEV-1089)

The web adapter `getCatalogFreeQuota(productId)` calls only
`GET /api/catalog/free-quota/{product_id}` on Portal. It omits credentials
and uses the generated [Portal contract](../generated/openapi.json).
Each request asks for one public policy, identical for guests and signed-in
visitors. Discovery, commercial detail, LBX, purchase preflight, storage and
personal balances are outside this read. No quotas are prefetched at startup
or when listing products. Document Summary has no public source.

Portal selects the protocol by product ID and uses the validated
`backend_base_url` of its [configured owner](../contracts/product-backend-api/README.md#implemented-step-11-technical-sources-and-history)
in the instance tenant and region. Empty or missing product scopes do not
authorize a read. Only the [four Kernel products](platform-kernel.md#public-guest-quota-dev-1089)
can use the legacy Kernel origin when the registry is absent.
The separate bounded HTTP pool ignores environment proxies and redirects.
Each GET sends no body, query, cookies, credentials, forwarded headers or
visitor identifiers. Portal accepts only a 200 JSON response from that origin
within `CATALOG_SOURCE_TIMEOUT_SECONDS` and `KERNEL_MAX_RESPONSE_BYTES`.

Every success requires `product_id`, `source` (`kernel` or `prompt_tune`),
`provenance`, `state` and `quota`. Label `SIMULATED` results as test data.
`CONFIGURED_SOURCE` describes routing and gives no sales approval.

- `confirmed` carries the source-specific quota object. Counts must be positive
  integers representable exactly as JavaScript safe integers.
- `no_policy` with `quota: null` requires an explicit Kernel null.
- `legacy` with `quota: null` means a valid older PromptTune config omitted
  `free_quota`. The amount is unknown. A fresh read can discover an upgrade.

For `prompt_optimizer`, Portal reads `GET /v1/config` from PromptTune. Both
versions require integer `prompt_input_max_chars`. Only `free_quota.limit_count`
supplies the base grant. The other required fields are `unit: improvement`,
`period: monthly` and `scope: installation`. Renewals follow the installation
day at Moscow midnight, clamped to the last day of shorter months. Exclude
email bonuses. Never fetch `/v1/limits` or infer a balance or renewal date.

All responses use `Cache-Control: no-store`. Errors expose only `detail.code`.
Retry independently with a fresh Portal GET. A failure supplies no amount.

| HTTP | Code | Meaning |
| --- | --- | --- |
| 404 | `free_quota_unsupported` | Unsupported product ID, including `document_summary`. No peer request. |
| 503 | `free_quota_not_configured` | No authorized owner or origin. No peer request. |
| 404 | `free_quota_source_not_found` | The selected owner returned 404. |
| 502 | `free_quota_invalid` | Invalid response, including redirects, wrong product, missing Kernel key, explicit PromptTune null or unsupported terms. |
| 503 | `free_quota_unavailable` | Timeout, pool saturation, network failure, rate limiting or upstream 5xx. |

## Sign in through Portal

1. Bind a fresh one-use `state`, PKCE verifier, expiry and validated local return
   target to this login attempt and initiating browser session. Generate a
   random 43–128 character verifier from `[A-Za-z0-9._~-]`. Derive the challenge
   with S256. Both state and challenge are 43 unpadded base64url characters.
2. Open `/[locale]/backend/authorize` with exactly one each of `consumer_id`,
   `state`, `code_challenge` and `code_challenge_method=S256`. Reject duplicate
   or extra parameters, including redirect overrides. Portal requires a
   verified email. Its [authorization page](../../apps/web/src/features/account/BackendAuthorization.tsx)
   uses its own primary bearer for `POST /api/backend-session-codes` with
   [consumer, challenge and method](../contracts/portal-kernel-paid/schemas/code-request-v2.schema.json).
   The primary bearer stays at Portal.
3. At the fixed callback, capture `#code=…&state=…` and clear the fragment
   immediately, before telemetry or other scripts. Match the live initiating
   attempt and state, reject stale or replayed replies, and consume the attempt
   once. Send the code to your own backend for exchange with the bound verifier.
4. Introspect the token immediately after exchange. Match both responses to
   the configured scope and each other using the [identity rules](../contracts/product-backend-api/README.md#identity-and-complete-authaccess-example).
   Commit the verified revision and check both deadlines before installing
   the session. Keep the token behind an opaque local session handle. Resume only
   the saved local destination. Verify the session again on every protected
   request, including history, retry and balance reads.

## Authenticate service calls

Require verified TLS, exactly one service bearer for the correct direction,
the named permission and matching configured scope. A request can narrow
that authority. Reject browser `Origin`, disable public CORS and return
`Cache-Control: no-store` even on refusals. Keep credentials, authorization
headers, callbacks, fragments, bodies and identifying URLs out of logs and
traces, including at the proxy. Reject unexpected fields, wrong versions
and mismatched responses before adopting any identity or authority.

| Caller and permission | Request | Result and retry rule |
| --- | --- | --- |
| Product → Portal · `backend-session:exchange` | `POST /internal/v1/backend-sessions/exchange` with `code` and `code_verifier` | [V2 exchange](../contracts/portal-kernel-paid/schemas/exchange-response-v2.schema.json) returns scoped identity, consumer, policy revision, opaque `access_token` and `expires_at`. A single-use code lasts at most 60 seconds. Delegation lasts at most 30 minutes and ends by parent expiry. Start a fresh authorization after a lost response. |
| Product → Portal · `backend-session:introspect` | `POST /internal/v1/backend-sessions/introspect` with `access_token` in the body on every protected request | Match [V2 identity](../contracts/portal-kernel-paid/schemas/introspection-response-v2.schema.json) to the expected consumer, tenant, region and canonical user UUID. [Commit the policy revision before checking expiry](#admit-work-and-enforce-revocation). Reauthenticate on definitive user expiry or revocation. Block the request on dependency failure. |
| Portal → product · `manifest:read` | `GET /internal/v1/capability-manifest` with `tenant_id` and `region` | Return a complete [V1 manifest](../contracts/kernel-capability-manifest/v1/manifest.schema.json). Retry transient GET failures within a deadline. An incomplete read blocks new binding and preserves history. |
| Product → Portal · `access-snapshot:read` | `GET /internal/v1/access-snapshots/{user_id}` with verified `tenant_id` and `region` | Retry transient GET failures within a deadline. [Validate and commit](#admit-work-and-enforce-revocation) each valid [V3 snapshot](../contracts/portal-kernel-paid/schemas/snapshot-v3.schema.json) before deciding access, including an empty grant set. Failed validation or storage means unavailable. |
| Portal → product · `access:invalidate` | `POST /internal/v1/access-invalidations` with [V1](../contracts/portal-kernel-paid/schemas/invalidation-v1.schema.json) tenant, region, user and access revision | Commit the revision floor and evict stale authority before `204`. Acknowledge identical or older revisions safely. Return a retryable failure if storage fails. |

Neither identity nor access reads spend units. Only an exact `401` JSON body
of the form `{"detail":{"code":"…"}}` with `backend_delegation_expired` or
`backend_parent_authority_invalid` ends a delegated session. Treat
`backend_session_code_invalid` as a user refusal only at exchange. On
introspection, that code, `service_unauthorized` and unknown or malformed
errors block work with `503` and preserve the session for a fresh check.
Treat service rejection, `403` scope or permission denial, unexpected snapshot
`404`, malformed upstream data and outages as dependency failures for protected
work. Correct malformed requests (`422`) before retry. Respect `Retry-After`
on rate limits (`429`) and whenever supplied. Bound retries on transport and
`5xx` failures for retryable operations. Never replay a code exchange or
fall back to guest access on error.

## Publish capabilities

Return the complete inventory with UTC `generated_at`, unique product IDs,
unique metric keys and valid metric-to-product references. Both the selected
product and its metric must be enabled and the unit must match. Compute
`manifest_version` as `sha256:` plus the lowercase digest of compact UTF-8
JSON with recursively sorted keys and unescaped Unicode. Include only
`schema_version`, `tenant_id`, `region`, `products` sorted by `product_id` and
`usage_metrics` sorted by `metric_key`. Exclude timestamps and the digest itself.
Check the [reference digest](../contracts/kernel-capability-manifest/v1/fixtures/valid-manifest.digest)
against its [fixture](../contracts/kernel-capability-manifest/v1/fixtures/valid-manifest.json).
Portal reads live capabilities for publication and purchase. A disabled
capability prevents a new binding without revoking an existing purchase.

## Admit work and enforce revocation

For each consumer and scoped user, persist two independent lower bounds.
`consumer_policy_revision` (P) governs the consumer's policy.
`access_revision` (R) tracks the user's paid state. A policy change can
leave R unchanged. Invalidation carries only R.

1. Validate the full V2 introspection response, including the format of
   `valid_until`, and match the consumer and scoped owner. Only then commit
   the highest observed P under the admission lock. If the delegation or
   local session expired in transit, return `401` **after the commit**.
   Run no handler, even a history read, until the commit succeeds and the
   session passes the expiry check. Never lower either bound.
   Look up accepted owner-bound work before demanding a new grant.
2. For a new start, fetch V3 outside the job transaction. Validate the response shape,
   consumer, tenant, region, user and introspected P. Reject ambiguous
   grants or inconsistent allowance tuples.
3. Under the same per-owner lock used for invalidation and admission across
   instances, recheck snapshot expiry and both durable floors. Reject a lower
   P or R. At equal P and R require identical grants, grant deadlines and
   complete allowance tuples. Only `refresh_after` and `expires_at` may change.
4. **Commit the valid observation before deciding access.** Persist both
   floors and the snapshot's semantic content or digest under that lock.
   Retain this evidence across cache eviction and restart.
   Invalidate superseded cached authority in the same transaction. Commit
   even for empty grants or a caller whose session expired during the fetch.
   A failed commit blocks admission. A later refusal must never roll back
   the observation.
5. After commit, reacquire the admission lock and recheck the owner and
   session expiry. Require reauthentication for an expired session. For a live,
   verified owner, [check for replay](#recover-a-lost-start-response) before
   accepting new work or returning a grant denial. Only a new start requires
   a valid product grant. Check `valid_until` when set. Metered starts also
   require the applicable `allowance_id`, `product_id`, `metric_key`, `unit` and
   `quantity` together. Before committing job acceptance, recheck owner,
   session, both floors, snapshot and grant deadlines under the admission
   lock after any waits.

Refresh cached data at `refresh_after`. A refresh outage can use previously
validated authority only while all checks still pass, including fresh
introspection and hard `expires_at`. Never extend a deadline.

Evict stale authority on invalidation while retaining the floors. An old
response or a lower observed P cannot authorize new work. Keep accepted
operations and owner-only results recoverable after grant loss. A new
policy, snapshot or login must never reset usage or create a new replay key.

## Recover a lost start response

Apply the [execution retry rules](../contracts/product-backend-api/README.md#errors-retries-and-browser-custody)
to both grant-only and metered work, including starts from history.

1. Before sending, save the operation, target, exact input and stable
   idempotency key together under the verified owner. If saving fails, block
   the send. Keep credentials out of the saved request.
2. After authentication, look up the owner's operation by key before checking
   a new grant. If the key is absent, repeat the lookup under the admission
   lock after the snapshot commit, even if the snapshot has no grants.
   At either lookup, compare the request fingerprint, including the target.
   Return the existing job or result on a match without reserving or debiting
   again. Return `409` for changed input or target.
3. If the reply is lost or the page reloads, verify the same owner and resume
   by receipt or resend the original request to the same endpoint with the
   saved key. Replace pending input with the receipt only once saved. If that
   save fails, retain the accepted response and pending key. Issue a new key
   only for an intentional new operation after resolving the previous outcome.

**Example for [C47–C49](acceptance-checklist.md#common-contract).** A retry
finds no matching key. While it fetches a snapshot, the original request
commits a job at R=7 and its reply is lost. The retry receives an empty
R=8 snapshot. Commit R=8, then repeat the lookup under lock and return the
matching job to its verified owner. R=8 still blocks new starts.
See the [refusal handler](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/app/services/paid_improvements.py#L405-L416)
and [concurrent retry test](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_paid_improvements.py#L930-L961).

## Metered packages only

An allowance is a purchased ceiling. The product owns all mutations below
inside its existing job transactions. Portal has no reserve, debit or release
endpoint. Maintain separate guest, trial, rate-limit and model budgets.

| Product operation | Inputs and successful result | Retry, conflict or failure |
| --- | --- | --- |
| Reserve | Use the verified owner, product, stable operation key, request fingerprint, valid authority and original allowance tuple. Lock the owner's allowance and commit job acceptance with one reservation if capacity is available. | Apply the [common replay checks](#recover-a-lost-start-response) before reserving. Replays never reserve again. Revalidate after waits. Only one distinct operation can reserve the last unit. |
| Confirm usage | Lock the original reservation and operation. In one commit publish the validated owner-readable result, decrement `reserved`, increment `successful_used` and enqueue any final exhaustion event. Multiple model calls may produce one result. | Repeat completion returns the same result with no further changes. Rollback publishes nothing. On ambiguous commit read the saved operation. Settle the original allowance even if a new package has arrived. |
| Release | Require terminal failure or cancellation with durable proof that late publication is impossible. Commit terminal status and release the original reservation once. | Repeating release is harmless. A timeout, lost response or crashed worker leaves uncertain work pending until recovery proves the outcome or prevents late completion. |
| Read balance | For the scoped owner and `allowance_id` return the immutable tuple, counters and UTC `read_at` for an observed bucket. | Read without creating a bucket. Unknown or foreign IDs reveal only ID and `unobserved` status. Storage failure means unavailable. |

Compute `remaining = max(quantity - successful_used, 0)` and
`available = max(quantity - successful_used - reserved, 0)`.
A reservation can make availability zero while one unit remains. Keep
the original operation, receipt and accounting through refresh, cleanup,
day changes and restarts.

### Serve usage to Portal

Portal calls the saved owner with `usage:read` on
`GET /internal/v1/usage/{user_id}`. Require exactly one `tenant_id`, one
`region` and 1–100 distinct canonical UUIDs as repeated `allowance_id`
parameters. Check the [V1 query](../contracts/portal-kernel-paid/schemas/usage-query-v1.schema.json)
and return one [V1 item](../contracts/portal-kernel-paid/schemas/usage-response-v1.schema.json)
per ID in request order. For `observed` items include all five tuple fields,
the four counters and read time. Use `503` when the read cannot be completed.

For the verified buyer's `GET /api/paid-usage`, Portal selects current or
eligible historical allowances. It checks scope, IDs, order, original tuple,
nonnegative counters, arithmetic and `successful_used + reserved <= quantity`.
It rechecks the session and selection after remote I/O. An observed tuple
mismatch makes that item unavailable. A changed revision, wrong response
scope or transport failure can fail the read with `503`. Show unavailable
separately from unobserved and never infer zero spend. Compare the cabinet
with product storage using the same allowance and read time.

### Deliver exhaustion to Portal

When a successful debit first reaches the ceiling, save one immutable
[V1 exhaustion](../contracts/portal-kernel-paid/schemas/exhaustion-v1.schema.json)
event in the same transaction. Include `event_type` of `allowance_exhausted`,
tenant, region, user, the original five-field allowance tuple and UTC
`occurred_at`. Deduplicate by scoped user, allowance and event type.
A reservation, release or repeated completion produces no event.

After commit, a worker calls `POST /internal/v1/allowance-exhaustions` with
`allowance-exhaustion:write`. Only `204` completes delivery. Retry identical
content, including the timestamp, after a lost acknowledgment, transport
error, `429` or `5xx` with bounded backoff across restarts. Park permanent
failures for diagnosis, including `403` for missing permission or foreign
ownership and `409` for an unknown or conflicting issued tuple.

For a `403`, verify the sender, scope and original owner. If the permission
was missing, [repair the policy](#enable-access-in-stages). Installing it
does not resume parked events. Have an authorized product operator explicitly
requeue each affected outbox event with its original payload and timestamp.
Verify `204` without another debit. Portal records a hint for reconciliation.
Duplicate or historical hints leave current rights, spend and finances unchanged.

## Support both entry modes

Derive the UI and server admission rule from one server setting. Record the
original entry variant before any redirect and retain it across retries.

- **Guest first.** Create or resume only the visitor's own guest session.
  Allow the chosen demo, then offer Portal registration or login. On return
  verify the owner before applying the product's explicit claim rules. Require
  proof of that guest session and prevent another claim. Returning signed-in
  users resume their own workspace.
- **Login first.** Send new visitors through Portal registration and email
  verification. Returning visitors can reuse an active Portal session for
  authorization. Resume the intended local view after identity verification.
  With guests disabled, the API rejects new guest work even with an old cookie.

Bind pending requests and receipts to the original owner. On ordinary expiry
hide private data and reauthorize. Recover pending work only for the same
verified owner. During outages preserve pending state privately. On logout,
confirmed parent revocation or account change clear private client state and
invalidate the local session. Ignore late replies from superseded sessions,
including previous login attempts. Leave durable results with the original
owner and require fresh verification to retrieve them.

### Compare the two journeys

Agree these suggested analytics labels and definitions with both teams.
They are local measurement choices outside the Portal wire contract.
Scope all keys by environment and product. Use authorized pseudonyms only.
Keep secrets, direct identifiers, user input and AI content out of analytics.

| Event | Count once when | Identity and deduplication key | Exclude |
| --- | --- | --- | --- |
| First visit | The visitor sees the product. Save the original variant immediately, even for an abandoned visit. | Visitor pseudonym | Reloads, redirects and later variant changes |
| Guest start | The server accepts the first guest operation. | Visitor pseudonym, first accepted operation as evidence | Rejected starts and registered-user counts |
| First result | The first usable result becomes accessible, before or after login. | Visitor journey linked to the verified owner when authorized, first result as evidence | Model calls, partial output, replays and reloads |
| Registration or login handoff | The visitor first initiates the Portal journey. Record registration intent only if observable. | Visitor and first handoff | Automatic retries and a guessed registration |
| Verified sign-in | The product first verifies the delegated identity. | Scoped buyer pseudonym linked to the authorized visitor journey | Callback alone, session refresh and other owners' history |
| First confirmed payment | Portal reconciliation confirms the buyer's first purchase of this product. | Deduplicate stable purchase identity, then count each scoped buyer once | Registration, checkout, cancellation, browser return, grant refresh and repeat reconciliation |

In test, assign a separate buyer alias to each variant and a control. Map
the original visitor to that alias only after verified sign-in. If there is
no approved automatic join, the designated Portal evidence owner matches
the test buyer and product to the reconciled purchase in a restricted
record. Return only the alias, deduplicated purchase reference and confirmed
outcome to the product analyst. Join to the original variant, flag unmatched
cases and check the control stays unpaid. No payment callback is assumed.
Traffic allocation and commercial decisions remain with the product owners.

## Verify a test purchase

Only an authorized operator should link an approved sandbox offer. Follow
[local purchase through paid access](../engineering/ANY-709-billing-runbook.md#local-purchase-through-paid-access)
before startup and [CLI execution and product linking](../engineering/ANY-709-billing-runbook.md#cli-execution-and-product-linking)
for the operator environment and lock.

1. Check the isolated development or test database, test LBX seller, approved
   test payment method, email sink and public verification origin. Set
   `BILLING_WORKER_ENABLED=true` and an explicit supported
   `PAID_ACCESS_CLOCK_SKEW_SECONDS` (1–299 seconds). Verify the running API's
   database target, `/api/health/ready` and `running` at `/api/health/billing`.
   Check the real registered manifest and the approved offer.
2. Use [the mapping CLI](../../apps/api/app/cli/commercial_mappings.py).
   Read `query --product-id` for the current product revision. Run `dry-run`
   with the agreed `--product-id`, `--tariff-id`, `--tariff-service-id`,
   `--period-id`, `--quantity`, `--metric-key`, `--unit` and
   `--allowance-quantity`. The first quantity selects LBX commercial services.
   The second sets the technical ceiling. For a one-time offer also use
   `--offer-kind one_time`, `--product-name` and a positive allowance.
   The current CLI requires technical terms for new external links. For a
   grant-only integration confirm a supported setup with Portal or mark
   purchase blocked. Never invent a quota to pass validation.
3. Review the selected terms. With approval, `publish` the same selection
   with `--expected-previous-revision` equal to the observed product revision
   (zero for no link). Stop on a conflict and recheck the selection.
   Run `query` again and verify the card, unit and quantity before consent.
4. Verify the test buyer's email, make the approved test purchase and wait
   for authoritative reconciliation. Check the purchase and financial facts
   with the operator. Opening or closing checkout, a Widget callback, a
   webhook or payment status alone cannot grant access.
5. Compare the cabinet and authenticated `GET /api/paid-access` with the
   backend's V3 read for the same buyer. Check the confirmed product, grant
   and, if metered, one matching allowance ID, product, metric, unit and
   quantity. Repeat for an unpaid control and expect no such grant. Repeat
   reconciliation and verify stable issuance and one first payment.

For the [LBX 043 one-time profile](../engineering/billing-background-operations.md#one-time-package-checkout-on-lbx-043)
verify the original payment, charge and both balance movements. The package
has no commercial end or periodic refill. Each snapshot still expires.
Reconciliation preserves the issued package ID and quantity. A confirmed
full return blocks new starts and preserves historical usage and results.

## Launch from the cabinet

**External launch is planned.** On 2026-12-21
[Portal DEV-964](https://linear.app/paveldik/issue/DEV-964),
[Scope Creep Guard DEV-1063](https://linear.app/paveldik/issue/DEV-1063)
and [FitCheck DEV-1025](https://linear.app/paveldik/issue/DEV-1025) were
all Planned. [PaidProductAccess](../../apps/web/src/features/billing/PaidProductAccess.tsx)
calls [kernelLaunchUrl](../../apps/web/src/shared/config/kernel-web.ts)
for a granted product. Its four-product allowlist includes `proposal_ai`
and excludes `scope_creep_guard` and `fitcheck`. Keep the existing Kernel
path intact. Mark external launch blocked until the relevant changes are
deployed and verified.

The intended cabinet action opens a trusted HTTPS destination configured
for that product, separate from the authorization callback. Hide the action
without a grant or valid destination. Reject query overrides. Never include
tokens or service keys in the launch URL. Verify the current owner on arrival,
reusing the Portal session for fresh authorization when needed. A previous
user's workspace must never appear. Record the result in the
[acceptance checklist](acceptance-checklist.md#end-to-end).

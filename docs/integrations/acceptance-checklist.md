# Accept an external backend integration

Use the [integration guide](external-backend-integration.md) and
[agent assignment](agent-instructions.md) with one copy of this checklist
per pilot. Run in an isolated test environment. Use aliases for a guest,
two different buyers A and B, and an unpaid control. Use separate browser
profiles except when testing account changes. Record the original variant
before redirecting anyone.

A dash means unrun. Replace it with **Pass**, **Fail**, **Blocked** or
**Skipped** and link actual sanitized evidence in the evidence column.
Explain every blocked or excluded check and link failures to defects.
Duplicate a row for each mode, fault or endpoint tested independently.
Capture status codes, counts and opaque test aliases. Omit headers, bodies,
private URLs, identifiers, payment details, user input and AI output.

## Python SDK release

Record the candidate version, source revision, Python and HTTPX compatibility,
wheel digest and results from the [offline package check](../../sdk/python/README.md).
Before publication, confirm FitCheck's delivery window, supported Python and
dependency versions, and CI install route with Iosif and Nikita. Record the
confirmation or an agreed deferral in [DEV-1077](https://linear.app/paveldik/issue/DEV-1077)
and link that evidence in the release report. FitCheck integration is tracked in
[DEV-1079](https://linear.app/paveldik/issue/DEV-1079). See the
[recorded deferral for v0.1.0](https://linear.app/paveldik/issue/DEV-1077/vypustit-pilotnyj-python-sdk-dlya-vhoda-cherez-payment-portal-i#comment-db52c55a).

Obtain explicit authorization before any GitHub write. The person who publishes
is the release owner. In `gushinets/payments-portal`, tag the reviewed revision
`v0.1.0` and attach `payments_portal_sdk-0.1.0-py3-none-any.whl` to the GitHub
release. Record the publisher and the versioned wheel URL in the release report.

From a fresh environment outside the source checkouts, download the wheel from
the versioned release URL used by consumer CI. Compare its SHA-256 with the
reviewed candidate before installing it with its runtime dependencies. Rerun
the dependency check and isolated example on every supported Python minor.
After publication and verification, hand off the same wheel URL and guide to
DEV-1078.

In the release record, list checks, exclusions and limitations, and record
agent effort, human effort and waiting separately from product adoption.
If the pilot delays a first purchase or reaches 3–4 days, record completed work
and remaining gaps, continue via HTTP, and agree when to resume with Mikhail.
DEV-1057 and DEV-1079 follow DEV-1078. FitCheck's DEV-1019 path remains independent.

## Common contract

Run against the registered service in both directions. Use isolated negative
fixtures for bad policies and keys. Restore the valid setup between cases.
Follow the [staged registration procedure](external-backend-integration.md#enable-access-in-stages).
Run C41 and C44 with isolated fixtures and the Portal sender key before
enabling snapshot reads. Repeat C41 through the worker after raising the
policy revision. Run [request recovery](external-backend-integration.md#recover-a-lost-start-response)
checks C48–C51 for both grant-only and metered execution on each supported
start path, including starts from history.

| ID | Prerequisite | Action or fault | Expected outcome | Evidence to capture | Status | Exclusion or blocker |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | Empty registry with legacy Kernel discovery | Register the pilot and `platform-kernel` with its full intended scope together. Repeat with an existing registry, preserving its entries | Existing products remain visible and resolve directly at each stage. The pilot appears once enabled | Before and after product lists and lookup of an existing product such as `proposal_ai` | — | — |
| C02 | Registered origin and Portal key | Fetch the complete V1 manifest | 200, correct scope, enabled product and linked metric with exact unit | Schema and binding assertions | — | — |
| C03 | Valid manifest | Reorder arrays and advance generation time | Canonical version stays identical | Digest comparison | — | — |
| C04 | Enabled capability | Change unit without updating digest | Portal refuses the new binding | Validation failure | — | — |
| C05 | Manifest fixture | Duplicate a metric or break its product reference | Portal rejects the inventory | Parser case | — | — |
| C06 | Existing purchase | Disable the capability or fail discovery | New binding blocked, purchased history unchanged | Preflight and history | — | — |
| C07 | Each internal route | Send the opposite direction's key | Unauthenticated, no action | 401 and write count | — | — |
| C08 | Scoped service | Omit the required permission | Forbidden, no action | 403 and write count | — | — |
| C09 | Internal route | Send a browser Origin and test preflight | Request refused, no public CORS grant | Status and CORS assertion | — | — |
| C10 | Valid service key | Request a foreign tenant or region | Scope denied without data | 403 | — | — |
| C11 | Internal route | Omit or duplicate the service bearer | Credentials rejected | Authentication result | — | — |
| C12 | Success and refusal fixtures | Inspect response policy and proxy diagnostics | No-store on both, no sensitive log data | Header and redaction assertions | — | — |
| C13 | Private registry | Register an off-origin callback | Configuration rejected without echo | Startup outcome | — | — |
| C14 | Public projection | Add a private field or duplicate consumer | Web configuration rejected safely | Parser outcome | — | — |
| C15 | Installed policy | Change product scope at the same revision | Startup refuses the conflicting policy | Guard test | — | — |
| C16 | New policy installed | Start an older configuration | Rollback refused, stale requests cannot restore authority | Startup and request outcomes | — | — |
| C17 | Key rotation | Switch receiver first, then sender and retire old key | Overlap works only in the intended direction, retired key fails | Authentication sequence | — | — |
| C18 | Unverified email | Attempt authorization | Issuance blocked until verification | Issuance count | — | — |
| C19 | Valid attempt | Override callback or duplicate a query field | No code issued or external redirect | Issuance and navigation counts | — | — |
| C20 | Active login attempt | Return the wrong state | Fragment cleared, no exchange | Exchange count | — | — |
| C21 | Fresh code | Exchange with wrong verifier | Code refused, no delegated session | 401 | — | — |
| C22 | Two registered consumers | Exchange A's code as the other consumer | No cross-consumer delegation | 401 | — | — |
| C23 | One valid code | Race two correct exchanges | One V2 identity, reuse rejected | Success and refusal counts | — | — |
| C24 | Superseded attempt | Deliver the old callback | No session installed or replaced | Session generation | — | — |
| C25 | Valid code | Exchange after 60 seconds | Expired code rejected | Clock and 401 | — | — |
| C26 | Accepted exchange | Drop its response | Fresh authorization, no reuse of the code | Attempt counts | — | — |
| C27 | Portal issuance budget exhausted | Request a code. The tester waits the advertised interval before retrying | API returns 429 with positive `Retry-After` seconds. Portal shows the limit, preserves the parent and PKCE attempt and does not redirect. Continue can re-enable immediately | Record API delay, page state and manual retry outcome separately | — | — |
| C28 | Valid delegated session | Read history twice | Each request introspects and verifies the scoped owner | Call and owner assertions | — | — |
| C29 | Short-lived delegation | Expire it before a protected request | Login required, no guest execution | Refusal and job count | — | — |
| C30 | Live delegation | Revoke the parent at Portal | Next protected call requires login and clears private state | Revocation and session assertions | — | — |
| C31 | Authenticated product | Fail Portal introspection | Dependency unavailable, no new job or guest fallback | Error and job count | — | — |
| C32 | Protected route | Return a service 401 or malformed V2 identity, including an invalid `valid_until` format | Dependency error, no session adopted and no policy floor change | Error mapping and stored floor | — | — |
| C33 | Verified owner at R=7, invalidation withheld | Fetch valid empty V3 at R=8. Repeat with the caller expiring during fetch | Commit floor 8 and evidence of the empty grant set before denying a live caller or returning 401 to an expired caller. Preserve owner history | Stored revision, content or digest and decision order in both runs | — | — |
| C34 | Known valid V3 | Substitute consumer, user or scope | Reject mismatched response as unavailable | Validation result | — | — |
| C35 | Installed V3 | Change grant content at equal policy and access revisions | Reject conflict, retain previous evidence | Stored revision and decision | — | — |
| C36 | No usable cache | Fail the snapshot GET | Bounded failure, no new start | Request count and decision | — | — |
| C37 | Cached snapshot | Cross refresh time, then hard expiry during outage | Refresh attempted, no extension or start after expiry | Clock and attempts | — | — |
| C38 | Admission waiting on a lock | Expire session or grant before unlocking | Recheck after wait, no new job committed | Transaction result | — | — |
| C39 | Two readers for one owner at the same policy, invalidation withheld throughout | Hold a live reader's R=7 grant response. Let the second reader commit empty R=8 as in C33, then release R=7. Restart and present R=7 again. Run both C33 session cases | Both stale reads fail, floor 8 survives and no job starts | Both decisions, stored floor after restart and job count | — | — |
| C40 | Two sessions for one owner at P=2, R=7, no invalidation | Hold the first caller's V3 grant response and keep that session live. Let the second caller's `valid_until` pass while a well-formed, matching V2 introspection response with P=3 is in flight. Release the grant only after the second request completes. Repeat with both sessions live | Backend commits P=3 before returning 401 to the expired caller. In both runs R stays 7, the stale grant starts no job and history stays intact | Both floors, commit and response order, job count and history in each run | — | — |
| C41 | Cached authority and authenticated receiver | Send a newer V1 invalidation, then release a delayed older snapshot | Durable floor raised and stale cache evicted before 204. Older snapshot cannot restore access | Commit and acknowledgment order, admission result | — | — |
| C42 | Committed invalidation | Deliver the same revision twice | 204, no further effect | Floor and delivery count | — | — |
| C43 | Newer revision stored | Deliver an older invalidation | 204, no rollback | Floor comparison | — | — |
| C44 | Pending invalidation | Fail storage before commit | No acknowledgment, retry succeeds after repair | Retry and commit trace | — | — |
| C45 | Both floors advanced | Restart and present old authority | Both floors survive, start refused | Persisted values and decision | — | — |
| C46 | Kernel and a second recipient both pending at R=1 | Hold the second recipient's response. Run the Kernel worker, enqueue R=2 during R=1 delivery, then run Kernel again. Release the held response with 401 or 503 | Kernel R=2 stays pending after the R=1 acknowledgment until its next run, then completes while the other response is blocked. Kernel stays delivered at 2 after release. Only the second recipient parks on 401 or retries on 503 | Per-recipient pending and delivered revisions and work states at each step | — | — |
| C47 | Accepted work | Remove the grant and repeat owner reads | No new admission, prior job or result remains owner-readable, spend unchanged | Read and write counts | — | — |
| C48 | One verified owner and a saved request | Submit identical input and key concurrently through two instances | Both calls resolve to one job and one executor | Job identity and execution count | — | — |
| C49 | Grant-only or metered start, including a retry from history | Drop the reply after acceptance, reload and retry as the same owner using the saved target, input and key | The original job resumes or returns its saved result. Exactly one job and one result exist | Request and key equality assertions, job and result counts | — | — |
| C50 | Accepted operation | Reuse its key with changed input or target | 409 conflict, original job unchanged | Status and job count | — | — |
| C51 | Client cannot persist the owner-bound request and key | Attempt a start | No request sent | Outbound count | — | — |

## End-to-end

Run guest first with A and login first with B. Repeat the purchase and
attribution rows for each with separate purchase references. Run interruption
cases on fresh unpaid accounts. Use the [purchase procedure](external-backend-integration.md#verify-a-test-purchase).
For the external launch rows record **Blocked** while the corresponding
[launch dependencies](external-backend-integration.md#launch-from-the-cabinet)
are unavailable. Exercise the Kernel path independently.

| ID | Prerequisite | Action or fault | Expected outcome | Evidence to capture | Status | Exclusion or blocker |
| --- | --- | --- | --- | --- | --- | --- |
| E01 | New visitor | Leave before login or checkout | First visit and original variant retained, no payment | Anonymous event counts | — | — |
| E02 | Guest first, new visitor | Start a demo and register through Portal | One guest start outside registered counts, verified owner returns to allowed work | Event order and owner check | — | — |
| E03 | Guest first, returning visitor | Resume a guest session | Only that guest's permitted work resumes | Session and result assertions | — | — |
| E04 | Guest first, returning member | Sign in again | Verified owner workspace restored, no forced guest start | Owner and operation counts | — | — |
| E05 | Login first, new visitor | Try work before registration, then verify email and return | No guest start, first result possible after login | Admission and event order | — | — |
| E06 | Login first, returning member | Authorize with a live Portal session | Same owner resumes without re-entering credentials | Navigation and owner assertion | — | — |
| E07 | Live guest cookie | Disable guests and try UI and API starts | Guest start hidden and server refuses the old cookie | UI and API outcomes | — | — |
| E08 | Guests disabled | Enable guests and visit anonymously | UI and API allow only the configured guest flow | Mode and admission | — | — |
| E09 | Claimable guest result | Verify A and prove possession of the guest session | Exactly one authorized claim, result visible to A | Owner transition and result count | — | — |
| E10 | A already claimed the result | Attempt to claim it again as B | No transfer or access for B | Ownership and refusal checks | — | — |
| E11 | Guest and both buyers have private work | Try each other's history and result references | No foreign content or ability to start as another owner | Access matrix | — | — |
| E12 | A signed in on two devices | Create work on one and retrieve on the other | One owner sees the same saved result | Result equality | — | — |
| E13 | A has pending work | Expire delegation and sign back in as A | Same owner recovers the original pending work | Receipt comparison | — | — |
| E14 | A has private history | Log out and navigate back | No private data or usable session | State and access check | — | — |
| E15 | A has pending work | Switch to B | No A history, pending input, balance or replay for B | Session and storage assertions | — | — |
| E16 | Delayed A request | Complete after B signs in | No A data adopted or displayed | Response ordering and UI check | — | — |
| E17 | Each entry variant | Reload and replay the first usable result | One first result, original variant retained before or after login | Deduplicated event sequence | — | — |
| E18 | New Portal handoff | Retry registration or login and verify identity | Handoff distinct from verified sign-in, no attribution to a different owner | Pseudonymous join | — | — |
| E19 | Approved test offer | Compare card and consent with current link | Product and approved terms match | Sanitized card link and revision | — | — |
| E20 | Unpaid buyer | Close checkout before payment | No grant or confirmed payment | Reconciliation and access read | — | — |
| E21 | Unpaid buyer | Cancel payment | No grant or confirmed payment | Reconciliation and access read | — | — |
| E22 | No confirmed financial facts | Return from payment window | No grant or confirmed payment | Event and grant counts | — | — |
| E23 | Verified buyer and approved offer | Pay in sandbox and await reconciliation | Cabinet, paid-access and V3 agree on one product grant for the buyer | Reconciliation and grant comparison | — | — |
| E24 | Unpaid control | Read access after buyer purchase | No buyer grant, package or history | Control comparison | — | — |
| E25 | Confirmed purchase | Reconcile again | No duplicate issuance or first payment | Stable purchase and grant counts | — | — |
| E26 | Evidence owner and variant records | Match both first visits to confirmed payments | One scoped buyer per variant, control excluded, unmatched cases reported | Sanitized join summary | — | — |
| E27 | Granted pilot and active Portal session | Open product from cabinet | Trusted HTTPS destination, same owner's workspace without new credentials or URL secrets | Destination and owner assertion | — | — |
| E28 | Previous product account B | Launch from A's cabinet | Only A's workspace appears | Owner and navigation check | — | — |
| E29 | Expired product session | Launch and complete fresh authorization | Verified buyer returns to intended workspace | Authorization and owner check | — | — |
| E30 | No grant | Inspect cabinet | No launch action | Visibility assertion | — | — |
| E31 | Grant but missing or invalid destination | Inspect cabinet | No broken action | Visibility assertion | — | — |
| E32 | Configured launch | Supply a destination override in query | Trusted destination unchanged | Origin and path assertion | — | — |
| E33 | Granted Kernel product such as `proposal_ai` | Launch from cabinet | Existing Kernel route reaches the correct product | Route and product assertion | — | — |

## Metered packages only

For a grant-only deployment skip this section and record the reason once.
Use the [metering procedure](external-backend-integration.md#metered-packages-only)
with an approved test operation. For the counter sequence use one observed
unit. Compare the product and refreshed cabinet in the order
`successful_used / reserved / remaining / available`. Reset isolated fixtures
between unrelated cases. Keep one allowance throughout M14–M16.

| ID | Prerequisite | Action or fault | Expected outcome | Evidence to capture | Status | Exclusion or blocker |
| --- | --- | --- | --- | --- | --- | --- |
| M01 | Reconciled purchase | Compare accepted terms, paid-access and V3 | One matching allowance ID, product, metric, unit and quantity | Tuple equality | — | — |
| M02 | Existing allowance | Repeat reconciliation and refresh repeatedly | Same ID, counters unchanged, no extra issuance | Identity and counter comparison | — | — |
| M03 | Grant with mismatched metric, unit or allowance | Attempt paid work | No reservation under foreign or ambiguous terms | Decision and reservation count | — | — |
| M04 | One available unit | Race distinct keys on two devices | Exactly one accepted job, one reservation | Concurrent transaction outcomes | — | — |
| M05 | C48 with a package | Check concurrent admission | One reservation for the shared job | Reservation count | — | — |
| M06 | C49 with a package | Complete the recovered job and replay the result | One reservation and one successful debit in total | Reservation and debit counts | — | — |
| M07 | C50 with a package | Compare usage across the conflict | No new reservation or debit | Before and after counters | — | — |
| M08 | C51 with a package | Inspect usage after the blocked send | No reservation or debit | Unchanged counters | — | — |
| M09 | Pending operation | Crash before publication commits | No visible result or debit, recover original reservation safely | Restart and storage observations | — | — |
| M10 | Committed success | Crash before reply and retry after restart | Same durable result and one debit | Result and spend comparison | — | — |
| M11 | Completed operation | Repeat worker completion after multiple model calls | One publication, debit and at most one final event | Commit counts | — | — |
| M12 | Uncertain pending operation | Time out worker and attempt a competing start | Capacity stays reserved while late publication remains possible | Pending state and decision | — | — |
| M13 | Old package with pending work | Issue a new package and finish old work | Only original allowance settled, history readable | Two allowance balances | — | — |
| M14 | One observed unit | Reserve the unit | 0 / 1 / 1 / 0, no exhaustion event | Both balance reads and event count | — | — |
| M15 | M14 reservation | Prove terminal failure and release twice | 0 / 0 / 1 / 1, no event or double release | Both balance reads and event count | — | — |
| M16 | M15 released unit | Reserve again and publish a usable result | 1 / 0 / 0 / 0, exactly one exhaustion event | Both balance reads and outbox count | — | — |
| M17 | Pending job | Commit cancellation and attempt late completion | Release once, no late result, debit or event | Terminal record and counters | — | — |
| M18 | Exhausted owner | Start another job and reopen saved history | New work denied, existing result accessible | Decision and history | — | — |
| M19 | Spent package | Cross midnight, run cleanup and restart | No usage reset or duplicate execution | Replay and balance comparison | — | — |
| M20 | Scoped usage request | Read a mixed ordered batch twice | One item per ID in order, UTC read times, no writes | Order and bucket counts | — | — |
| M21 | Malformed usage query | Repeat scope, duplicate an ID or request outside 1–100 IDs | Invalid request refused without storage mutation | Validation result | — | — |
| M22 | Unknown allowance | Read usage | Only ID and unobserved, no bucket created | Field names and row count | — | — |
| M23 | Another owner's allowance | Read usage as current owner | Indistinguishable from unknown, no counters | Field names | — | — |
| M24 | Usage storage down | Read product and cabinet usage | Unavailable, no fabricated zero | 503 and cabinet state | — | — |
| M25 | Observed allowance | Return a conflicting tuple or impossible counters | Portal withholds untrusted counters | Cabinet status and fields | — | — |
| M26 | In-flight usage request | Change paid revision before response | Retryable failure, no mixed result | 503 and fresh read | — | — |
| M27 | Last debit in progress | Fail event insertion | Result, debit and event roll back together | Transaction assertions | — | — |
| M28 | Committed final event, dispatch disabled | Install `allowance-exhaustion:write` at a higher policy revision across Portal, verify readiness, then enable dispatch | 204 only after durable receipt, one hint, no extra debit | Installed revision, dispatch order and counts | — | — |
| M29 | Portal committed hint | Lose acknowledgment and restart dispatcher | Identical event including timestamp redelivered, one debit and one hint | Payload equality assertion and counts | — | — |
| M30 | Pending event | Inject transport failure, 429 or 5xx | Bounded backoff and identical retry, only 204 completes | Attempt timeline | — | — |
| M31 | Pending event | Return permanent refusal or unexpected 200 | Park for diagnosis without acknowledging or changing spend | Dispatcher state | — | — |
| M32 | Received event | Redeliver after processing | 204, completed work stays complete | Hint state and count | — | — |
| M33 | Replacement allowance active | Deliver a valid historical event | 204, current rights, spend and financial state unchanged | Before and after comparison | — | — |
| M34 | Authorized sender | Change the issued quantity in the event | 409, no hint created | Status and count | — | — |
| M35 | Foreign product owner | Send an exhaustion event | 403, no hint created | Status and count | — | — |
| M36 | Approved one-time package | Refresh after snapshot expiry and reconcile again | New finite authority if still eligible, same package and usage, no periodic refill | Deadlines, ID and counters | — | — |
| M37 | A owns a package | Try to use A's allowance in B's admission test | No access to A's capacity, no change to A's counters | Owner and balance checks | — | — |
| M38 | More than one available unit | Complete one paid operation | Exactly one debit, no exhaustion event | Balance and outbox comparison | — | — |
| M39 | Isolated sender with correct ownership but missing write permission | Trigger 403, repair the policy as in M28, then explicitly requeue the parked event with operator approval | No automatic retry after repair. Identical payload including `occurred_at` receives 204 after requeue, one hint and no extra debit | State transitions, payload equality and counts | — | — |

## Reference assertions

These are source examples. Run the equivalent checks against each pilot and
record its own evidence. The browser spec uses synthetic API responses.

| Portal test | Assertion to reproduce |
| --- | --- |
| [Contract fixtures](../../apps/api/tests/test_any766_contracts.py#L178) | A schema-valid snapshot still requires matching consumer context. |
| [Delegation](../../apps/api/tests/test_kernel_session_delegation_postgres.py#L92) | Concurrent exchange of one code has a single winner. |
| [Issuance limit](../../apps/api/tests/test_kernel_session_delegation.py#L199) | Portal returns a positive retry delay and preserves the parent session. |
| [Introspection](../../apps/api/tests/test_backend_introspection.py#L200) | The identity queue is bounded and recovers after saturation. |
| [Manifest client](../../apps/api/tests/test_kernel_manifest_client.py#L107) | Order and generation time do not change the semantic digest. |
| [Authorization component](../../apps/web/tests/components/BackendAuthorization.test.tsx#L11) | Rate limiting preserves the parent and PKCE request for retry. |
| [Authorization browser spec](../../apps/web/e2e/any766-backend-authorization.spec.ts#L8) | Callback tampering issues no code and the valid fragment excludes the primary bearer. |
| [Snapshot](../../apps/api/tests/test_access_snapshot_postgres.py#L194) | Consumer filtering precedes deadline checks and policy can change without raising the paid revision. |
| [Invalidation recipients](../../apps/api/tests/test_access_invalidation_recipients_postgres.py#L93) | An acknowledgment cannot clear another recipient or a later revision. |
| [Parked delivery](../../apps/api/tests/test_access_invalidation_delivery_postgres.py#L193) | A later revision cannot clear a parked delivery. Explicit retry requeues it after repair. |
| [Usage client](../../apps/api/tests/test_backend_usage_client.py#L89) | Foreign, incomplete and malformed responses fail validation. |
| [Cabinet usage](../../apps/api/tests/test_paid_usage_postgres.py#L151) | Tuple mismatch withholds counters and outage never supplies invented usage. |
| [Exhaustion receiver](../../apps/api/tests/test_allowance_exhaustion_receiver_postgres.py#L134) | A duplicate after completion cannot revive work or replace the original event. |

| [Prompt Optimizer tests](https://github.com/gushinets/PromptTune/tree/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests) | Assertion to reproduce |
| --- | --- |
| [Identity](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_auth.py#L310) | Each protected request checks revocation and logout invalidates the session. |
| [Callback](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_callback.py#L125) | Bad or expired attempts are rejected without echoing input. |
| [Capabilities](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_capabilities.py#L158) | Failed invalidation commit does not get acknowledged. |
| [Access](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_access.py#L379) | Invalidation racing snapshot fetch prevents stale admission. |
| [Expiry during introspection](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_access.py#L736-L807) | On login and protected requests, the higher policy survives a 401 and blocks a delayed grant. |
| [Concurrent snapshot reads](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_access.py#L862-L900) | A caller that expires during fetch still commits the empty R=8 before an older response arrives. |
| [Paid work](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_paid_improvements.py#L60) | `test_last_unit_shared_across_devices_and_service_instances` admits just one distinct job. |
| [Usage](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_portal_usage.py#L116) | Foreign and unknown IDs look identical. |
| [Exhaustion](https://github.com/gushinets/PromptTune/blob/bca4edbcdc8468c935efc5605af86f3b1f3caa78/backend/tests/test_allowance_exhaustions.py#L127) | `test_lost_ack_and_restart_redeliver_identical_event_without_new_debit` preserves the event and one debit. |

## Pilot report

Copy this report for each product. Attach both entry-mode runs and link the
completed rows above. Leave unrun results and hours blank until measured.

| Report field | Record |
| --- | --- |
| Pilot, ticket, tester and date | |
| Test environment, contour and Portal, product, worker and client revisions | |
| Sign-in client (direct HTTP or SDK version) and reason for the choice | |
| Integration start and first Portal-confirmed test purchase (UTC), elapsed time | |
| Product ID, entry mode, guest rule, test operation and success boundary | |
| Sanitized card link, offer revision, approved test terms and launch destination | |
| Buyer aliases, original variants, control and payment evidence owner | |
| Applicable row IDs and evidence links for each mode | |
| Pass, Fail, Blocked and Skipped counts with reasons and defect links | |
| Product decisions, open questions and owners | |
| Repeated code, guide gaps, steps requiring help or peer source and proposed changes | |

| Stage | Agent hours | Human hours | Waiting hours | Evidence or blocker |
| --- | --- | --- | --- | --- |
| Source mapping and registration | | | | |
| Identity and entry modes | | | | |
| Manifest, access and revocation | | | | |
| Metering, usage and delivery if applicable | | | | |
| Purchase, attribution and launch | | | | |
| Recovery and acceptance | | | | |

Record actual time and sanitized evidence at each milestone. Separate time
waiting for configuration, access or approvals from active work. Calculate
elapsed time from the two timestamps above because work may overlap.
Use [Portal reconciliation](external-backend-integration.md#compare-the-two-journeys)
for the purchase timestamp. Record one-time SDK development and release
effort separately from the time each product spends adopting it.

- [Scope Creep Guard DEV-1066](https://linear.app/paveldik/issue/DEV-1066)
  — create a project, analyze a client request, generate a reply, prepare
  a Change Order and export the PDF. Repeat login and check workspace
  isolation, payment attribution and launch in both modes.
- [FitCheck DEV-1067](https://linear.app/paveldik/issue/DEV-1067)
  — claim the visitor's demo where enabled, open the buyer's profile,
  run an analysis, reopen history and retry reanalysis after losing the
  reply. Check one debit, final failure release, last-unit competition,
  cabinet balance, exhaustion redelivery and retained history.

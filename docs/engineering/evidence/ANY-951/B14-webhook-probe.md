# DEV-951 Step 2 — LBX 043 create_subscription probe

**2026-12-14 result.** LBX 043 sent `create_subscription` with the configured
account token in the `api_key` query parameter and the exact saved agreement
and subscription pair. Missing and wrong credentials were rejected. In the
live run the webhook arrived **3.217 s after Portal committed** the full package.
Keep polling-only pending the decision on the query credential and the value
of the trigger at this cadence.

The review used checkout `187bcfea` (ANY-951 Step 1). The already running
local Portal API lacked the Step 1 `purchase_progress` schema. The runtime's
exact revision was unavailable. The run measured the provider sender contract
and polling baseline independently of the Step 1 cabinet cadence. The
historical comparison used `0fad850b`. Both runs used LBX 043, its official
Widget and YooKassa sandbox Mastercard.

## Documented contract

LBX documents a JSON event named `create_subscription` for subscription
creation. Its example has numeric `parameters.agreement_id` and
`parameters.subscription_id`. The setup screen has a destination URL and a
token field. The published instructions and example leave the transmitted
credential location, header or signature format, delivery identity and
activation-relative timing unspecified.
[Event examples](https://docs.lbxbilling.ru/api/webhooks/list_webhooks/)
· [Webhook setup](https://docs.lbxbilling.ru/api/webhooks/set_webhooks/)

## Historical 043 evidence

The source is the sanitized JSON attachment **Agreement 155 ·
create_subscription, authoritative REST and visible package** on DEV-951,
recorded on 2026-11-29. The purchase was unpaid and waiting at setup
(`state=-2`, `current_blocking=0`, zero balance, payments, charges and Portal
access revision). The temporary LBX rule named only `create_subscription`, with
retry disabled. The attachment records that the saved URL and token matched the
operator's configuration and that cleanup removed the temporary rule, restored
the prior ingress and returned HTTP 404 for the removed public route.
[DEV-951 and attachments](https://linear.app/paveldik/issue/DEV-951/show-the-paid-package-within-30-seconds-of-mastercard-payment-using)

The historical collector recorded one matched `create_subscription` during
69.801 s of observation after Pay. Its agreement/subscription pair matched
both immediate LBX point reads and the pair recorded by Portal's local worker,
which published revision 1 for Proposal AI with 100 generations. This verifies
pair correlation for the sample. The attachment gives the collector's match
verdict and the configuration comparison, with no sender credential transport
or delivery identifier recorded. It supplies no wrong-credential or
missing-credential result for this event. Replay and retry behavior remain
unknown.

The neighboring attachment **Agreement 154 · change_subscription observation
and REST timing** records a capture control that returned HTTP 403 when the
URL query key was missing and HTTP 200 for a synthetic authenticated control.
That run selected `change_subscription` and recorded zero matching deliveries
in 301.932 s. Its controls establish how that capture was tested. They leave
the transport of the LBX token for `create_subscription` unresolved.
[DEV-951 and attachments](https://linear.app/paveldik/issue/DEV-951/show-the-paid-package-within-30-seconds-of-mastercard-payment-using)

### Timing for agreement 155

The attachment puts browser, capture and REST observer timestamps on the same
Windows host clock. All offsets below use the checkout Pay click at
2026-11-29 12:37:48.552 UTC. The historical PostgreSQL commit interval accounts
for the measured container clock offset. Ledger times describe first
observations, with whole-second timestamps at LBX.

| Observation | Seconds from Pay |
| --- | ---: |
| First credit observed | +2.442 |
| Previous independent REST request and response, state omitted in the retained sample | +7.681 to +7.757 |
| Matched `create_subscription` receipt | +22.372 |
| Immediate point read returned HTTP 200 and `state=2`, `current_blocking=0` | +22.684 |
| Second point read confirmed the same state | +24.448 |
| First charge observed | +25.070 |
| Normal worker detected activation | +31.597 to +31.741 |
| Grant and full allowance commit | +33.663 to +34.160 |
| Full package first visible | +50.009 |

The first point read started 1.002 ms after receipt and returned 312.528 ms
after receipt. The saved waiting state has no timestamp. The previous
post-click sample has request and response times with no lifecycle value, and
another independent read timed out. The run establishes that active and
unblocked REST facts were visible on the first event-triggered read. The exact
transition time, delivery at initial subscription creation, repeat delivery at
first activation and delivery reliability remain open. The recorded event
arrived before normal worker detection in this run. The historical visible
result missed the 30.000 s criterion and is outside the candidate acceptance
set.

## Live LBX 043 run

Portal billing owns the evidence. The requester provided the authenticated
043 administrator session and approved one sandbox payment and one temporary
ngrok tunnel. The probe operator used that session for the temporary rule
and the local development Portal for the synthetic buyer. The Portal used
the isolated `portal_dev951` database, LBX 043 seller 21, Proposal AI monthly
100 RUB, and simulated terms for 100 generations. The official Widget opened
the YooKassa checkout. Browser tooling could not act inside the nested frame,
so the same HTTPS checkout URL was opened in a separate browser tab. YooKassa
showed success after one submit. Autopay and email receipt were left unchecked.
[YooKassa sandbox payment documentation](https://yookassa.ru/developers/payment-acceptance/testing-and-going-live/testing)

The only temporary LBX rule selected `create_subscription`, with retry left
off. It pointed to the isolated HTTPS collector with a dedicated random
token. The URL configured in LBX had no query string. The ngrok agent's
local request inspection was off. The probe did not inspect the cloud
Traffic Inspector account settings. The collector had no database or queue
access and kept only sanitized observations in the evidence files.
[ngrok request capture documentation](https://ngrok.com/docs/obs/traffic-inspection/http-requests)

The rule was present before the purchase began at approximately 06:03:04 UTC.
The capture was empty after preparation at 06:03 UTC. The post-payment
matching event carried the numeric pair **agreement 194, subscription 177**.
The Portal database contained that same pair for the fresh held, linked
Proposal AI purchase. Both the independent and event-triggered LBX point
GETs returned the same pair. No second provider delivery appeared through the
final capture sample at 06:14:21.196 UTC.

| Sender contract check | Result |
| --- | --- |
| Actual LBX credential | Exactly one match for the configured token, carried as an opaque `api_key` query value. The same value was configured only for this test rule. |
| Valid provider delivery | Collector accepted the actual event for 194/177. |
| Missing credential | Synthetic well-formed request to the same public route returned HTTP 401. |
| Wrong credential | Synthetic request to the same route with an invalid `api_key` returned HTTP 401. |
| Replay evidence | Exact-byte replay was detectable in a synthetic preflight. The live event had no delivery ID, signed timestamp or signature in the fields checked by the collector, and no actual retry was seen. The shared token authenticates possession of the configured secret. It supplies no per-message freshness proof. |

### Timing and classification

Times are UTC. The browser action bracket for the one Pay click was
06:11:02.784–06:11:03.073. Relative ranges include that 289 ms bracket. The
observer read LBX about every four seconds and made a separate immediate read
after it saw the matched delivery in the collector. The exact provider
transition is bounded by the waiting and active REST samples. The receiver
and REST observer use the same host time. The worker and PostgreSQL
timestamps come from the local stack.

| Observation | UTC time | Seconds from Pay |
| --- | --- | ---: |
| Last waiting REST request and response, `state=-2`, `current_blocking=0` | 06:11:41.959509–06:11:42.055503 | +38.887–39.272 |
| First active/unblocked REST request and response | 06:11:46.094127–06:11:46.190824 | +43.021–43.407 |
| Scheduled Portal reconciliation recorded active and allowed | 06:11:47.551489 | +44.478–44.767 |
| Portal committed access revision 1 and the allowance | 06:11:48.762497 | +45.689–45.978 |
| Authenticated `create_subscription` receipt | 06:11:51.979388 | +48.906–49.195 |
| Event-triggered REST request and active/unblocked response | 06:11:51.994946–06:11:52.473371 | +48.922–49.689 |

**Late.** The delivery followed the first independent active response by
5.789 s, the first active Portal reconciliation observation by 4.428 s,
and the Portal commit by 3.217 s. The event-triggered GET was sent 16 ms
after receipt and returned 494 ms after receipt. This single run showed no
delivery at initial preparation and one delivery after payment and activation.
The 2026-11-29 sample showed a potentially useful delivery on the same stand.
Together they establish both orderings, with insufficient evidence to
estimate their frequency. The 30.000 s live acceptance threshold was already
exceeded before the first active observation. This was a probe run outside
the candidate series.

The temporary rule was removed and the original webhook card remained.
Both the ngrok agent and local collector stopped. The public route then
returned HTTP 404 with `ERR_NGROK_3200` and the local capture and control ports
were closed. The synthetic purchase and payment were retained as evidence. Portal
displayed confirmed access and the expected 100-generation simulated
allowance after the normal worker commit.
[Sanitized receipt and controls](live-receipt-sanitized.json)
· [REST observer](live-rest-sanitized.jsonl)
· [Portal binding and worker observations](live-portal-sanitized.json)

## Step 2 handoff recorded on 2026-12-14

The 043 sender contract and exact-pair correlation are established for this
configuration. Before choosing the Step 3 trigger, verify that ingress,
proxy, application and observability logs redact the query credential.
Require dedicated credentials, verified HTTPS, explicit account binding after
credential validation and Portal-side duplicate/coalescing controls. The live run
proved no acceleration, so retain polling-only while deciding whether the
earlier useful sample warrants an opt-in candidate. Step 4 still owes
receipt-and-queue-commit before `2xx` on its actual receiver and the separate
30.000 s candidate acceptance series. Authoritative LBX REST reads and the
normal committed projection remain the source of confirmed commercial facts.
[Phase 0 B14 handoff](../../../superpowers/phase0/2026-10-14-any-634-lbx-evidence-handoff.md)
· [Polling-only operation](../../billing-background-operations.md#polling-only-operation)

The [Step 4 candidate report](candidate-acceptance.md#b14-real-receiver)
records the subsequent isolated receiver verification and the separate timing
series. Wider enablement requires separate approval.

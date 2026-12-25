# ANY-951 Step 4 candidate acceptance

Portal QA ran the live series on 2026-12-16 (Asia/Ulaanbaatar, UTC+08:00) on
candidate `b29edf3e09c069feb88b3b760aa4abef624addc0` in an isolated local Portal
environment. The LBX 043 operator provided the authenticated admin session and
approved one temporary HTTPS route, one dedicated `create_subscription` rule,
and up to three test payments. Portal QA operated the candidate and recorded
the evidence and rollback. All three successful test payments were within
30.000 seconds. The separate native popup case remains open.

## Live payment series

The buyer saw the purchased product and its full allowance in the active
cabinet viewport without a manual refresh. The start was the checkout Pay
action. Each elapsed bound accounts for the action bracket and the interval
between the last sample without the package and the first visible package.

| Run | Agreement / subscription | Checkout | Expected and visible allowance | Pay to visible |
| --- | --- | --- | --- | --- |
| 1 | 196 / 179 | Brief Decoder, separate tab with actual cabinet return | 300 analyses | 26.740–29.560 s |
| 2 | 197 / 180 | Proposal AI, embedded Widget, same buyer as run 1 | 100 generations | 28.044–28.290 s |
| 3 | 198 / 181 | Proposal AI, embedded Widget, second buyer | 100 generations | 26.657–26.969 s |

| Agreement | Pay action bracket (epoch ms) | Last sample without allowance (epoch ms) | First visible full allowance (epoch ms) |
| --- | --- | ---: | ---: |
| 196 | 1797391967188–1797391967488 | 1797391994228 | 1797391996748 |
| 197 | 1797392273123–1797392273216 | 1797392301260 | 1797392301413 |
| 198 | 1797392522111–1797392522237 | 1797392548894 | 1797392549080 |

Run 1 returned to the cabinet at epoch ms `1797391985724`. The checkout opened
from the official Widget in a separate tab after pointer input in the nested
frame failed. Runs 2 and 3 used keyboard navigation in the embedded checkout
where pointer activation of the card selector had failed. After run 2 the same
buyer still saw all 300 Brief Decoder analyses beside the new 100 Proposal AI
generations. The live captures establish samples before allowance was visible.
They do not establish the first appearance of the pending message for each run.
Controlled browser tests covered that transition, including popup return.

All three agreements were fresh and unpaid before their test payments. The
documented YooKassa sandbox Mastercard was accepted on all three synthetic
agreements. The payment UI had no explicit sandbox banner. LBX independently
showed one 100 RUB payment and one matching subscription debit per agreement.
Ledger timestamps for the debit lacked an offset and credit posting time was
unavailable independently. Neither stage has a comparable elapsed time.

The first Pay attempt for agreement 198 (epoch ms `1797392369454–1797392369550`)
stopped at form validation. LBX showed the agreement still inactive and
blocked. The same checkout was corrected and submitted once successfully.
There were three successful payments and no 30-second misses in the candidate
series. The earlier Step 2 probe exceeded 30 seconds: first active REST at
43.021–43.407 s, projection commit at 45.689–45.978 s, and probe callback at
48.906–49.195 s. That probe used a different receiver and preceded this
candidate. [Step 2 receiver probe](B14-webhook-probe.md)

## B14 real receiver

The candidate receiver started disabled and returned HTTP `404`. The first
attempt to save the test rule lost the LBX session. After login was restored,
only the original rule was present. QA saved one temporary rule targeting
`create_subscription` with retries off. The HTTPS route forwarded only the
receiver endpoint with request capture disabled. An unauthenticated public
request returned `401`.

| Agreement | Pay to first active, unblocked REST sample | Pay to webhook ingress | Pay to paid projection commit | Handler DB commit return before HTTP `204` |
| --- | --- | --- | --- | --- |
| 196 | 19.704–20.004 s | 25.169–25.469 s | 27.742–28.042 s | 4.153 ms |
| 197 | 19.971–20.064 s | 24.262–24.355 s | 27.903–27.996 s | 1.530 ms |
| 198 | 19.900–20.026 s | 23.726–23.852 s | 26.643–26.769 s | 2.692 ms |

A separate REST observer sampled LBX independently of the Portal worker. In
all three runs, the authenticated event matched the selected subscription and
advanced its reconciliation work. The transaction containing the receipt and
queue decision returned successfully before ASGI response start on the same
handler clock. A separate database session read back all three durable
receipts with decision `advanced`.

| Subscription | Handler request ID | Persisted receipt ID |
| --- | --- | --- |
| 179 | `272fe9fbe1954b6f931f49571982d4e0` | `edcd82b6-7b95-4195-879d-3bd9a74174ad` |
| 180 | `f840c16541c849cba453d6174a7d0f9a` | `dae013ad-850c-4adb-ae47-715db23dd612` |
| 181 | `81464b7810a94a3faf07869eaedcc6dc` | `f2927fa2-183e-4656-855d-40a96256be66` |

The trace excerpt below uses the handler's monotonic clock for the first two
timestamps. The separate database observer read the same receipt IDs listed
above. Its sample end times are UTC epoch nanoseconds on the observer clock.

| Subscription | `receipt_db_commit_returned` (monotonic ns) | `asgi_response_start` for HTTP `204` (monotonic ns) | Independent DB sample end (epoch ns) | Persisted queue decision |
| --- | ---: | ---: | ---: | --- |
| 179 | 16474805742696 | 16474809896003 | 1797391993977490561 | `advanced` |
| 180 | 16779607468608 | 16779608998663 | 1797392298344618957 | `advanced` |
| 181 | 17028091605496 | 17028094297184 | 1797392547227561618 | `advanced` |

QA removed the temporary LBX rule, verified that the original rule remained,
closed the tunnel, and verified HTTP `404` at the disabled receiver. To
exercise fallback without waiting through a full interval, QA moved the
existing next-attempt time forward in the isolated database for agreement 198.
The ordinary worker made another authoritative read and the receipt count
stayed at three. B14 passed for this isolated candidate. Wider enablement
requires B14 sign-off and separate rollout approval.

## Controlled checks and remaining gaps

| Check | Result |
| --- | --- |
| Canonical `npm run check` | Blocked by npm `11.11.1` versus required `11.19.1`. The checks below ran separately. |
| Generated schema, docs, architecture, lint, API format, web types | Passed. The four internal Kernel paths and ten reachable schemas match the base commit. |
| API fast | 2,896 passed, 2 skipped. |
| Focused PostgreSQL | 190 passed, covering both trigger orders, duplicate delivery, commit failure without acknowledgement, skipped delivery, paid access and cabinet reads. |
| Web components and boundary checks | 571 component tests and 43 boundary checks passed. Fake-clock cases covered two-second local reads, purchase isolation and bounded fallback. |
| Desktop and mobile browser fixtures | Six initial navigation failures with `ERR_CONNECTION_REFUSED`. After isolating the candidate from an existing Next.js lock, all six scenarios passed, including accessibility assertions. Widget and API data were synthetic. |
| Isolated receiver loopback | Missing or wrong token returned `401` and malformed body returned `400`. An unbound event and exact replay returned `204`, with one ignored receipt and no reconciliation work. Commit return preceded the first success response by 1.697 ms. |
| Diagnostic production web build | Compiled and generated 102 pages. Standalone tracing skipped 27 linked dependency files outside the archive root. |

The live series covered embedded checkout and a separate browser tab with an
actual return. A native separate popup still requires a live run. Repeat with
separate approval for the test route and payment. The live captures also lack
first-visible pending timestamps for every run and a complete source-read
count split between ordinary, Widget, webhook-triggered and observer traffic.
The candidate source comparison confirmed the existing 20 s Widget and 300 s
urgent / 900 s normal reconciliation intervals.

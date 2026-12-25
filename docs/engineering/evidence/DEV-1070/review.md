# DEV-1070 discovery and navigation verification

Reviewed on 23 December 2026 on the uncommitted DEV-1070 working tree.
The [DEV-1068(#221)](https://github.com/gushinets/payments-portal/pull/221)
head matched DEV-1068(`34afb569`), the starting revision with the shared
UI Kit and consent link contrast fix. The digest of sorted SHA-256 lines
for changed and new files under `apps/web` was
`d821b4c6b9481c3f5a911b7e39164d1294a39f4f617bd8d5973223199d6a6d2c`.

## Inputs and scope

Checked the issues, comments and design references in
[DEV-1039](https://linear.app/paveldik/issue/DEV-1039),
[DEV-1041](https://linear.app/paveldik/issue/DEV-1041),
[DEV-1042](https://linear.app/paveldik/issue/DEV-1042) and
[DEV-1070](https://linear.app/paveldik/issue/DEV-1070).
The 19 December archive matched the expected SHA-256
`40603c8179a4c4966a3477a685d9f8dfa3e0e26eace7e5c33282d3943bb954f1`.
Reviewed the change notes, Home C, catalog, About and mockup directory
at both viewport sizes. The 23 December decisions retain six presentations,
the free-runs statement and individual offer admission. Workshop links,
Subscriptions and tool execution remain deferred.

## Incremental checks

The figures below refer to successive revisions. The suites overlap.

| Step | Checks and outcome |
| --- | --- |
| 1. Product destinations | The i18n contract and 106 catalog, transport and purchase component cases passed. The catalog and purchase browser runs passed 72 cases plus six targeted checks for the denial redirect and provisional offer. |
| 2. Home C and catalog | 614 component cases and 132 focused browser cases passed. Type checking, lint, architecture and 46 web boundary checks passed with the locked dependencies. |
| 3. Navigation | 40 component cases, 138 browser cases and four React runtime cases passed. Widths around 520, 860 and 1100px included long translated labels and account emails. |
| 4. Footer and About | 100 focused cases across public routes, locale routing, RU journeys and responsive headers passed. Checked the explicit locale, canonical and alternate URLs, Russian legal links, seller and support details, and catalog actions by keyboard and touch. A guest About visit made no API requests. |

## Real services

Ran `python3.12 local-runtime/run.py status` and
`python3.12 local-runtime/check.py` from the parent workspace. All seven
shared processes stayed up. Kernel and PromptTune service identity checks
passed. A fresh guest Chromium profile visited the shared Portal on port
30074 and followed each RU product link. Both public lists showed six
unique tools in registry order. Five real detail responses reported
`OFFER_INCOMPLETE / lbx_not_configured`. The PromptTune link remained
`/ru/products/prompt_optimizer` without a query or fragment. The real
Document Summary 404 left its localized text, full example and back link
available without a purchase prompt.

## Controlled checks

- Both catalog entry points preserved category totals 6/2/2/1/1. Reload
  restored Prompts. Query and category intersection, clearing, unrelated
  parameters, fragments and unknown categories were checked. Filtering did
  not issue further list or detail reads.
- Mounted tests varied the technical list from zero to seven entries.
  Loading, partial data, failure, explicit retry and empty search results
  remained independent of six public identities.
- Guest and authenticated journeys covered missing products, additional
  source IDs, exact currency and billing periods, saved purchases, and a
  simulated current Document Summary offer. Its provisional key never
  initiated purchase lookup, review or confirmation. A marked Kernel
  catalog miss returned to the localized account with the warning.
- The responsive menu kept a single session owner and language switcher.
  Tests covered keyboard order, menu dismissal, login, recovery, verification,
  cross-tab changes and focus after resizing in both directions.

## Visual review

Local, ignored evidence is under `.harness/dev1070/screens/`. The 52 PNGs
include viewport and full-page captures for RU and EN at 1280×600 and 390×844.
Each set covers home, catalog, combined filters, Brief Decoder, Document
Summary and About. Mobile sets also include the expanded menu. Captures
used reduced motion, dismissed cookie notices and a hidden Next.js dev
indicator. Desktop actions aligned within each row, card actions measured
44px high, and no capture had horizontal page overflow. In this initial pass, compact previews
faded at the bottom. Details display the full example. The mobile category
strip scrolls independently. Public-route axe scans included the cookie
notice and checked for serious and critical findings.

## Verification environment and limitations

The installed working dependencies differed from the lock, including
Next.js 16.4.2 versus 16.4.6. The original build emitted a version warning
and its dependency tree failed validation. Final checks used a disposable
copy under `.harness` with `npm run deps:install`, the existing Python
environment, isolated PostgreSQL 14 and separate local web and API ports.
The original dependency tree and shared service configuration were preserved.

Early iterations exposed a locale-switcher link counted as header navigation,
test selectors that assumed the dialog was still a header descendant, and
lost focus when closing a desktop dialog at mobile width. The final tests
distinguish language links, target the dialog, and verify focus restoration
to the visible trigger. The first full browser attempt lacked the synthetic
authorization callback and was interrupted. The standalone test server
subsequently used the CI callback mapping with a locally intercepted response.

Fontshare was intercepted with local Noto Sans. Rendered-font tests also
exercise blocked delivery. Live Cabinet availability and typography still
need a connected review. No authorized shared account was available.
Authenticated coverage used the isolated stack and controlled fixtures.
An actual denied Kernel launch, live LBX payment, generation, and commercial
Document Summary integration were outside this run. Recheck live offers
and launch destinations with the respective owners before enabling them.

## Final commands

- `npm run typecheck:web` passed. The web gate also passed lint, the
  generated file comparison, architecture checks, the 46 web boundary tests
  (including i18n), 609 component cases and a standalone production build.
- `npm run test:e2e:react-runtime` passed all four cases on port 31072.
- `npm run test:e2e -- --workers=6` passed 308 cases on desktop and mobile
  Chromium against a production build on port 31070 and the isolated API on
  31071. Both projects skipped the opt-in live offer case in
  `catalog-stored-preview.spec.ts`. It requires a human-configured publication
  with a current offer. No such publication was available.
- A supplementary mobile Chromium run simulated an empty list, unknown
  category and missing details. It completed 24 taps and 24 direct reloads
  across both catalog entry points, six products and two session states.
  Each entry issued one list read. No purchase was submitted.
- `npm run check` with the pre-existing Python environment reached
  `api-fast`. It passed 3,257 cases, skipped two and failed six in
  `test_dnspython_email_contracts.py` and `test_observability.py`.
  The installed dnspython 2.8.0 and OpenTelemetry API 1.44.0 differ from
  the locked 2.9.2 and 1.45.2. The DNS case also failed independently
  against the original API tree. The skips require native Windows paths
  and a separate container image fixture.
- Restored the Python environment separately with
  `uv sync --directory apps/api --locked --no-build --offline --python 3.12`
  and a disposable `UV_PROJECT_ENVIRONMENT`. The harness re-executes
  the interpreter at the checkout's `.venv`. Setting PATH alone retained
  stale dependencies. Pointed the temporary checkout's environment link
  to its locked interpreter. All 52 DNS and OpenTelemetry
  cases passed. Both lock files stayed unchanged.
- A separate `npm run test:api:postgres` run exposed a timezone mismatch.
  The temporary cluster inherited Asia/Ulaanbaatar. A reconciliation test
  compared the same instant serialized at +08:00 and +00:00. Reproduced
  with the locked dependencies, then confirmed that the case passed with
  PostgreSQL set to UTC. This change applied only to the temporary cluster.
  Its disposable fixtures used `fsync=off` to speed up database cloning.
  These checks do not measure durability across a host crash.
- The PostgreSQL runner skips the paired HTTP probe when the Kernel tree
  is absent from its checkout. Ran
  `python -m pytest -q apps/api/tests/test_any766_auth_access_http_postgres.py`
  separately with `ANY766_KERNEL_ROOT` pointing to the existing Kernel
  checkout. The two-consumer TCP exchange, introspection and access
  snapshot test passed with disposable databases and temporary listeners.

## Final gate result

The last `npm run check` used both locked dependency sets and the UTC
test cluster. Documentation, generated files, architecture, Python lint
and formatting, install policy, web boundaries, components, web lint,
the fast API suite and the production build completed successfully.
The fast API suite passed 3,263 cases with the two platform skips above.

The outer command exited with signal status 143 during PostgreSQL testing.
The final pytest worker continued to completion. Verified the four original
worker manifests and JUnit files separately with the repository's
`read_manifest`, `partition_modules`, `read_junit`, `check_junit` and
`merge_junit` functions. Each worker recorded exit 0. Their 410, 410, 410
and 409 cases matched the 1,639 collected IDs with no overlap with the
3,265 fast cases. PostgreSQL had 1,638 passes and the one paired Kernel
skip, which passed separately. All collected cases were accounted for.
The top-level command did not return a successful exit status.

The final working copy also passed `npm run docs:check` and `git diff --check`.
Reviewed tracked changes and new files. No API, migration, generated file,
dependency or infrastructure changes are part of DEV-1070.

## Visual follow-up on 23 December 2026

The follow-up used the same December 19 archive and uncommitted DEV-1070
checkout. The SHA-256 of sorted checksum lines for tracked modifications
and untracked web files was
`56b9a0007310beac4dcb08dcc9227cf9785d0eea10d87846fc81bbc456b9d84e`.

Compared the rendered mockups on port 30078 and the Portal on port 30074
with the local original Cabinet Grotesk Black file (SHA-256
`246bee9f56b6e2147b124de2ef867e649174c27c301ecba6c45fb671ffdb69be`),
DM Sans, Noto Sans and DM Mono. External font requests were fulfilled
locally. The gallery in the ignored `.harness/dev1070/after/index.html`
contains 100 verified images. It includes RU and EN at 1280×600 and 390×844,
six product pages, About, both catalog entries, combined filters, empty
results, the mobile menu, the first visit and a synthetic named session.
The discovery comparison used the local API and a guest profile.

| RU measurement in CSS pixels | Reference desktop | Portal desktop | Reference mobile | Portal mobile |
| --- | ---: | ---: | ---: | ---: |
| Header height | 65 | 65 | 65 | 65 |
| Home title height | 118 | 118 | 101 | 101 |
| Home search top | 392 | 392 | 490 | 490 |
| Home first card top | 542 | 542 | 636 | 636 |
| Catalog first card top | 421 | 421 | 444 | 444 |
| First card height | 316 | 316 | 376 | 312 |
| Empty search panel height | 191 | 191 | 215 | 215 |
| About footer top | 2001 | 2001 | 3431 | 3691 |

The title, search and empty panel bounds matched across both languages
and widths after dismissing the cookie notice. All desktop card, preview
and action bounds matched. The three desktop About blocks matched in
size and position. No horizontal page overflow was measured in 50 Portal
states. The first-visit notice ends before search. It stays in the document
flow for discovery, About and known tool pages.

Expected differences include shorter mobile cards without offer data,
the two-workshop introduction, the working catalog actions and footer
destinations, interim details and the existing authentication flow.
Bundle 3 retains higher contrast for secondary text and control outlines.
The mockup variant switcher and deferred links remain absent.

The cross-field query regression failed before the search change and passed
afterwards. Verification used an isolated copy with the locked npm packages
installed offline. All 609 component tests and 46 web boundary tests passed,
including type checking. The production build, ESLint and architecture
checks passed. The focused Playwright run passed 208 cases covering public
accessibility scans, RU journeys, locale and header behavior, catalog
availability, keyboard and legal navigation, and session races. All four
React runtime cases passed. A further 16 checks covered the CSS refinements.
After extracting the example styles to meet the stylesheet size limit,
repeated the production build, lint, architecture check and visual checks
on Home, catalog, About and Brief Decoder. Backend code was unchanged.
The full API and PostgreSQL suites were not repeated for this visual pass.

## Direct markup and stylesheet comparison on 23 December 2026

This pass supersedes the preceding visual measurements. The final digest
of sorted SHA-256 lines for changed and new web files on the same base is
`68644309cbbc94cdae249ffe409a875c2892c91ec1366e8817676dfb9c58ad93`.

Adapted the December 19 structures from `pages.js` and `ui.js` to the
existing React components. Ported the matching rules from `base.css` and
`components.css`, using Bundle 3 variables and scoping the typography
reset to discovery surfaces. The account and locale controls remain single
instances. Portal owns navigation, product IDs, search, commercial data,
session handling and legal links. The example mode labels are static.

Compared 50 Portal states in Chromium with local fonts at 1280×600 and
390×844 in RU and EN. The gallery includes 100 full-page or state images
plus 24 viewport crops. The mockup variant switcher was hidden. Every
measured Portal page fit the viewport horizontally.

- Compared RGB pixels inside the rendered section bounds. All eight
  Home C and catalog intro pairs matched exactly. The 24 desktop example
  blocks across both routes and locales also matched exactly.
- The mobile example blocks all measured 324 by 106.14 CSS pixels. The
  missing demo terms shorten the mobile rows, changing the vertical
  positions and pixel rounding of subsequent examples. The first RU card
  measured 312 pixels against 376 in the reference.
- About has matching desktop step, input/output and collection bounds.
  The extra workshop copy and adapted workflow shift the mobile example
  and collection down by 204 pixels in both languages. The RU footer
  now starts at 3635 pixels on mobile and 2001 pixels on desktop.
- The short detail pages retain the working catalog link and existing
  purchase states. Full examples wrap instead of truncating the prompt.
  At 390 pixels the Prompt Optimizer example is 18 pixels taller in RU
  and 36 pixels taller in EN. The menu omits deferred destinations.
  The opaque sticky header, stronger control borders, search clear
  action, keyboard focus and first-visit notice follow Portal requirements.

The locked isolated build passed `npm run test:boundaries:web` (46 checks),
`npm run lint:web`, `npm run build:web` and 609 component tests.
The focused Chromium run passed 256 tests including shared controls,
font rendering, accessibility, session races, catalog and purchase flows.
All four React runtime tests passed. Another 20 Chromium cases passed after
the icon and preview color adjustments. Rechecked the English example
caption and About heading in Chromium at both widths after the last copy
changes. No API or database suites were repeated for this presentation pass.

## Review follow-up on 25 December 2026

Verified local changes on top of DEV-1070 `e3be2621`. The SHA-256 of the
uncommitted web diff was
`7bc15c4e90e135eadff09fbc2302f8b008d589bc302cb99f95e6b62cc3b58f08`.
Used the existing locked web dependencies and Next.js 16.4.6 in an isolated
copy. The catalog component regression failed before the fix because the
accessible preview omitted the Brief Decoder goal. The revised cards expose
their rendered result once. The browser check also verifies the goal and
deadline in the Chromium accessibility tree on both catalog entry points.

**Criterion 4.** A temporary Chromium profile loaded the existing unpacked
PromptTune extension and clicked its purchase button. The new tab opened
`/ru/products/prompt_optimizer` on the local Portal without a query or fragment.
A mobile guest walkthrough followed all 12 links from Home and Catalog with the
real local API, including the Document Summary 404, and observed no Portal API
writes. The targeted Portal browser suite covers both entry points with guest
and synthetic signed-in sessions. Kernel web tests covered the recovery link
after an injected 403, and Portal browser tests covered the account redirect
after an injected catalog 404. A real paid Kernel denial across both services
remains unverified. The local Kernel products have no enabled paid metrics.

**Criterion 6.** Captured viewport and full-page images for 24 RU/EN states at
1280×600 and 390×844 on the production build. Checked the Home, catalog,
Prompts category, Brief Decoder, Document Summary and About pages. All states
fit horizontally. Browser tests exercised keyboard navigation, visible focus
in forced colors, and touch activation. Axe found no `color-contrast`
violations in the captured states. Separately measured 147 gradient-button,
filter label/count and workshop-label cases that include the conditions axe
could not resolve. The original manual results are invalid. The script
misread fractional CSS `color(srgb … / …)` channels as integer RGB values
and ignored the color alpha. This produced 92 ratios above 21:1. Screenshots and
contrast results are in the local ignored `.harness/dev1070-followup.97rY53/`
directory. The browser used the existing local Cabinet font copy.

The web component suite passed all 612 cases. The 46 web boundary checks,
type checking, lint, the production build, documentation and architecture
checks passed. All 24 targeted Portal Playwright cases and the three targeted
Kernel web denial cases passed.

## Accessibility corrections on 25 December 2026

Rechecked the working changes against DEV-1070 `ceaa6022` with a local
Next.js 16.4.6 production build, local fonts and simulated API responses.
The 24 targeted desktop and mobile Chromium tests passed. The desktop
language list closes on focus exit and Escape. Clicking sign-in below an
expanded mobile language list still opens the dialog. Resizing from 844×390
to 390×844 reveals the selected Prompts filter without moving search focus.

Chromium accessibility snapshots of RU Home, Catalog, Brief Decoder and About
include the clarification warning in the deadline definition. This verifies
the browser's accessible text. Screen reader speech was not tested.

Replaced the invalid manual contrast evidence with 156 RU/EN checks at
1280×600 and 390×844 across Home, the filtered catalog and About. The check
resolved CSS colors to RGBA using canvas, combined alpha with element opacity
and composited against sampled backgrounds with text hidden. The minimum
including gradient button endpoints was 4.70:1. The first inactive RU Home
filter count measured 7.48:1 at 1280×600. On both RU catalog surfaces at
390×844, 70 pixels below the top of the Prompt Optimizer frame, the strongest
text pixel in the first 45 pixels of the task line rose from 2.86:1 to 16.52:1.
These spot checks cover the reported examples only.

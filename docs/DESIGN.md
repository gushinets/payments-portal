# Design System

Status: authoritative entry point
Last updated: 2026-12-28

Bundle 3 is the Portal's single design system. For a DEV-1041 delivery ticket,
use the planned direction below on the affected screens. For maintenance of
unchanged screens, follow the [current baseline](#current-baseline).

## Planned visual direction

### Check for updates before each step

Before drafting any [DEV-1042](https://linear.app/paveldik/issue/DEV-1042)
step or substep, including work for other services, check new attachments,
comments and decisions in [DEV-1039](https://linear.app/paveldik/issue/DEV-1039),
[DEV-1041](https://linear.app/paveldik/issue/DEV-1041), DEV-1042 and the working
ticket. Repeat the check if implementation starts later.

Compare the local ZIP with the latest agreed version. If the checksums differ,
compare the files, change notes, UI Kit and affected desktop and mobile screens.
Repacking alone changes no requirements. Check decisions even if the ZIP matches.
On mobile, check that the first workshop card and the selected offer's price
are visible without scrolling on their respective screens. All four account
tabs must be reachable without horizontal scrolling.

Record the date, source link, version and impact in the step's ticket or plan,
even when nothing changed. Mark inaccessible sources as unverified. Resolve
conflicts and update affected requirements, dependencies, acceptance criteria
and documentation before implementing the affected part. Independent work can
continue.

### Reference version as of 21 December 2026

Download `anytoolai-2026-12-19 (2).zip` from the
[19 December update in DEV-1039](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692).
SHA-256 `40603c8179a4c4966a3477a685d9f8dfa3e0e26eace7e5c33282d3943bb954f1`.
This edition supersedes the original DEV-1041 archive. Extract it, read
`anytoolai-2026-12-19/changes-2026-12-19.md` and open
`anytoolai-2026-12-19/anytoolai-html/pages.html` in a browser. All paths
below start in `anytoolai-html/`. Select **C** explicitly because the demo
defaults to A and remembers the last selection.

The [planned product scope](PRODUCT.md#planned-portal-redesign) determines
behavior, routes and data. For visual details use the rendered screens and
the dated change notes. Some UI Kit descriptions still mention mode links
on cards. The revised cards have one action and no mode links.

| Reference | Use it for |
| --- | --- |
| `ui-kit/index.html` and `assets/css/tokens.css` | Shared components, states, typography, palette, spacing and motion |
| `index.html?home=c` and `tools/catalog/index.html` | Home catalog, search, task filters and workshop links. The separate catalog illustrates the same grid. |
| `tools/index.html` and `tools/ai/index.html` | Task navigation, card focus and highlight, compact result examples and aligned actions |
| `tools/products/*/about/` | Six product detail layouts |
| `tools/account/index.html?guest=1` | Sign-in, registration (`#register`) and password reset request (`#reset`). These hashes select demo states only. |
| `tools/pricing/index.html` and `tools/account/index.html` | Individual subscriptions and the four account sections |

The kit uses dark indigo, indigo and teal accents, layered surfaces and
product-specific highlights. Its display and body examples use Cabinet Grotesk
and DM Sans with Noto Sans fallbacks. Check actual Latin and Cyrillic rendering
after font changes. Apply the same components to the existing auth forms.
Treat the archive as visual guidance only. Keep demo offers, access claims,
usage, history, account details and legal copy out of the implementation.

### Implementation and test handoff

Follow the stages in [DEV-1042](https://linear.app/paveldik/issue/DEV-1042).
Stage 0 leaves the UI, tokens, generated CSS and UI tests unchanged. Update
these expectations with the corresponding implementation, retaining coverage.

- **1.1 — shared styles.** Update [Bundle 3](design-system/bundle3/README.md),
  its tokens and shared components together. Review search and filter controls
  on home C. Compare `product-card`, `task-nav`, `password-field`, segmented
  tabs and `auth-card` in `ui-kit/stories.js`.
  Check focus, errors and narrow layouts. Recheck the rendered font in
  [portal-font.spec.ts](../apps/web/e2e/portal-font.spec.ts) and update the
  visual review guidance in [portal-ru.spec.ts](../apps/web/e2e/portal-ru.spec.ts)
  and [public-routes.spec.ts](../apps/web/e2e/public-routes.spec.ts).
- **1.3.1–1.3.2 — forms and return after sign-in.** Check the shared forms in
  [AuthForm.test.tsx](../apps/web/tests/components/AuthForm.test.tsx), then
  update dialog expectations in [HeaderAccount.test.tsx](../apps/web/tests/components/HeaderAccount.test.tsx)
  and the [keyboard](../apps/web/e2e/auth-keyboard.spec.ts) and
  [legal link](../apps/web/e2e/auth-legal-links.spec.ts) journeys. Preserve
  [password recovery](../apps/web/e2e/password-reset.spec.ts) and
  [verification](../apps/web/e2e/email-verification.spec.ts) coverage.
- **1.2 — discovery and navigation.** Check desktop and mobile navigation,
  login focus, locale switching and the fixed Blog link in
  [header-responsive.spec.ts](../apps/web/e2e/header-responsive.spec.ts).
  Verify category URLs and commercial source failures in
  [catalog-preview.spec.ts](../apps/web/e2e/catalog-preview.spec.ts).
  Cover the six product destinations and the static About example in
  [portal-ru.spec.ts](../apps/web/e2e/portal-ru.spec.ts).
- **1.3 — workshops.** Check workshop links, repeat navigation and task focus on all
  six cards in [workshops.spec.ts](../apps/web/e2e/workshops.spec.ts).
- **1.4 — product descriptions.** Compare the six `tools/products/*/about/`
  pages with [the localized descriptions](../apps/web/e2e/product-detail.spec.ts).
  Check the paired input and result, the active mode, the mobile store action,
  the purchase target and the single related card. Use 1280×600 and 390×844
  in Russian and English. Check wrapping and keyboard focus in all locales.
- **3 — Account Subscriptions.** Verify that the signed-in account shows owned
  products, current terms and supported actions. Keep the direct public Pricing
  route and its placeholder checks. **4.2 — Purchase and activation.** Verify
  that the selected product survives sign-in and checkout starts only after
  the user chooses to proceed.

## Current baseline

DEV-1068 applies the 19 December shared theme to the existing Portal.
The indigo background, teal highlights, translucent cards and opaque raised
surfaces replace the ANY-539 palette. The [shared UI](../apps/web/src/shared/ui/index.ts)
provides form controls, compact cards and discovery controls. DEV-1070 uses
them on Home C and the catalog, adds interim product descriptions and a
localized About page, and updates header and footer navigation. DEV-1071 links
both workshops from the header, footer and discovery cards.

DEV-1089 replaces the interim details with [product descriptions](../apps/web/src/features/catalog/ProductDetail.tsx).
The catalog and workshop links precede the title and compact preview. The
primary action shows a local example or opens the appropriate store listing.
When available, the link to start or resume a purchase in the account follows
the primary action in the hero. The Conditions panel shows the public terms.
The example uses the About input and result layout. Only Client Update Writer
and Acceptance Builder have mode tabs. Instructions and conditions sit side
by side above the single next card. The hero, example
and instructions stack at 860 px. Hero actions fill the row at 520 px.
Phone users see a store link and the desktop Chrome requirement.

The December 19 reference supplies the layout. Product terms come from live
sources. Workspace launch, sample prices, account badges, invented modes and
automatic transfers are outside this stage. See the
[as-built handoff](product/ru-mvp.md) for existing
interactions and data sources.

### Font delivery

The [font source directory](../apps/web/src/app/fonts/) stores ten WOFF2 files
and three OFL license texts. Next.js serves the fonts as static assets. The
license texts stay in the repository. The [local loaders](../apps/web/src/app/fonts/index.ts)
use eight static `next/font/local` calls, one per family and subset. DM Sans
covers ordinary Latin text and Noto Sans covers Cyrillic. Each DM Mono subset
groups the 400 and 500 weights in one call. Keep the provider's Unicode range
on each call and disable automatic fallback adjustment and preload.

[DEV-1068](exec-plans/active/DEV-1068-implementation-plan.md#typography-and-licensing-decision)
temporarily allows one browser request to Fontshare for Cabinet Grotesk Black
900 on Latin display headings. Keep the binary out of the public repository.
The application owns the face with swap display. Local Noto Sans keeps
headings readable if the request fails. The build requires no font download.
Ordinary Playwright and React runtime suites use a local Noto Sans test
double at the exact URL. Verify live CDN availability separately.

## Rules for all screens

- Use [Bundle 3 rules](design-system/bundle3/SKILL.md) and
  [web guidance](design-system/bundle3/web.md).
  [tokens.json](design-system/bundle3/tokens.json) is the only implementation
  source for token values. Run `npm run generate` to refresh
  [token CSS](../apps/web/src/app/tokens.generated.css). Never edit generated
  output by hand, import mockup CSS or add a parallel palette.
- Use the repository font loader with readable fallbacks. Retain basic Cyrillic
  (U+0400–U+045F) and all seven [route locales](../apps/web/AGENTS.md#locale-routing).
  Keep canonical RU legal text and acceptance copy source-owned.
- Preserve semantic controls, visible focus, keyboard and touch access, WCAG AA
  contrast, reduced motion, explicit state labels and responsive layouts.
  Include desktop and mobile screenshots and accessibility results with UI changes.
- Keep billing and access authority under [ADR 0005](architecture/decisions/0005-external-billing-boundary.md).
  Show missing evidence as unknown or unavailable. Never infer zero usage,
  absence of a subscription or denial of access from a failed read.

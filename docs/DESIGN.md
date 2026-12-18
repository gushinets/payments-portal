# Design System

Status: authoritative entry point
Last updated: 2026-12-18

Bundle 3 is the Portal's single design system. For a DEV-1041 delivery ticket,
use the planned direction below on the affected screens. For maintenance of
unchanged screens, follow the [current baseline](#current-baseline).

## Planned visual direction

Open [DEV-1041](https://linear.app/paveldik/issue/DEV-1041), download
`anytoolai-vse-stranicy.zip` from Resources, extract the entire archive and
open `pages.html` in a browser. Paths below are relative to the extracted
archive. The [planned product scope](PRODUCT.md#planned-portal-redesign)
determines which controls to build and which data to show.

| Reference | Use it for |
| --- | --- |
| `ui-kit/index.html` and `assets/css/tokens.css` | Shared components, states, typography, palette, spacing and motion |
| `index.html`, `tools/index.html` and `tools/ai/index.html` | Workshop choice, navigation, task selection and tool cards |
| `tools/products/*/about/` | Six product detail layouts |
| `tools/pricing/index.html` and `tools/account/index.html` | Individual subscriptions and the four account sections |

The kit uses dark indigo, indigo and teal accents, layered surfaces and
product-specific highlights. Its display and body examples use Cabinet Grotesk
and DM Sans with Noto Sans fallbacks. Check actual Latin and Cyrillic rendering
before adopting fonts. Apply the same components to the existing auth forms.
Treat the archive as visual guidance only. Keep demo offers, access claims,
usage, history, account details and legal copy out of the implementation.

### Implementation and test handoff

Follow the stages in [DEV-1042](https://linear.app/paveldik/issue/DEV-1042).
Stage 0 leaves the UI, tokens, generated CSS and UI tests unchanged. Update
these expectations with the corresponding implementation, retaining coverage.

- **1.1 — shared styles.** Update [Bundle 3](design-system/bundle3/README.md),
  its tokens and shared components together. Recheck the rendered font in
  [portal-font.spec.ts](../apps/web/e2e/portal-font.spec.ts) and update the
  visual review guidance in [portal-ru.spec.ts](../apps/web/e2e/portal-ru.spec.ts)
  and [public-routes.spec.ts](../apps/web/e2e/public-routes.spec.ts).
- **2.1 — navigation.** Replace the two-link expectation in
  [HeaderNavigation.test.tsx](../apps/web/tests/components/HeaderNavigation.test.tsx)
  and the old menu checks in `public-routes.spec.ts`. Check keyboard access,
  narrow layouts, locale-aware destinations and the fixed Blog link.
- **3.5 — Subscriptions.** Replace `public-routes.spec.ts` assertions for the
  placeholder and absence of offers with checks for eligible individual offers
  and unavailable states. Update placeholder keys in
  [i18n-contract.test.mjs](../apps/web/tests/i18n-contract.test.mjs) across
  all seven locales.

## Current baseline

ANY-539 informed the existing navy surfaces, amber actions and compact layout.
The ANY-636 Cyrillic correction introduced Manrope. Current screens include a
catalog-led home, a pricing placeholder and a purchase-led cabinet. See the
[as-built handoff](product/ru-mvp.md) for existing interactions and data sources.
These visual and layout choices apply only until each surface is redesigned.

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

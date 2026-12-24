# DEV-1068 shared UI verification

Local review on 21–22 December 2026 against the
[stage 1.1 plan](../../../exec-plans/active/DEV-1068-implementation-plan.md).
Step 4 ran on DEV-1068(`28acfcf4`) with the browser tests and accessibility
fixes subsequently committed in DEV-1068(`243ab0c4`).

## Baseline

The design and OFL archives and the Cabinet reference matched the plan's
hashes. Offline Chromium rendered all 11 reference fonts and used Noto Sans
for all 96 basic Cyrillic characters. With Fontshare blocked, Latin display
text fell back to Noto Sans without overflow.

The RU and EN mockups at 1280×600 and 390×844 showed six cards on home C,
four in the freelancer workshop and two in the AI workshop. Keyboard task
selection focused the matching card and the first card fit on mobile.
These observations apply to the mockups. On DEV-1043(`7bad30b7`), the i18n
contract and 43 AuthForm and CatalogPreview tests passed. The loader probe
confirmed that Unicode ranges belong on each family and subset declaration.

## Shared controls and cards

The [Playwright checks](../../../../apps/web/e2e/shared-ui.spec.ts) rendered
a [static composition](../../../../apps/web/e2e/shared-ui-fixture.tsx) inside
the localized pricing page. It illustrates password visibility and category
scrolling. The mounted tests exercise the interactions. Existing Portal routes
retain their own forms and catalog.

The first mobile regression run reproduced the missing selected-tab border
and exposed example caption. After both fixes, these focused runs passed.

| Command | Coverage | Time |
| --- | --- | --- |
| `npm --workspace @anytoolai/web run test:components -- tests/components/DiscoveryControls.test.tsx tests/components/FormControls.test.tsx` | 10 mounted tests | 4.1 s |
| `npm run test:e2e -- shared-ui.spec.ts --workers=2` | Four Chromium cases, RU and EN at both widths | 25.8 s |

The selected tab was 44px high in all four form captures. Its 1px border had
minimum sampled contrast of 4.54:1 against the fill and 7.65:1 against the
track. The decorative example and caption remained visible and were absent
from the card's accessibility snapshot. The heading and link remained accessible.

Adjacent actions aligned on desktop. Cards stacked on mobile. The highlighted
card cleared the sticky header by at least 16px. Focus, target size, overflow
and reduced motion checks passed. Axe reported no violations in the test area
and left gradient contrast unresolved. The darkest primary gradient stop
measured 4.70:1 against black text.

## Reused evidence and limits

- `npm run test:e2e -- portal-font.spec.ts --workers=2` passed eight cases
  in 33.2 s. The [font checks](../../../../apps/web/e2e/portal-font.spec.ts)
  used a Noto Sans test double for the Cabinet URL or deliberately failed
  that request and confirmed local fallback by Chromium glyph counts.
  A separate step 1 browser run verified the live CDN response, CORS,
  SHA-256, Cabinet Grotesk Black for Latin and local Noto Sans for Cyrillic.
- The mobile pricing and RU navigation checks passed. Navigation timed out
  during the first development compilation and passed on retry with the
  same timeout. Four earlier React runtime checks also passed.
- The local package under `.harness/dev1068/step4/` contains 28 screenshots
  and JSON evidence for 14 browser cases across the focused runs. The final
  fixes affected only the shared components, so the full repository and
  browser suites and the live CDN check were not repeated.

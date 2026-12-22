# DEV-1068 — Portal UI Kit and shared components, stage 1.1

## Final Expected Outcome

Portal exposes a single updated Bundle 3 theme and reusable, accessible components for home C, both workshops and guest authentication. Existing pages use the new shared typography and styles while keeping their current routes, data, permissions and behavior. The next delivery stages can compose the new controls without copying styles or coupling shared UI to product logic.

Reviewers can inspect the components at 1280×600 and 390×844, use the keyboard to operate mounted controls and verify actual Latin and Cyrillic rendering. Two adjacent cards with different text lengths keep their actions aligned. Each card has one product-details link, an example and no empty commercial placeholder. The interface stays readable when Fontshare is unavailable.

**Readiness on 21 December 2026.** Ready for implementation on the agreed Portal base. The remaining Cabinet Grotesk distribution question has an approved temporary solution. Live CDN behavior in Portal still needs verification.

## Current State, Scope and Dependencies

- [DEV-1068](https://linear.app/paveldik/issue/DEV-1068/etap-11-obnovit-ui-kit-i-obshie-komponenty-portal) is stage 1.1 of [DEV-1042](https://linear.app/paveldik/issue/DEV-1042), the delivery roadmap for [DEV-1041](https://linear.app/paveldik/issue/DEV-1041). Keep DEV-1042 as the parent only. No blocking dependency on the parent, stage 1.2 or Kernel.
- Work in `payments-portal` only. Use a dedicated `DEV-1068` branch based on Portal `DEV-1043` from [DEV-1043(#215)](https://github.com/gushinets/payments-portal/pull/215). DEV-1043(`7bad30b7`) is the reviewed local baseline with the stage 0 documentation and design handoff. The owner accepted 0.1 for this work and approved starting before the PR merges. Confirm ancestry and any changes to that base before implementation. Leave the original branch intact.
- The four steps belong to one ticket and one intended Portal PR. The proposed commit titles below are suggestions only. All repository paths and commands below are relative to `payments-portal/`. Local references are under `../runtime-research/` in this workspace. The paths below for the archives and their contents are relative to that directory.
- Reuse Next.js, React, next-intl, existing CSS, Vitest, Testing Library, Playwright and axe. No new dependencies, component showcase route, public interfaces, backend changes, schemas, migrations or deployment work.

### Design evidence and precedence

Checked on 21 December 2026 against the [19 December design update in DEV-1039](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692), DEV-1041, DEV-1042 and DEV-1068. No later decision changed the scope of 1.1. The local design ZIP (`anytoolai-2026-12-19.zip`) has SHA-256 `40603c8179a4c4966a3477a685d9f8dfa3e0e26eace7e5c33282d3943bb954f1`.

**Step 1 check, 21 December 2026.** Rechecked the descriptions, attachments and comments in [DEV-1039](https://linear.app/paveldik/issue/DEV-1039), DEV-1041, DEV-1042 and DEV-1068. The 21 December proposal about public product pages and demonstrations does not change step 1. The local 19 December design archive and DEV-1068 OFL archive match the recorded hashes.

**Step 2 check, 21 December 2026.** Rechecked DEV-1039, DEV-1041, DEV-1042 and DEV-1068, including attachments and comments. The [19 December archive](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692) still matches the SHA-256 above. Reviewed guest sign-in, registration and recovery at both target widths. No new decision changes the form controls or moves live integration into this step.

**Step 3 check, 21 December 2026.** The local [19 December design archive](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692) matches the recorded SHA-256. Reviewed home C and both workshops at both target widths. Retain one details action per compact card and caller-owned discovery state. Rechecked DEV-1039, DEV-1041, DEV-1042 and DEV-1068, including comments and attachments. The proposal for public product pages and demos is still open and does not change this step.

**Step 4 check, 22 December 2026.** Rechecked DEV-1039, DEV-1041, DEV-1042 and DEV-1068 for decisions, attachments and comments. The [19 December archive](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692) still matches the SHA-256 above. No change to the visual checks or the approved temporary Fontshare exception.

At implementation start, repeat the check required by [docs/DESIGN.md](../../DESIGN.md#check-for-updates-before-each-step). Record the date, link, version and impact in the plan or ticket. Mark inaccessible evidence as unverified. Compare content if the ZIP differs. Resolve any material conflict before changing the affected part and continue independent work.

Read the change notes (`anytoolai-2026-12-19/changes-2026-12-19.md`), then open pages.html (`anytoolai-2026-12-19/anytoolai-html/pages.html`). Use these paths under `anytoolai-2026-12-19/anytoolai-html/`.

| Reference | Decision for 1.1 |
| --- | --- |
| `ui-kit/index.html`, `ui-kit/stories.js`, `assets/css/tokens.css`, `assets/css/components.css` | Match typography, component states, layout, accents, focus and motion. Use Portal code and tokens. |
| `index.html?home=c` | Explicitly select C. The demo defaults to A. Use search, task filters and the six-card grid as visual references. |
| `tools/index.html`, `tools/ai/index.html`, `assets/js/ui.js`, `assets/js/pages.js` | Follow the rendered compact cards and dated notes where older kit copy still mentions mode links. Each card opens product details. |
| `tools/account/index.html?guest=1`, `#register`, `#reset` | Review tabs, labels, password visibility, hints, validation and spacing. These hashes select demo states only. |

Product behavior comes from `docs/PRODUCT.md` and the existing Portal contracts. Exclude the A/B/C switcher, the 21-product demo, sample prices, trial claims, legal copy and fictional account data.

### Work deferred to the roadmap

| Stage | Retained responsibility |
| --- | --- |
| 1.2 | Product visibility, eligibility, launch, purchase and entitlement rules. |
| 1.3.1–1.3.2 | Live form integration, validation, consent, password recovery and return after sign-in. |
| 2.1.1–2.1.2 | Navigation, home C composition, catalog data, filtering logic and URL synchronization. |
| 2.2, 2.4 and 3.3 | Product pages, workshop composition and real task-to-card navigation. |
| Remaining stages 3–5 | Account, subscriptions, billing and subsequent screen migrations as assigned by the roadmap. |

## Typography and Licensing Decision

Use the local font archive (`DEV-1068-fonts/DEV-1068-Google-Fonts.zip`) attached to DEV-1068. SHA-256 is `1e73c77dcdd820b2e5058da6be46392058011876ad86462ab00e4baf891047fe`. Check sources and hashes (`DEV-1068-fonts/sources.tsv`) and subset declarations (`DEV-1068-fonts/google-local.css`). Copy only the ten OFL WOFF2 files and three matching license texts into the web app. The working directory also contains an unlicensed-for-public-redistribution binary, so never copy the whole directory.

| Role | Ordered stack | Files and weights |
| --- | --- | --- |
| Large display headings | Cabinet Grotesk → Noto Sans → DM Sans → system-ui → sans-serif | Cabinet Grotesk Black 900, Latin. Cyrillic uses local Noto Sans up to 800. |
| Body and ordinary UI | DM Sans → Noto Sans → system-ui → sans-serif | DM Sans 400–700, optical size 9–40, Latin and Latin Extended. Noto Sans 400–800, Latin, Latin Extended, Cyrillic and Cyrillic Extended. |
| Monospace | DM Mono → ui-monospace → SFMono-Regular → Menlo → monospace | DM Mono 400 and 500, Latin and Latin Extended. |

**Temporary exception approved by the owner.** The browser requests the [original Cabinet Grotesk Black 900 WOFF2](https://cdn.fontshare.com/wf/54BYDK52GK4J6SPDN2E656FIZHUETKL3/ACYE4XDNEUAHIOQEOGPYPDVAVDI5P67Q/TZVUWRP4UW5PEJWBLXHG5VVGPODI2WLC.woff2) directly from Fontshare through one application-owned `@font-face` with `font-display: swap`. The reference file has SHA-256 `246bee9f56b6e2147b124de2ef867e649174c27c301ecba6c45fb671ffdb69be`. This hash identifies the reviewed file. The browser does not enforce it. Use no remote stylesheet, external script, build-time download, public mirror, font conversion or repository copy of Cabinet Grotesk.

The [ITF Free Font License, sections 01 and 02](https://www.fontshare.com/licenses/fs-1-1) permits commercial use and self-hosting for the licensee's website while restricting redistribution. The Portal repository is public. Keep the original link in the ticket. The owner will discuss a durable solution with the project manager. Until then, the visitor's browser may contact Fontshare and the appearance of Latin headings may change if it fails. Local Noto Sans keeps the text visible. A clean build must work without Fontshare.

The ticket's general local-loading requirement needs this single exception reflected in the font paragraph and comment. Keep local delivery for all three OFL families. The draft at the end records the agreed wording.

## Sequential Implementation Steps

### Common execution rules

For every step, check the branch, base, working tree and untracked files. Preserve existing edits. Read the root, web and relevant docs `AGENTS.md`, `ARCHITECTURE.md`, `docs/architecture/contours.md`, `docs/product/ru-mvp.md`, `docs/DESIGN.md`, Bundle 3 guidance and the applicable sections of `docs/engineering/{AGENT_WORKFLOW,CODING_CONVENTIONS,TESTING}.md`. Use installed Next.js documentation for version-specific behavior. Keep shared UI free of feature dependencies.

Run the checks listed for the step in an authorized isolated environment. Investigate discrepancies, fix regressions caused by the change and repeat affected checks. Resolve routine details from the code. If a material product or contract decision is missing, explain the finding, pause only that part and continue independent work. Report behavior, files, checks passed, failed or skipped, causes, impact, limitations and remaining manual QA. Distinguish real integrations from simulations.

These prompts alone do not authorize installs, external requests beyond the user's permissions, changes to external systems or production, staging, commits, branch switches, pushes, merges, rebases or changes to other working trees. If the implementation branch or a required predecessor is missing, defer dependent edits and report the prerequisite.

### 1. Update Bundle 3, typography and shared styles

**Result.** Reproducible tokens and font delivery update the existing Portal shell without breaking existing screens.

1. Read `docs/design-system/bundle3/{README.md,SKILL.md,web.md,PROMPT_SNIPPET.md,tokens.json}` and `scripts/repo.py::render_tokens`. Keep `tokens.json` as the sole token value source. Extend the explicit renderer and retain existing CSS variable names or aliases used by consumers. Generate `apps/web/src/app/tokens.generated.css` through `npm run generate` only. Review the generated diff for unrelated output.
2. Use the reference dark indigo background, indigo and teal accents, layered surfaces, status colors, six product accents, typography scale, 4px spacing scale, 1160px content width, 16px grid gap, radii, elevation, focus and motion. Keep translucent card surfaces separate from opaque raised surfaces used by dialogs, the locale menu and cookie banner. Reserve low-contrast decorative borders for decoration. Provide sufficient contrast for control boundaries, text and focus on the actual composited surfaces. Respect reduced motion.
3. Replace the Manrope import in `apps/web/src/app/[locale]/layout.tsx`. Use static `next/font/local` declarations for eight family/subset combinations. Group the two DM Mono weights by subset. Give each call a separate CSS variable and a static `declarations` entry for the provider's `unicode-range`. The installed loader ignores ranges placed on individual `src` items. Set `adjustFontFallback: false`, `display: "swap"` and `preload: false` to preserve fallback order and avoid preloading all subsets. Attach the variables to the localized root `html` and compose the generated stacks from them. Apply the Cabinet face only to display text such as the large hero heading.
4. Audit `--font-portal`, `--font-headline`, body and mono consumers in `globals.css`, `responsive.css`, catalog, account, legal and footer styles. Preserve existing selectors and interactions. Update `docs/DESIGN.md` and active Bundle 3 guidance to distinguish the new shared baseline from future page work.
5. Update `apps/web/e2e/portal-font.spec.ts` alongside the loader. Introduce the ordinary-suite font interception from step 4 as soon as the external request is enabled. Keep strict browser error checks intact.

**Checks.** Run `npm run generate`, `npm run generate:check`, `npm run docs:check`, `npm run test:boundaries:web`, `npm run typecheck:web`, `npm run lint:web` and `npm run build:web`. Inspect production CSS, subset ranges, asset requests and rendered glyphs. Confirm the build does not fetch fonts and no Cabinet binary enters Git. Run the targeted font spec against the isolated Portal instance.

**AI execution prompt**

> Implement only step 1 of DEV-1068 in payments-portal on the prepared DEV-1068 branch derived from DEV-1043. Read docs/exec-plans/active/DEV-1068-implementation-plan.md, apply its Common execution rules, check the design baseline and follow all applicable AGENTS.md files. Update Bundle 3 tokens.json, scripts/repo.py render_tokens, generated CSS, the localized layout, shared styles, guidance and portal-font.spec.ts. Reuse the existing generator and next/font/local. Follow the exact typography table and the single browser-only Cabinet exception. Preserve all seven locales, current journeys and strict runtime checks. Include the exact-URL test isolation from step 4. Run step 1 checks, inspect the production output, fix and rerun regressions, and report verified behavior, changes, failures, skips and manual QA. Defer dependent edits if prerequisites are missing. Follow the common permission limits.

**Proposed commit**
`DEV-1068 - Update Bundle 3 tokens, typography and shared Portal styles`

### 2. Add shared form controls and segmented tabs

**Result.** Callers can build accessible guest forms from controlled components while retaining ownership of form state and validation.

- In `apps/web/src/shared/ui`, expose the components through `index.ts`. Reuse the existing `.btn-primary`, `.btn-secondary`, `.btn-danger`, `.input` and `.field-label` styles. Keep client boundaries around interactive code. Read `AuthForm.tsx` and `apps/web/tests/components/AuthForm.test.tsx` for current behavior.
- Use native buttons with explicit type, variants, disabled and loading states. Prevent repeat activation while busy. Use a controlled text field with a visible label, supplied or stable generated ID, hint and error associations, `aria-invalid` and `aria-describedby`.
- The password field changes visibility only. Its keyboard-accessible toggle uses `type="button"`, an accessible name and `aria-pressed`. Preserve the value, field identity, autocomplete and form submission behavior.
- Provide controlled sign-in and registration tabs with linked tab panels, selected state, roving focus, Left/Right, Home and End. Keep recovery separate. Leave actual auth requests, rules, consent text and return flows in the current feature.
- Accept translated labels from the caller. If component-owned copy is necessary, use `apps/web/src/messages` with matching keys and ICU arguments in en, fr, it, de, es, ru and pt. Keep the existing pt-BR formatting contract.

**Checks.** Add mounted Vitest and Testing Library tests with the project's intl helper and controlled wrappers. Exercise keyboard selection, tab focus, hint/error associations, busy and disabled states, password visibility without submission or value loss and multiple field instances. Run `npm --workspace @anytoolai/web run test:components`, `node --test apps/web/tests/i18n-contract.test.mjs`, boundary checks, typecheck and lint. Keep existing AuthForm tests green.

**AI execution prompt**

> Implement only step 2 of DEV-1068 on the prepared Portal branch based on DEV-1043 after step 1. Read docs/exec-plans/active/DEV-1068-implementation-plan.md and follow its Common execution rules and project AGENTS.md files. Reuse Bundle 3 and the existing button, input and label styles in apps/web/src/shared/ui. Add accessible buttons, controlled fields, a password visibility toggle and segmented tabs with linked panels. Keep AuthForm behavior, validation, consent, routing and seven-locale contracts unchanged. Add mounted tests as described in step 2 and run its checks. Investigate discrepancies, fix and rerun affected checks, and report changes, outcomes, remaining limitations and manual QA. Defer dependent work if prerequisites are absent. Respect the common permission limits.

**Proposed commit**
`DEV-1068 - Add accessible shared form controls and segmented tabs`

### 3. Add compact product cards and discovery controls

**Result.** A parent screen can supply translated data, actions and selection state for cards, task navigation, search and category filtering.

- Reuse the controls and tokens from steps 1–2. Export `ProductCard`, `TaskNavigation`, `SearchField` and `CategoryFilter` from shared UI. Keep catalog fetching, product registries, filtering, URL state and authorization outside these components.
- Render a labelled `article` with a stable target ID, programmatic focus via `tabIndex={-1}`, visible focus and caller-controlled highlight. Provide a title, short description, non-interactive result preview, product accent and optional caller-supplied price or usage information. Omit absent content completely. Use one caller-provided action element containing a localized product-details link via `@/i18n/navigation`. Exclude direct mode links and nested interactive elements.
- Use a two-column grid that becomes one column at 860px and below. Use 18px titles and compact previews of 84px on desktop and 80px on phones. Let content determine height. Stretch cards within a row and align actions at the bottom even when commercial text wraps. The reference height of about 316px is illustrative.
- Task navigation takes IDs, labels and a selection callback. The caller owns scrolling and focus transfer. Search takes a value and change callback with an accessible clear action. Categories are a labelled group of buttons with `aria-pressed` and retained keyboard focus. Preserve readable long labels on narrow screens.

**Checks.** In mounted tests, use a controlled parent to exercise keyboard task selection and focus transfer, search editing and clearing, category selection, highlight, a single localized destination, different text lengths, missing price and limit, and valid zero values. Include the existing `CatalogPreview.test.tsx` regression suite. Run component, i18n, boundary, type and lint checks from step 2. Verify geometry in step 4.

**AI execution prompt**

> Implement only step 3 of DEV-1068 in payments-portal on the prepared branch derived from DEV-1043 after steps 1 and 2. Read docs/exec-plans/active/DEV-1068-implementation-plan.md, Common execution rules, project AGENTS.md files and the December 19 card references. Reuse shared controls and tokens. Add the controlled discovery components and focusable compact card under apps/web/src/shared/ui. Keep a single localized details action, optional commercial facts, aligned actions and caller-owned data and navigation. Leave page wiring, API calls, pricing rules and URL synchronization to later stages. Add mounted keyboard and regression tests and run step 3 checks. Diagnose and fix introduced failures, rerun affected checks and report results, skips, files and manual QA. Apply the common prerequisite and permission rules.

**Proposed commit**
`DEV-1068 - Add compact product cards and shared discovery controls`

### 4. Verify responsive behavior, accessibility and font fallback

**Result.** Reviewers have repeatable component evidence, browser checks for actual font usage and regression results for existing Portal pages.

1. Use a test-only composition of the real shared components. Render with `renderToStaticMarkup` in Playwright and replace a test area on a loaded localized Portal document while keeping the application CSS and root font variables. Import individual component modules to avoid server-only shell code. Supply a plain localized anchor in this static fixture. Use the real navigation link in the application. Keep static screenshot checks separate from mounted interaction tests and unmodified live-route smoke tests.
2. Exercise RU and EN at 1280×600 and 390×844. Capture two neighboring cards with different text, an absent price/limit case, filters, task selection, form errors, password states and tabs. Measure action alignment, single-column layout and horizontal overflow. Check visible keyboard focus, touch targets, contrast on layered backgrounds, reduced motion and axe results. Inspect gradients and focus manually where automated checks are inconclusive.
3. Share an exact-URL font route in the regular and React runtime Playwright suites. Fulfill only the Cabinet WOFF2 request with a valid local OFL Noto Sans Latin test double and CORS headers. Register it before navigation. Keep all other request and console checks strict, including existing prefetch handling. A simulated success verifies the request path and layout only.
4. In a separate failure case, abort only the exact Cabinet request in a fresh browser context. Assert the attempted request, expected failure, actual local Noto Sans glyphs and stable readable layout. Scope expected browser diagnostics to that failure. A failed font request can emit both `requestfailed` and a console error despite successful CSS fallback. Never suppress unrelated errors.
5. Extend `portal-font.spec.ts` using `document.fonts.ready` and CDP `CSS.getPlatformFontsForNode`. Check Latin and Cyrillic separately, body, display, logo, both mono weights and all 96 basic Cyrillic characters U+0400–U+045F including U+0401 and U+0451. Attach actual face names and glyph counts. In a separately authorized unmocked run, verify the real CDN response, CORS, Cabinet Black for Latin display text and local Noto Sans for Cyrillic. Report any unavailable live evidence separately from simulated CI results.
6. Update visual review guidance in `apps/web/e2e/portal-ru.spec.ts` and `public-routes.spec.ts` to cite DEV-1068 and the dated design. Preserve the functional assertions for today's routes, menu, catalog CTA, sign-in, legal links, account and purchases. Check `react-runtime.spec.ts` for unexpected browser errors.

**Checks.** Run the full verification sequence below. Attach screenshots, accessibility findings and test reports to the review package. Label each screenshot with its locale, viewport and font source.

**AI execution prompt**

> Implement only step 4 of DEV-1068 in payments-portal on the prepared branch derived from DEV-1043 after steps 1–3. Read docs/exec-plans/active/DEV-1068-implementation-plan.md, its Common execution rules, project AGENTS.md files and docs/engineering/TESTING.md. Use the real components in a test-only static composition for visual checks, mounted tests for interactions and unchanged Portal routes for regressions. Complete the exact-URL Playwright handling, failure test, CDP font assertions and review notes in portal-font.spec.ts, portal-ru.spec.ts and public-routes.spec.ts. Preserve strict error checks. Run Final Verification & Review within the authorized environment. Separate real CDN evidence from simulations. Fix introduced failures, rerun affected checks and report files, evidence, failures, skips, limitations and outstanding manual QA. Respect the common prerequisites and permission limits.

**Proposed commit**
`DEV-1068 - Verify responsive shared UI, accessibility and external font fallback`

## Final Verification & Review

### Step 4 evidence, 22 December 2026

- The [component review](../../../apps/web/e2e/shared-ui.spec.ts) renders the [static fixture](../../../apps/web/e2e/shared-ui-fixture.tsx) inside a localized test document. No showcase route ships. Password visibility and category scrolling are visual projections of the states verified by the mounted component tests. Keep the existing route checks separate.
- At 1280×600 and 390×844, RU and EN passed the layout, focus, target size, reduced motion and axe checks. Adjacent actions aligned, and the highlighted card cleared the sticky header by at least 16px. Axe left the primary gradients for review. The darkest stop measured 4.70:1 against black text. The screenshots and JSON results are in the local review package under `.harness/dev1068/step4/`.
- The [font checks](../../../apps/web/e2e/portal-font.spec.ts) passed eight combinations of locale, viewport and font outcome. The offline success uses a Noto Sans double. The failure path confirms the failed Cabinet request and local fallback via Chromium glyph counts. The separate step 1 browser run verified the live CDN response, CORS, hash, Cabinet Black and Cyrillic Noto Sans. It was not repeated.
- The accessibility follow-up reproduced a missing selected-tab border and an exposed example caption. The selected tab now has a 1px border and retains its 44px height. Across the four form captures, the border's minimum sampled contrast was 4.54:1 against the fill and 7.65:1 against the surrounding track. The visible decorative example and its caption are absent from the card's accessibility snapshot. The heading and localized link remain accessible.
- Reran the 10 mounted form and discovery tests and all four shared UI browser cases after the fixes. Reused the prior results for unchanged surfaces, including the four React runtime checks, mobile navigation and pricing. The full repository and browser suites were not repeated for these scoped changes.

### Evidence available before implementation

- The design ZIP, OFL archive and original Cabinet reference match the hashes above. Offline Chromium rendered the 11 reference WOFF2 files and all 96 basic Cyrillic characters using Noto Sans. Blocking Fontshare in the mockup switched Latin display text to Noto Sans without overflow.
- The RU and EN reference screens were reviewed at both target sizes. Home C has six cards. The two workshop references have four and two cards. Keyboard task selection focused the matching card and the first card fit on mobile. These observations describe the mockups.
- On the DEV-1043 baseline, the i18n contract and 43 component tests across AuthForm and CatalogPreview passed. The isolated font-loader probe confirmed the need for subset declarations. The production build, final Portal rendering and live CDN integration remain to be tested after implementation.

### Verification sequence

Run from the Portal root. Reuse successful results for the same revision and environment. Inspect scripts, environment and data targets before executing checks. Use only an isolated local test stack and existing authorized dependencies.

```sh
npm run generate:check
npm run docs:check
npm run test:boundaries:web
node --test apps/web/tests/i18n-contract.test.mjs
npm --workspace @anytoolai/web run test:components
npm run typecheck:web
npm run lint:web
npm run build:web
npm run check:fast
npm run check
```

The full repository check requires isolated PostgreSQL. Run the React runtime suite with its own Next development server first. Then start the isolated Portal stack for standard Playwright checks, following `docs/engineering/TESTING.md`. Avoid conflicting servers, shared databases, production targets and unapproved downloads.

```sh
npm run test:e2e:react-runtime
npm run repo:up
npm run test:e2e
```

Record the exact reason for any skipped check and the evidence still missing. Real Cabinet availability requires a separate authorized browser pass with interception disabled. A successful test double cannot establish live CDN availability.

### Acceptance matrix

| DEV-1068 requirement | Steps | Required evidence |
| --- | --- | --- |
| One reproducible design system | 1, 4 | Generated CSS matches tokens, existing aliases work, docs and build checks pass. |
| Font fidelity and failure handling | 1, 4 | Ten local files, three licenses, no Cabinet binary, correct RU/EN glyphs, isolated failure and independently labelled live result. |
| Forms and keyboard interaction | 2, 4 | Mounted tests prove accessible errors, preserved passwords, correct focus and tab behavior. |
| Discovery and compact cards | 3, 4 | Keyboard selection, editable search and categories, one details action, optional commercial content and aligned responsive cards. |
| Accessibility and compatibility | 1–4 | Seven locale contracts, both viewports, no horizontal overflow, visible focus, AA contrast, reduced motion, axe and manual review. |
| Existing journeys and handoff | 4 | Updated review guidance, unchanged route behavior, runtime checks, screenshots and reports for the PR. |

Review the entire diff against the DEV-1043 base, including new files. Confirm no unrelated generated output, demo data, backend edits, third-party font binary, broadened error exclusions or premature page wiring. Keep the remaining stages responsible for live data, business rules, routing and page composition.

## Handoff — draft comment for DEV-1068

Translate this draft into Russian for the ticket. Keep the font paragraph consistent with the temporary exception.

> **21 December 2026. Fonts and licensing**
>
> We verified all four families from the 19 December mockups in Chromium.
>
> DM Sans, Noto Sans and DM Mono use SIL OFL 1.1. The ticket includes an archive with ten WOFF2 files, licenses and checksums. Portal stores these fonts in the repository and serves them locally.
>
> Cabinet Grotesk Black 900 uses the [ITF FFL 2.0 license](https://www.fontshare.com/licenses/fs-1-1). It allows commercial use and hosting on the licensee's site, with restrictions on redistribution. We keep the binary out of the public payments-portal repository. The ticket links to the original file.
>
> As an agreed temporary exception, the visitor's browser loads Cabinet Grotesk directly from Fontshare. The build works offline. If Fontshare is unavailable, Latin headings may look different. The local Noto Sans fallback kept the mockup readable and usable.
>
> We will discuss a durable option with the project manager. Options include permission to redistribute, private storage with self-hosting or an approved open alternative. This decision does not block DEV-1068.

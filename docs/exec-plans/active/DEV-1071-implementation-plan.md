# DEV-1071 — Freelancer and AI workshops

## Final Expected Outcome

[DEV-1071](https://linear.app/paveldik/issue/DEV-1071) delivers stage 1.3 of the [DEV-1042 Portal redesign](https://linear.app/paveldik/issue/DEV-1042) in `payments-portal/apps/web`.

Guests and authenticated users can enter either public workshop from the header, mobile menu, footer, Home C or catalog. Choosing a task scrolls to the matching example, focuses its card and highlights it. Opening the existing product description is a separate action. Selecting a task leaves the URL unchanged.

| Workshop | Public route | Cards in display order |
|---|---|---|
| Freelancer | `/[locale]/workshops/freelancer` | Brief Decoder, ProposalAI, Client Update Writer, Acceptance Builder |
| Working with AI | `/[locale]/workshops/ai` | Document Summary, Prompt Optimizer |

All six products remain discoverable when commercial data is missing. Both workshops support seven languages in the existing RU contour. Authentication, quotas, billing, product services and backend contracts stay unchanged. No new dependencies or migrations are required.

## Baseline and implementation decisions

### Development base

- The local `DEV-1071` branch was created from DEV-1070(`898ee938`) on 23 December 2026. It was fast-forwarded to DEV-1070(`8846e4e4`), which stabilizes browser checks for catalog responses and layout. The predecessor includes the login dialog focus, mobile menu dismissal and catalog filter visibility fixes. Preserve their behavior and regression coverage.
- At planning time [DEV-1070(#222)](https://github.com/gushinets/payments-portal/pull/222) targeted [DEV-1068(#221)](https://github.com/gushinets/payments-portal/pull/221). The latter supplies the Bundle 3 discovery components. Local main at DEV-1043(`ca3f4c40`) lacks these changes.
- Use the latest published DEV-1070 result while it remains outside main. Before implementation compare the actual checkout and predecessor revisions. Review any subsequent changes to navigation, cards and tests. After integration into main, compare against the integrated result and rerun affected checks. Keep predecessor work outside the DEV-1071 diff.
- Preserve the original checkout and shared runtime. The new worktree has its own source tree. Verify the revision served by any running application before using it for acceptance.

### Requirements and design

The approved [DEV-1071 description](https://linear.app/paveldik/issue/DEV-1071) and the December 23 decisions in DEV-1042 take precedence over conflicting behavior in [DEV-1041](https://linear.app/paveldik/issue/DEV-1041) and earlier mockups.

Use the [December 19 archive in DEV-1039](https://linear.app/paveldik/issue/DEV-1039/fidbek-po-dizajnu-klientskogo-portala#comment-6fc24e20-9aec-424e-bfc8-10e38aa6a692). The verified archive SHA-256 is `40603c8179a4c4966a3477a685d9f8dfa3e0e26eace7e5c33282d3943bb954f1`. Follow the [design update check](../../DESIGN.md#check-for-updates-before-each-step) and record the date, version and impact of changes.

Read `changes-2026-12-19.md`. Under `anytoolai-html/`, compare the rendered `pages.html`, `tools/index.html`, `tools/ai/index.html`, `index.html?home=c` and `tools/catalog/index.html`. Use the approved ticket for exact Russian strings and the mockup message resources for workflow descriptions. Keep the agreed 10–40 second wording as copy. Measurements cover only three tools.

Follow the [root guide](../../../AGENTS.md), [web guide](../../../apps/web/AGENTS.md), [architecture](../../../ARCHITECTURE.md), [RU journey](../../product/ru-mvp.md), [contours](../../architecture/contours.md), [Bundle 3](../../design-system/bundle3/README.md), [coding conventions](../../engineering/CODING_CONVENTIONS.md), [delivery workflow](../../engineering/AGENT_WORKFLOW.md) and [testing strategy](../../engineering/TESTING.md). Read the applicable installed Next.js guides before coding.

### Copy styles from the design source in both steps

The extracted December 19 archive is under `anytoolai-2026-12-19 (2) (1)/anytoolai-2026-12-19/` in the `runtime-research` workspace, outside this worktree. Use the HTML pages above to identify the actual selectors in `anytoolai-html/assets/css/base.css` and `components.css`. Consult `tokens.css` to resolve design variables.

- Copy the applicable CSS declarations, values, interaction states and responsive rules directly into the corresponding Portal styles wherever possible. Keep matching Portal rules in place. Use screenshots to verify the result, never to estimate values available in the source.
- Start with the task rail, product grid, cards and collection in Step 1, then the navigation, mobile menu, footer and workshop links in Step 2. Compare computed styles at both target sizes when the result differs.
- Limit adaptations to Portal markup, existing Bundle 3 tokens, agreed behavior, accessibility and responsive fit. Keep the Portal font loader and generated tokens. Do not import entire mockup stylesheets, duplicate existing component rules or introduce another palette.

### Verified baseline and reuse

Prior guest research on DEV-1070(`3d054854`) covered RU and EN in Chromium at 1280 x 600 and 390 x 844. Home C and the catalog exposed all six descriptions. Both proposed routes returned 404. The local commercial API exposed five products without configured LBX offers. Document Summary remained accessible when its API lookup returned 404. Repeat relevant checks on the new revision. See the [stage 1.2 review](../../engineering/evidence/DEV-1070/review.md).

| Existing implementation under apps/web/src | Decision |
|---|---|
| `features/catalog/presentation.ts` | Keep the ordered tools registry as the single source of product identity, membership, icons and accents. |
| `ToolCatalog`, `ToolExample`, `CatalogPreview` | Share the localized card composition and follow scoped message delivery. Keep search, filtering and commercial status on discovery surfaces. |
| `TaskNavigation`, `ProductGrid`, `ProductCard` | Reuse the existing buttons, responsive grid, focusable articles and highlight prop. |
| `Welcome` | Share the existing numbered workflow presentation and freelancer translations. Preserve both catalog calls to action. |
| `SiteShell`, `HeaderNavigation`, `Footer` | Extend the existing responsive navigation and language handling. |
| `createLocalizedMetadata`, `@/i18n/navigation` | Preserve the configured metadata origin, language alternates and localized destinations. |

## Step 1 — Deliver both workshop pages

**Outcome.** Both localized routes work directly with complete content, accessible selection and existing product destinations.

### Page composition and data flow

Add two thin App Router pages under `app/[locale]/workshops` following the Welcome route pattern. Render one shared implementation through the catalog feature's public entry point. Filter the ordered registry by its existing workshop field. Derive tasks, cards and workflow steps from that same subset. Keep icon components inside the rendering boundary.

| Task meaning | Product ID | Workshop |
|---|---|---|
| Analyze a brief | `brief_decoder` | Freelancer |
| Write a proposal | `proposal_ai` | Freelancer |
| Write to a client | `client_update_writer` | Freelancer |
| Deliver the work | `acceptance_builder` | Freelancer |
| Summarize a document | `document_summary` | AI |
| Improve a prompt | `prompt_optimizer` | AI |

1. Render the approved heading and introductory copy for each workshop.
2. Render the task question and one icon button per tool with TaskNavigation. Allow wrapping on wide screens and two buttons per row on phones.
3. Render the All Tools heading and existing card design. Retain the icon, name, subtitle, purpose, compact example and one accessible Open link. Align actions across each row. Show two columns on desktop and one on phones.
4. Extract the complete freelancer collection from Welcome and reuse its heading, lead, numbering, icons, product links and descriptions. Add the two-step AI collection using the same presentation. Explain extracting key facts, numbers and tasks, then using the summary as prompt context. Users transfer material manually and may use either tool independently. Stack steps on phones.

Keep Bundle 3 tokens, existing discovery-page layout and cookie notification in normal flow. Omit workshop labels on the workshops themselves. Keep search, filters, prices, usage, modes, mock indicators and catalog status out of the workshop grid. Do not fetch products to build it.

### Interaction and destinations

- Store a single selected product ID in the workshop client component. On every click, tap, Enter or Space activation, including repeated selection, focus its article with `preventScroll` and call `scrollIntoView` with start alignment. Run focus and scrolling directly on activation so repeated selection works.
- Reuse the existing card scroll margin. The observed 80 px margin produced about 15 px clearance under the sticky header. Avoid adding a second offset. Verify heading and outline visibility at the target sizes.
- Apply the highlight only to the selected article. The next Tab reaches its Open action. Disable smooth scrolling and highlight animation under reduced motion while retaining visible selection and focus.
- Keep all products visible. Do not open a product on task activation or create fragments, query parameters, history entries or persistent selection. Reloading and switching language may clear selection.
- Link both the card action and workflow product name to the same localized `/products/[product]` route used by Home C for both session states. Preserve catalog return navigation, the provisional `document_summary` key and the exact `/[locale]/products/prompt_optimizer` address without query or fragment.

### Localization and metadata

Reuse Catalog workshop names and product messages. Add remaining messages to all seven dictionaries with matching ICU contracts. Restrict client message delivery to needed namespaces. Use localized workshop names for page titles alongside the existing canonical and alternate metadata helper. Cover en, fr, it, de, es, ru and pt. The pt route retains pt-BR language metadata.

### Verification

Create `Workshop.test.tsx` for membership, order, translated content, workflow links, single selection and repeated activation. Add `workshops.spec.ts` with existing Portal fixtures for direct entry, focus, sticky-header clearance, keyboard, touch, reduced motion and unchanged URLs. Verify stable composition with missing products and offers. Keep existing search, category restoration and Welcome behavior covered.

Before handing off Step 1, run the [mobile acceptance checks](#browser-and-visual-acceptance) on both direct workshop routes in RU and EN at 390 x 844. Capture the full first card including Open without scrolling after dismissing the cookie notice. On a fresh visit verify the notice leaves actions unobstructed.

Run from the repository root with prepared dependencies and an isolated browser stack.

```bash
node --test apps/web/tests/i18n-contract.test.mjs
npm --workspace @anytoolai/web run test:components -- tests/components/Workshop.test.tsx tests/components/ToolCatalog.test.tsx tests/components/DiscoveryControls.test.tsx
npm run test:boundaries:web
npm run typecheck:web
npm run lint:web
npm run test:e2e -- workshops.spec.ts
```

**Proposed commit**

`DEV-1071 - Add localized freelancer and AI workshops with accessible task navigation`

### AI execution prompt

```text
Implement only Step 1 of DEV-1071 in the payments-portal DEV-1071 worktree.
Read docs/exec-plans/active/DEV-1071-implementation-plan.md, especially
Baseline and implementation decisions and Step 1. Verify the working tree
and latest published DEV-1070 result including DEV-1068. The updated
baseline is 8846e4e4. Preserve predecessor fixes and unpublished work.
Defer dependent changes if the required baseline is unavailable.

Read DEV-1071, the December 23 decisions in DEV-1042, root and apps/web
AGENTS.md, ARCHITECTURE.md, docs/DESIGN.md, Bundle 3, engineering conventions,
testing guidance and the applicable installed Next.js docs. Check DEV-1039
workshop references and subsequent decisions.

Follow the plan's CSS copying instructions. Copy applicable rules and
breakpoints from the supplied HTML/CSS source, preserving matching Portal
styles. Use screenshots to verify the result.
Build both public localized workshop routes using one catalog feature.
Reuse presentation.ts, ToolCatalog card composition, ToolExample,
TaskNavigation, ProductGrid, ProductCard and the Welcome workflow.
Preserve the ordered four-plus-two registry, approved copy, seven locales
and localized metadata. Implement repeatable selection with one highlight,
article focus, sticky-header clearance, reduced motion and next Tab on Open.
Keep the URL stable and preserve the list. Never launch tools or request
commercial data to compose workshops. Keep all six localized product
destinations for both session states. Leave global entry points to Step 2.
Preserve backend, authentication, billing and API contracts.

Add Workshop.test.tsx and workshops.spec.ts. Run Step 1 checks in authorized
environments. Before handoff verify both RU and EN workshops at 390 x 844:
the full first card and Open fit without scrolling with the notice dismissed,
and the first-visit cookie notice does not cover actions.
Investigate discrepancies first. Resolve issues within the
approved scope, fix introduced regressions and rerun affected checks.
If a decision needs clarification, explain the evidence and requested
decision, pause affected work and continue independent work.

Follow the user's local verification and data rules. This prompt grants
no permission for installation, staging, commits, push, branch changes,
merge, rebase, changes to other worktrees or mutations in real external
or production systems. Report behavior, files changed, passed, failed and
unrun checks, reasons, acceptance impact, limitations and manual QA.
```

## Step 2 — Connect navigation and complete the discovery journey

**Outcome.** Every approved entry point opens the correct localized workshop at its beginning, including repeated navigation to the current workshop.

### Header and mobile menu

- Add the freelancer and AI workshop links in that order between the logo and Blog. Define locale-neutral workshop paths in `shared/ui/navigation-links.ts`. Pass the existing translated workshop names from SiteShell to HeaderNavigation without importing feature internals into shared UI.
- Mark the current workshop with `aria-current="page"` and visibly distinguish it at rest in both the desktop header and mobile menu. Use the color from `.site-nav__link[aria-current="page"]` in `assets/css/components.css` with the equivalent Portal text token. Underline the current workshop name so its state is also visible without color. Preserve the separate keyboard focus outline.
- Give mobile links room for complete translated names. Preserve menu dismissal on navigation and keyboard focus exit. Escape closes the menu and returns focus to its toggle. Preserve dialog focus handling and the distinction between dialog and menu dismissal.
- Retain the localized home logo, language switching, guest login, authenticated account access and the fixed [Blog destination](https://anytoolai.ru/ru/blog). Keep Subscription and All Tools outside the header.
- Use locale-aware links. On ordinary activation of an already-current workshop link, close the menu, focus the workshop heading, clear selection on heading focus and scroll to the page start. Keep modified clicks and new tabs working. Use the same return-to-start behavior in the footer.

### Footer and discovery cards

- Insert both workshop links after All Tools and before Blog in the footer. Preserve other links, company details, contacts and Russian legal destinations.
- Make each workshop label above the existing Home C and catalog cards an independent link through the optional workshop slot. Keep the product action separate. From filtered results, omit category, search and selected-card state from workshop destinations.
- Preserve both Welcome calls to action and product description navigation. Update only affected as-built journey documentation after behavior is implemented.

### Verification

Extend HeaderNavigation, CatalogPreview, ToolCatalog, HeaderAccount and LocaleSwitcher coverage as applicable. Update browser assertions assuming Blog is the only primary link or the first link after opening the menu. Test all six labels on each discovery surface, filtered entry, current-page navigation, mobile Escape, landscape keyboard navigation, long account labels and language switching. On both routes verify that only the current workshop link in each menu carries `aria-current="page"` and has a visible underline and the active text color without hover or focus. Check that the focus outline remains visible on the current link. Preserve the predecessor regression checks for dialog focus and restored filter visibility.

```bash
npm --workspace @anytoolai/web run test:components
npm run test:boundaries:web
npm run typecheck:web
npm run lint:web
npm run docs:check
npm run architecture:check
npm run build:web
npm run test:e2e -- workshops.spec.ts header-responsive.spec.ts catalog-preview.spec.ts locale-routing.spec.ts public-routes.spec.ts auth-keyboard.spec.ts
```

**Proposed commit**

`DEV-1071 - Connect workshops to Portal navigation and discovery cards`

### AI execution prompt

```text
Implement only Step 2 of DEV-1071 in the payments-portal DEV-1071 worktree.
Read docs/exec-plans/active/DEV-1071-implementation-plan.md, especially
Baseline and implementation decisions, Step 2 and Final Verification & Review.
Verify Step 1 on the latest DEV-1070 result including DEV-1068. The
updated baseline is 8846e4e4. Check both workshop routes and selection before integrating.
Preserve predecessor fixes and unpublished changes. Defer dependent work
if prerequisites are missing.

Read DEV-1071, December 23 decisions in DEV-1042, root and apps/web
AGENTS.md, docs/AGENTS.md for documentation, ARCHITECTURE.md,
docs/DESIGN.md, Bundle 3, engineering guidance and installed Next.js docs.

Extend SiteShell, HeaderNavigation, Footer, navigation-links and the
existing catalog card composition. Reuse Catalog workshop names and
@/i18n/navigation. Add freelancer then AI before Blog in the header and
after All Tools before Blog in the footer. Follow the CSS copying instructions
for navigation and links. Use the active text color from components.css
and underline the current workshop name. In the desktop header and mobile
menu, verify aria-current="page", color and underline at rest on only the
current workshop link. Keep the keyboard focus outline visible.
Preserve logo, language switching, guest login, authenticated account
controls, keyboard and Escape behavior and the fixed Blog URL. Keep full
mobile labels readable. Do not add Subscription or All Tools to the header.

Make each workshop label on Home C and the catalog an independent localized
link. Enter at the top without category, search, fragment or selected card.
Re-entering the current workshop clears selection and returns to its start.
Preserve Welcome actions, product routes, authentication, commercial
behavior, API and legal content. Leave future detail and workspace work
out of scope.

Update affected journey documentation and component/browser coverage.
Run Step 2 checks and final verification in authorized environments.
Follow Real local integration. Prefer the DEV-1071 web app on free port
3000 with the shared development API on 31074. Use an authorized proxy
only as a fallback. Verify the served checkout and browser API access
before claiming integrated acceptance.
Investigate failures first, fix regressions caused by this step and
rerun affected checks. Resolve routine discrepancies within approved
contracts. If clarification is required, explain the evidence and decision
needed, pause affected work and continue independent work.

Follow the user's data and verification rules. This prompt grants no
permission for installation, staging, commits, push, branch changes,
merge, rebase, changes to other worktrees or mutations in real external
or production systems. Report behavior, files changed, verification evidence,
passed, failed and skipped checks, reasons, acceptance impact, limitations
and remaining manual QA.
```

## Final Verification & Review

### Acceptance matrix

| Acceptance criterion | Step | Evidence required |
|---|---|---|
| Both direct routes and every approved entry point | 1–2 | Guest navigation, twelve card labels, filtered results and repeated entry |
| Four and two products in stable order | 1 | Component tests, missing products and unavailable offers |
| Keyboard, touch, focus and one highlight without URL fragments | 1 | Browser assertions for all six tasks, repeated selection and reduced motion |
| Complete workflows and matching destinations | 1 | Six guest descriptions and authenticated fixture coverage |
| Seven locales, titles, canonical URLs and hreflang | 1–2 | Dictionary checks, language switching and route metadata tests |
| Responsive layout, cookie behavior and WCAG AA | 1–2 | Screenshots, automated accessibility checks and manual inspection |
| Home, catalog, workshops and connected services | 2 | Regression suite, local guest walkthrough and joint acceptance |

### Automated verification

Use prepared dependencies and the isolated worktree stack described in the web guide. Check permissions and prerequisites before `npm run repo:up`. Keep the existing shared runtime and its data separate from automated suites. Verify that the browser stack serves the correct worktree. Run the broadest supported checks, reusing valid results.

```bash
npm run check
npm run test:e2e
npm run test:e2e:react-runtime
git diff --check
git status --short --branch --untracked-files=all
```

If isolated PostgreSQL is unavailable, run `npm run check:fast` and `npm run build:web` independently and record missing coverage. The original research checkout had Next.js 16.4.2 while the manifest declared 16.4.6. Verify the new environment against its lockfile before treating results as reproducible. Dependency installation requires separate authorization.

### Browser and visual acceptance

Capture RU and EN evidence for Home C, catalog and both workshops at 1280 x 600 and 390 x 844 after fonts are ready.

- Check for horizontal page overflow, clipped actions, unreadable translations and inaccessible controls. Verify both guest and authenticated menu states.
- At 390 x 844, normal zoom, closed menu and dismissed cookie notification, the entire first workshop card including Open must fit without scrolling. On a separate first visit verify the cookie notification does not obscure any action.
- Use keyboard and touch for every task. Confirm a visible outline below the header, one highlight, repeated selection, next Tab on Open, unchanged address and reduced motion.
- Compare the six Open links and six workflow links with Home C. Open all six descriptions as a guest, including Document Summary with an API 404. Verify the return link to the catalog. Check that navigation never starts generation, transfers material, consumes quota, initiates a purchase or sends users to Kernel or an extension store.
- In a controlled signed-in session verify all six URLs and follow a destination in each workshop. Distinguish simulated session evidence from real authentication.
- Switch languages on each workshop across all seven locales. Check the localized title, canonical origin and language alternates.
- Supplement automated accessibility checks with manual focus, contrast and gradient-background inspection.

### Real local integration

From the runtime-research workspace, follow `local-runtime/README.md`.

```bash
python3.12 -B local-runtime/run.py status
python3.12 -B local-runtime/check.py
```

These commands diagnose the shared stack. `local-runtime/run.py` serves the original `payments-portal` checkout on port 30074 and configures the API on 31074. In development, [get_cors_origins](../../../apps/api/app/main.py) also allows `http://127.0.0.1:3000` and `http://localhost:3000`. `check.py` verifies the shared process directories. Its success alone cannot establish DEV-1071 acceptance.

Before integrated acceptance, the Step 2 implementer must verify both the checkout serving the pages and browser access to the real local API.

1. If the shared web process serves a different checkout, first verify that port 3000 is free. Run the DEV-1071 web app at `http://127.0.0.1:3000` with `APP_PUBLIC_BASE_URL=http://127.0.0.1:3000` and `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:31074` for that process only. If port 3000 is occupied or direct browser access is unavailable, use an authorized local reverse proxy as a fallback. Serve the DEV-1071 web app and forward `/api/` to the shared API on 31074 under one origin, using that origin for both web settings. Do not repoint or restart shared services without authorization.
2. Check the web process directory and revision, including local changes. In the browser confirm a real catalog response and repeat the guest journey from Home C and the catalog through both workshops to the six descriptions. Check the expected Document Summary API 404 separately from transport errors.
3. If no approved configuration passes both checks, report integrated acceptance as pending with the failed prerequisite. Continue isolated tests and visual checks. Keep their results separate from shared-service diagnostics and repeat the integrated journey when the prerequisite is met.

Repeat available Kernel form and PromptTune entry checks without altering existing data. The legacy browser.cjs expects obsolete catalog markup and five products. Use current browser scenarios for workshop acceptance. Record unavailable links and their impact. Real generation, payment and entitlement issuance remain outside this stage.

### Review and handoff

Compare the full DEV-1071 change set with the verified predecessor. Include untracked files in the review. Keep tested revisions, screenshots, accessibility results and limitations in the PR evidence or a separate verification report. Review Home C, catalog and both workshops together with the user before acceptance.

Stage 1.4 extends the same product descriptions with workshop backlinks and extension instructions. Stage 2.1 changes destinations for authenticated users of freelancer tools to Portal workspaces. Guests and extension users retain the description path. Preserve all six product identities.

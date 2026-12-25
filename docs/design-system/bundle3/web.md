# Bundle 3 — Public Portal and Application Layouts

Use [Bundle 3](SKILL.md) and [tokens.json](tokens.json) for all screens.
The [design handoff](../../DESIGN.md#planned-visual-direction) identifies the
mockups for each [planned screen](../../PRODUCT.md#planned-portal-redesign).
DEV-1068 step 1 changes the common theme and typography. Keep current routes,
page composition and commercial behavior until their assigned stages.

## Public shell and navigation

- Center public content within the 1160px content width plus shared gutters.
  Use 20px gutters on desktop and 16px on small phones. Keep narrower
  reading and product-detail containers where needed.
- Keep the header sticky. Allow translated links and account controls to
  wrap. Preserve reachable mobile navigation, locale and account actions.
- Use the body family for the logo, links, ordinary headings and controls.
  Keep the locale menu opaque over the page.

## Home, catalog and product detail

- Home C uses a centered 32–56px display heading at weight 900. The
  dedicated catalog uses a 32–64px heading and a shorter introduction. Both share search, task
  filters, a result count and the six compact cards.
- Link the workshop label above each discovery card. Align Open actions across
  each row and stack the two columns at 860px. Show the full example in
  details alongside available commercial information. Use the same formatted
  sample for each tool in the compact and expanded views. Keep the cookie
  notice in the document flow above discovery pages and known tool details.
- At 1100px and below, group both workshops, Blog, language and account
  actions under the menu button. Use the primary text color and an underline
  for the current workshop. Keep the linked logo and keyboard focus outline
  visible. Separate working destinations from the legal links in the footer
  and stack the columns at 760px. About
  includes a static Brief Decoder input and result, three numbered steps
  and four project cards that lead to the existing product details.

## Account and authentication

- Preserve the 220px dashboard rail beside a flexible workspace. Keep
  account identity secondary to the product workspace and let long
  identifiers wrap. Pair selected and status colors with explicit state.
- Preserve unavailable, unknown and not-ready states. Demo offers,
  subscriptions and usage do not establish live data.
- Keep inline forms on card surfaces and dialogs on opaque raised surfaces.
  Preserve existing authentication, recovery and focus behavior.

## Responsive and accessible behavior

- At 860px or earlier when content needs it, collapse product/detail grids to
  one column and move rail content above the workspace. Use about 20px mobile
  workspace padding. At 520px, stack/full-width actions where necessary.
- Permit wrapping and avoid horizontal overflow for translated text, legal
  content and account identifiers. Keep logical reading/focus order.
- Compact visual controls must still have usable touch targets, semantic labels,
  keyboard operation and a clear focus outline. Dialog focus behavior is required.
- Use `textSecondary` for readable small metadata and section labels. The
  mockup's tertiary color maps to `textDisabled` for disabled/decorative uses;
  it is not permission for low-contrast ordinary text.
- Keep WCAG AA text/control contrast and pair state colors with text/icons.
  Follow the [control and error token rules](SKILL.md#visual-identity-and-surfaces)
  and check each state against its rendered background.
- Use the [shared font loaders](../../../apps/web/src/app/fonts/index.ts)
  and [font delivery rules](../../DESIGN.md#font-delivery). Verify
  Latin and Cyrillic rendering in the browser. Keep remote CSS imports
  out of the application.

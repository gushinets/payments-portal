---
name: anytoolai-bundle3-design
description: Apply the shared DEV-1068 Bundle 3 theme to Portal UI and preserve the product behavior assigned to each screen.
---

# AnyToolAI Bundle 3 Design System

Read the [design handoff](../../DESIGN.md#planned-visual-direction) and
[product scope](../../PRODUCT.md#planned-portal-redesign) for the current
delivery stage. Existing and redesigned pages share one theme. Keep the
current composition and behavior until the corresponding screen ticket.

Use [tokens.json](tokens.json) as the sole source of values. Refresh CSS
with `npm run generate`. Preserve existing aliases. Keep demo data and
mockup stylesheets out of Portal.

## Visual identity and surfaces

- Use the dark indigo page gradient, indigo primary action and teal highlights.
  Layer translucent `surfaceCard`, `surfaceHover` and `surfaceActive` over the
  page. Check contrast on the resulting background, including nested panels.
- Use opaque `surfaceRaised` and raised elevation for dialogs, the locale
  menu and cookie banner. Keep sticky navigation opaque.
- Reserve `border` for decorative grouping. Use translucent `borderControl`
  for shared fields, search and secondary buttons. Use opaque `borderStrong`
  for selected tabs, existing form inputs and other boundaries that need
  stronger contrast. Keep `focus` for keyboard outlines.
- Use `error` for invalid field borders and icons, and for text on
  `errorBackground` in error notices and resting danger buttons. Use
  `errorText` for field error messages and for shared danger buttons on
  `errorHover`. Danger buttons use `errorControlBorder`.
- Use `accentSecondaryText` for small accented labels and the six product
  accents for product identity. Pair status colors with explicit labels or icons.
- Use the four-pixel spacing scale, shared radii, elevation and motion tokens.
  Keep hover changes restrained and respect reduced motion.

## Typography

- Large display headings use Cabinet Grotesk Black with local Noto Sans
  then DM Sans fallbacks. Reserve the display stack for hero text.
- Use DM Sans for ordinary headings, body, logo and controls. Noto Sans
  covers Cyrillic. Use DM Mono at 400 or 500 for technical values.
- Use the generated type scale from label to display. Retain readable
  fallbacks, all seven locales and basic Cyrillic U+0400 through U+045F.
  Follow the [font delivery rules](../../DESIGN.md#font-delivery).

## Components

- Primary buttons use the accent gradient and dark foreground. Secondary
  buttons have a strong outline. Inputs use a dark fill and visible labels.
- Use card elevation and a thin decorative border for grouped content.
  Preserve semantic links and buttons, including keyboard focus.
- Keep legal text at a comfortable reading width with semantic headings,
  tables and readable line height. Respect existing content ownership.

## Accessibility and responsive behavior

- Use semantic elements and labels before test-only attributes.
- Preserve visible keyboard focus and logical focus order; use a visible
  outline with spacing from the focused control.
- Keep WCAG AA contrast: at least 4.5:1 for normal text, 3:1 for large text and
  essential control/state indicators. `textDisabled` is only for disabled or
  decorative content; use `textSecondary` for readable small labels/metadata
  instead of blindly copying the mockup's low-contrast tertiary text.
- Do not encode state by color alone.
- Keep controls keyboard usable and touch targets sufficiently large even when
  their visual treatment is compact; honor reduced-motion preferences.
- At 860px or earlier if content needs it, multi-column layouts collapse to one
  column and the dashboard rail becomes supporting content above the workspace.
- At 520px, actions become full width where necessary.
- Preserve navigation access, text zoom and wrapping on small screens; do not
  copy the mockup's inaccessible clickable divs or hidden mobile navigation.
- Validate desktop and mobile screenshots plus automated accessibility checks.

## Prohibited patterns

- Page-local palettes or a parallel theme/token authority
- Applying a visual treatment outside the approved scope of a screen
- Unapproved replacement font identities or new remote CSS font imports
- Excessive brand/status decoration, heavy shadows or blur on every surface
- Unverified provider, tariff, subscription, access, usage or legal facts
- Missing hover, focus, loading, disabled, or error states

Read [web.md](web.md) for layout details and
[PROMPT_SNIPPET.md](PROMPT_SNIPPET.md) for the short task preamble.

# AnyToolAI Bundle 3 Prompt Snippet

Before Portal UI work, read [DESIGN.md](../../DESIGN.md),
[SKILL.md](SKILL.md) and [web.md](web.md). Choose the scope of the ticket.

- **DEV-1041 and its delivery tickets** — follow the
  [planned product scope](../../PRODUCT.md#planned-portal-redesign) and
  [archive and UI Kit](../../DESIGN.md#planned-visual-direction). Use the new
  layout and visual references for the affected screens. The current navigation,
  pricing placeholder and purchase-led cabinet are due to change.
- **Maintenance of unchanged screens** — preserve the ANY-539 baseline,
  including navy panels, amber primary actions and Manrope.

Keep Bundle 3 as the shared system. Use [tokens.json](tokens.json) as the
only token source and `npm run generate` for CSS changes. Never copy the
archive's CSS or remote font imports. Verify Latin and Cyrillic rendering,
all seven locales, WCAG AA contrast, keyboard focus, semantic controls,
touch targets, responsive layouts, reduced motion and explicit state labels.

Preserve existing links, sessions, legal text, payment and access checks.
Use real product, offer and account data. Check visibility, launch and
purchase separately. Preserve unavailable states when evidence is missing.
Include desktop and mobile screenshots and accessibility results with UI changes.

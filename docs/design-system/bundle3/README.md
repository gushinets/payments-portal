# AnyToolAI Bundle 3 Design System

Bundle 3 is the single design system for public pages, authentication and
the cabinet. Start with the [design entry point](../../DESIGN.md) and the
[web agent guide](../../../apps/web/AGENTS.md).

- **DEV-1041 redesign** — use the [planned visual direction and UI Kit](../../DESIGN.md#planned-visual-direction)
  and [product requirements](../../PRODUCT.md#planned-portal-redesign). Evolve
  the shared system in place as screens migrate.
- **Current UI** — DEV-1068 establishes indigo and teal, layered surfaces,
  local DM Sans, Noto Sans and DM Mono, and the temporary Cabinet Grotesk
  exception. See the [as-built handoff](../../product/ru-mvp.md) for
  existing behavior.

## Canonical files

- [SKILL.md](SKILL.md) — visual, component and accessibility rules.
- [PROMPT_SNIPPET.md](PROMPT_SNIPPET.md) — short instructions for UI tasks.
- [web.md](web.md) — layout rules for [apps/web](../../../apps/web/).
- [tokens.json](tokens.json) — the only machine-readable token authority.

Run `npm run generate` to refresh
[generated token CSS](../../../apps/web/src/app/tokens.generated.css) through
the existing [repository generator](../../../scripts/repo.py). Preserve
consumer aliases. Never hand-edit generated CSS or introduce page-local
palettes. The archive supplies visual references only.

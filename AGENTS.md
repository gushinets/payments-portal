# Agents Guide

This file is the repository map, not the full manual. Load only the linked
document that applies to the current task.

## Instruction priority

1. Current user request.
2. This file and any narrower `AGENTS.md` in the affected subtree.
3. The authoritative document listed below.
4. Other repository documentation and examples.

## Sources of truth

- [README.md](README.md) — setup and canonical commands.
- For a local purchase test that expects paid access, follow the
  [local purchase checklist](docs/engineering/ANY-709-billing-runbook.md#local-purchase-through-paid-access)
  before startup.
- [ARCHITECTURE.md](ARCHITECTURE.md) — current boundaries and dependency rules.
- For all new billing work, follow this target authority chain in order:
  1. [ADR 0005](docs/architecture/decisions/0005-external-billing-boundary.md)
     — canonical ownership/precedence and the precise dated ticket decisions;
  2. [External Billing Boundary Design](docs/superpowers/specs/2026-09-15-external-billing-boundary-design.md)
     — the accepted commercial boundary and implementation baseline;
  3. [Portal ↔ Kernel Access Contract Design](docs/superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md)
     — the accepted paid-access and quota wire-contract baseline.
  4. [Live-source commercial admission amendment](docs/superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md)
     — accepted on 2026-10-20; narrow source-catalog/new-sale supersession.
     The baseline bodies are preserved; ADR 0005 links the later ANY-709
     decisions. Subscription trust and AccessSnapshot
     remain unchanged; see [the runbook](docs/engineering/ANY-709-billing-runbook.md).
- [docs/PRODUCT.md](docs/PRODUCT.md) — current scope and the
  [planned DEV-1041 redesign](docs/PRODUCT.md#planned-portal-redesign).
- [docs/architecture/contours.md](docs/architecture/contours.md) — contour
  isolation and country membership.
- [docs/architecture/region-resolver-contract.md](docs/architecture/region-resolver-contract.md)
  — planned Region Resolver consumer rules.
- [docs/architecture/payment-providers.md](docs/architecture/payment-providers.md)
  — historical characterization of the physically removed Portal-managed
  direct-provider boundary; not target external-billing guidance.
- [docs/architecture/billing-authority.md](docs/architecture/billing-authority.md)
  — historical/superseded reference only; not current-state or target authority.
- [docs/architecture/payment-portal-data-model.md](docs/architecture/payment-portal-data-model.md)
  — authoritative current as-built schema reference.
- Superseded billing ADRs and retained billing execution plans are historical or
  migration references only. They do not define new target behavior.
- [docs/product/ru-mvp.md](docs/product/ru-mvp.md) — implemented `ru` journey
  and pages.
- [docs/DESIGN.md](docs/DESIGN.md) — Bundle 3 rules and
  [redesign mockups and UI Kit](docs/DESIGN.md#planned-visual-direction).
- [docs/SECURITY.md](docs/SECURITY.md) and
  [docs/RELIABILITY.md](docs/RELIABILITY.md) — operational constraints.
- [docs/engineering/AGENT_WORKFLOW.md](docs/engineering/AGENT_WORKFLOW.md) —
  required delivery and evidence loop.
- [docs/engineering/TESTING.md](docs/engineering/TESTING.md) — test levels,
  isolated PostgreSQL lifecycle, workers, coverage and verification evidence.
- [docs/engineering/CODING_CONVENTIONS.md](docs/engineering/CODING_CONVENTIONS.md)
  — coding conventions for new and changed code.
- [docs/exec-plans](docs/exec-plans/) — active plans, completed plans, and debt.

## Neighboring project

Read the [Platform Kernel integration map](docs/integrations/platform-kernel.md)
for identity, scope, product/metric identity, paid-access or cross-app journey
changes. It records actual peer implementation, target contracts and the
cross-repository change workflow under the sources of truth above.

## Repository map

- `apps/web` — Next.js Payment Portal UI. Current routes are the `ru` contour.
  Read `apps/web/AGENTS.md` before UI work.
- `apps/api` — FastAPI service. Read `apps/api/AGENTS.md` before backend work.
- `docs/legal/<contour>` — versioned customer-facing legal source. The only
  existing tree is `docs/legal/ru`. Do not edit without explicit legal-content
  authorization.
- `docs/design-system/bundle3` — canonical web design reference and tokens.
- `scripts/repo.py` — setup, isolation, checks, generation, and observability.

## Non-negotiable rules

- The implemented product surface remains the `ru` contour until a ticket
  enables another contour. Do not ship `eu` or `us` product surface without
  that ticket.
- Domain architecture is multi-contour. Do not document or encode CloudPayments
  or `ru` as the only possible billing integration or contour.
- A direct payment provider and an external billing system are different
  boundaries. Do not model external billing as another
  `PaymentProviderAdapter`. The CloudPayments/direct-provider implementation
  has been physically removed.
- A production instance serves one contour. It must not persist other contours'
  base URLs, users, or legal records, and must not call another contour's API.
- Region Resolver is a separate repository. This portal may know only that
  resolver origin, as a planned client. Do not implement the resolver here.
- Platform Kernel changes belong to `gushinets/anytoolai-platform`.
- External Billing is never a `PaymentProviderAdapter` and is never registered
  in `PaymentProviderRegistry`. Both direct-provider abstractions are removed;
  do not recreate them for external billing.
- Do not restore CloudPayments/direct-provider runtime or the removed Portal-
  owned `Product`, `Plan`, `Order`, `Payment`, `Subscription`, `Entitlement`,
  or trial authority.
- Legacy documents cannot override ADR 0005, the accepted design baselines,
  the live-source amendment or the precise ticket decisions linked by ADR 0005.
  Do not add periodic source-catalog mirrors or catalog-age admission.
  Discover enabled products through [configured sources](docs/contracts/product-backend-api/README.md#implemented-step-11-technical-sources-and-history)
  and read selected current LBX offers. Immutable history stays in PostgreSQL.
- Provider-independent clean pre-production cleanup may precede Phase 0.
  Provider-dependent LBX production semantics, paid-access derivation, Widget
  behavior, and launch remain gated on Phase 0 PASS under `ANY-504`.
- Paid access is never granted from a browser return, Widget callback, webhook,
  outbound request success, or payment state alone. Target derivation follows
  the authoritative-fact rules in the accepted external-billing design.
- Never collect card data or log secrets, authorization headers, raw tokens, or
  unredacted payment fields.
- Legal pages are drafts; do not present them as legally approved.
- Preserve Bundle 3 and its [current DEV-1068 theme](docs/DESIGN.md#current-baseline).
  For DEV-1041 screen migrations follow the planned product and design sections above.
- Add tests when behavior changes and use PostgreSQL tests for migration logic.
- Apply the [internal-contract rules](docs/engineering/CODING_CONVENTIONS.md#internal-contracts)
  to new/materially changed contracts and affected producers/consumers: concrete
  consumed structures, one symbolic vocabulary owner and validation at actual
  boundaries. Existing debt is not permission for new raw states or a reason
  for unrelated migrations; keep changes proportionate.
- Assess coverage before editing. For bugs, establish a failing regression
  before the fix; for behavior-preserving work, record characterization evidence.
- Engineering artifacts are English. Customer legal source lives under
  `docs/legal/<contour>/`. Customer-facing UI uses that contour's locale.
- Do not hand-edit generated files; run `npm run generate`.

## Canonical verification

```bash
npm run check:fast
npm run check
```

Use the smallest relevant check during iteration. Before handoff, run the
broadest check supported by the local environment and record any skipped check;
reuse still-valid evidence when code, environment and scope are unchanged.
Append `-- --coverage` for single-pass API-fast/component coverage. See the
[Testing Strategy](docs/engineering/TESTING.md) for PostgreSQL prerequisites,
four-process defaults, serial diagnosis and browser scope.

## Pull requests

Use `DEV-<number> - <summary>` or `ANY-<number> - <summary>` for every PR.

```text
DEV-1043 - Align Portal documentation and PR validation
```

Use an existing ticket. In the [PR template](.github/pull_request_template.md),
include exactly one full Linear URL in a single visible `## Linear issue`
section. Match the title's prefix and number. Prepare evidence for human merge
approval.

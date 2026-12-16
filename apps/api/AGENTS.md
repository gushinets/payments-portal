# API Agent Guide

Read the root `AGENTS.md`, `ARCHITECTURE.md`,
[contours](../../docs/architecture/contours.md), and the
[API section of coding conventions](../../docs/engineering/CODING_CONVENTIONS.md#api--python)
before backend work.

For new billing work, follow the target authority chain before consulting any
retained billing document:

1. [ADR 0005](../../docs/architecture/decisions/0005-external-billing-boundary.md),
   including its exact dated ANY-504 decision references.
2. [External Billing Boundary Design](../../docs/superpowers/specs/2026-09-15-external-billing-boundary-design.md)
3. [Portal ↔ Kernel Access Contract Design](../../docs/superpowers/specs/2026-09-15-portal-kernel-access-contract-design.md)
4. [Accepted live-source admission amendment](../../docs/superpowers/specs/2026-10-15-live-source-commercial-admission-design-amendment.md)

Operational commands are in the [billing runbook](../../docs/engineering/ANY-709-billing-runbook.md).
For a local purchase test that expects paid access, follow the
[local purchase checklist](../../docs/engineering/ANY-709-billing-runbook.md#local-purchase-through-paid-access)
before startup.

The [payment-provider document](../../docs/architecture/payment-providers.md)
is historical characterization of the physically removed direct-provider
boundary, the
[billing-authority document](../../docs/architecture/billing-authority.md) is
historical/superseded only, not current-state or target authority, and the
[data-model document](../../docs/architecture/payment-portal-data-model.md) is
the authoritative current as-built schema reference. None overrides the target
authority chain or defines later external-billing runtime behavior.

## Conventions

- JSON request bodies and ordinary JSON responses use Pydantic models; response
  schemas are exposed as named OpenAPI components. The architecture test
  rejects active ordinary JSON success responses without a named component,
  explicitly covers readiness `503`, and keeps metrics outside OpenAPI. There
  is no legacy untyped-route escape list.
- Follow the [internal-contract rules](../../docs/engineering/CODING_CONVENTIONS.md#internal-contracts):
  declare consumed shared/nested shapes, validate external or consumed retained
  data once at its owner, and preserve types inward. Genuine maps, opaque
  retained requests and necessary broad-data seams need an owner, consumer and
  reason; known-key objects are concrete contracts.
- New or changed errors use `detail: {"code": "..."}`. Finite vocabularies and
  all Portal-owned model status/state fields use owning enums, including
  singleton states without transitions. Textual Python vocabularies use
  `StrEnum`; numeric vendor protocols retain Integration-owned symbols.
  Persisted Python attributes
  reuse `app.models` and `PersistedEnumType`; physical evolving status columns
  remain `TEXT`/`VARCHAR`. Review defaults, writes, branches, queries, SQL and
  serialization; preserve compatibility and existing transaction ownership.
- Keep construction proportional to repeated invariants and apply the ratchet
  to affected contracts/consumers. Do not add speculative factories or
  revalidate trusted internal calls; bounded exceptions and unresolved owner
  decisions follow the detailed conventions.
- New or materially changed Python functions and methods must have explicit
  parameter and return annotations. Untouched code does not require a typing
  sweep.
- Do not invent fallback domain values. One module owns a given state
  transition.

## HTTP API contract authority

For the Portal web boundary, the backend is the authority for HTTP request and
response wire contracts and the OpenAPI schema. The durable chain is:

```text
FastAPI/Pydantic
  → app.openapi()
  → docs/generated/openapi.json
  → generated TypeScript wire contracts in apps/web/src/generated/api-contracts/
  → shared API transport trust boundary
  → feature/UI adapters and view state
```

Future Portal-owned web-consumed APIs must use backend Pydantic request/response
models, durable named OpenAPI components, repository generation, and generated
TypeScript wire contracts consumed through the shared transport trust boundary.
Pydantic/FastAPI remains the runtime validation authority; frontend TypeScript
provides compile-time ownership and trusts same-service successful JSON once.
Do not invent a frontend wire contract when the backend API or suitable named schema
is missing, generation cannot faithfully generate the required TypeScript
shape, the frontend would redefine wire meaning, the data belongs to External Billing or Platform
Kernel, or a transport/auth redesign is required. See the
[HTTP API contract authority](../../ARCHITECTURE.md#http-api-contract-authority)
section for the complete ownership, error, observability, and 4F handoff rules.

## Boundaries

These are logical responsibilities; current physical packages are transitional
and do not yet map one-to-one to every layer:

- **Presentation** owns HTTP, webhook, CLI, and job entrypoints and delegates to
  Application use cases.
- **Application** owns use-case orchestration, transaction boundaries,
  idempotency, recovery, and normalized internal contracts.
- **Domain** owns business invariants, valid transitions, and entitlement
  rules without transport, vendor, or persistence dependencies.
- **Persistence / Infrastructure** owns database mechanics used by Application,
  not billing or entitlement decisions.
- **Integrations** own external protocols, authenticity checks, parsing,
  redaction, vendor vocabularies, and normalization, not a second local state
  machine.
- **Core / Composition** owns shared infrastructure and concrete wiring, not
  business logic.

Domain modules must not import routers or external integrations. Raw external
payloads must be authenticated or verified, validated, redacted, and
normalized at the owning Integration boundary. CloudPayments, the direct-
provider adapter/registry, and the Portal-owned
`Product`/`Plan`/`Order`/`Payment`/`Subscription`/`Entitlement` runtime are
physically removed. An external billing system is a distinct boundary; do not
recreate those abstractions for it.
Provider-independent clean pre-production cleanup may precede Phase 0;
provider-dependent LBX production semantics and paid-access derivation remain
Phase 0 gated under `ANY-504`.

## Tooling

The API uses uv `0.12.7`, with `apps/api/pyproject.toml` and
`apps/api/uv.lock` as its dependency source of truth. Repository tooling
explicitly selects the repository-root `.venv`; do not create `apps/api/.venv`
or require shell activation. Use the root npm aliases for dependency and API
operations.

PostgreSQL tests use the current worktree's test server. Start it with
`make test_db_up` on Unix/WSL or `python scripts/repo.py test-db up`, then run
the PostgreSQL or complete API test alias and stop it with the matching
`make test_db_stop` or `python scripts/repo.py test-db stop` command. PostgreSQL
defaults to four processes; use `npm run test:api:postgres -- --workers 1` for
serial diagnosis. pytest owns each process's scenario/template databases.
Follow the [Testing Strategy](../../docs/engineering/TESTING.md) for configuration,
RAM requirements, ownership, fixtures/factories and the cheapest suitable test
level; it is the detailed authority for test execution.

## Safety

- Target paid access changes only from the authoritative sources
  permitted by ADR 0005 and the accepted designs; a browser return, Widget
  callback, webhook, outbound request success, or payment state alone is not
  access authority. Direct product links, live catalog reads, account Widget,
  accepted purchases and request-driven financial preparation/recovery are
  implemented. ANY-715 implements embedded polling, scoped inventory and audited
  recovery. The ANY-951 first-activation receiver is disabled by default and
  advances the existing reconciliation queue when enabled. Historical receipts
  stay inert. See
  [billing operations](../../docs/engineering/billing-background-operations.md).
  ANY-765 implements local paid derivation and authenticated reads; Kernel
  delivery and real-source acceptance retain their gates. See the
  [Step 10 handoff](../../docs/engineering/billing-background-operations.md#step-10-handoff--any-765).
- Never log authentication tokens, authorization headers, secrets, card fields,
  or unredacted webhook bodies.
- Legal acceptance records are append-only.
- Use forward migrations after the clean first-install baseline is frozen.
- Add PostgreSQL coverage for schema or migration changes.

## Checks

```bash
npm run test:api:fast
npm run architecture:check
```

Use `npm run test:api:postgres` for the PostgreSQL partition and
`npm run test:api` for the complete backend suite after starting the local test
server or supplying explicit test database configuration. These commands do
not instrument coverage; see the Testing Strategy for coverage commands.
`npm run migrate:api` applies migrations to the configured application
database. The test fixtures handle migrations for their own databases.

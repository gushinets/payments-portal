# Prompt Optimizer on the shared test stage

[ANY-961](https://linear.app/paveldik/issue/ANY-961) registers PromptTune as
the external backend. [ANY-962](https://linear.app/paveldik/issue/ANY-962)
links its product to a test LBX offer through the Portal CLI. Use reviewed
Portal images from ANY-947(`6e954619`) or a verified successor and a PromptTune
test image with the ANY-955 callback and
[ANY-956(#95)](https://github.com/gushinets/PromptTune/pull/95) paid-access
support. Use separate stage databases, Compose projects, hostnames and
secret-store entries.

## Prepare the settings

- **Compose projects.** Set `prompt_stage_project` and `stage_project` to the
  approved PromptTune and Portal stage project names before running any
  Compose commands. Use distinct, stable names and reuse them on every
  rollout. Compose can fall back to `infra` for PromptTune and
  `payments-portal-prod` for Portal when the project name is empty.
- **Portal.** Start from [the Portal environment example](../../.env.production.example)
  and apply the [stage overrides](../../deploy/prompt-optimizer.stage.env.example)
  to a private deployment file. Set the stage API origin in the web image
  build and runtime config. Set `CADDY_DOMAIN` to the stage hostname
  in either deployment mode. Compose resolves the Caddy service definition
  even if an operator-owned edge serves traffic. Configure test SMTP with
  `SMTP_USE_TLS=true` when using it to verify accounts.
- **Registries.** Update the entry for `prompt-optimizer` in both Portal
  arrays, or add it if it is absent. Preserve all other entries. When moving
  a legacy Kernel connection into a nonempty registry, include its products and callback
  in the same change. Use PromptTune policy revision `1` on first install,
  or compare the installed revision and increase it when changing policy.
  Share one HTTPS callback between the two Portal entries and PromptTune.
  Use `api.anytoolai.store` only after confirming the isolation of test
  configuration there; otherwise use a separate test backend origin.
  See the [consumer contract](../contracts/product-backend-api/README.md#implemented-step-10-settings-and-cutover).
- **Server keys.** Match `PORTAL_SERVICE_KEY` to
  `backend_to_portal_current_secret` for PromptTune → Portal. Match
  `PORTAL_BACKEND_SERVICE_KEY` to `portal_to_backend_current_secret` for
  Portal → PromptTune. Resolve two different values from the stage secret
  store. Web receives the public callback projection.
- **PromptTune.** Complete the private `infra/.env` in a separate stage
  checkout using [PromptTune's environment example](https://github.com/gushinets/PromptTune/blob/10ab0b63b536f1c955e1f9eeeb156238be411cd1/infra/.env.example)
  and the [stage overrides](../../deploy/prompttune.stage.env.example).
  Match `DATABASE_URL` to the stage PostgreSQL credentials and `REDIS_URL`
  to that project's Redis. Set the provider key for `LLM_BACKEND`, dedicated
  identity salts, and `FORWARDED_ALLOW_IPS` for the trusted edge peers.
  For Chrome sign-in, build the test extension with
  `VITE_BACKEND_MODE=fastapi` and `VITE_API_BASE_URL` set to the stage
  PromptTune origin. Put the exact extension origin in `ALLOWED_ORIGINS`.
- **Billing.** Select the approved seller, Widget credentials, and numeric
  RUB currency ID on LBX 043. Enable the billing worker and set the
  paid-access clock budget. The template uses the tested five-second
  skew budget and the standard 780-second Widget activation window.
  Use `LBX_CUSTOMER_PAYMENT_DELAY_DAYS` only when required by the LBX
  installation. See the [billing runbook](../engineering/ANY-709-billing-runbook.md#connection-and-deployment).

## Launch PromptTune

Load the reviewed test API image and set `BACKEND_IMAGE` to its local ID.
Prepare the PostgreSQL and Redis images selected by PromptTune's base
Compose file. On a shared host use the stage-specific Compose project and
these service commands. They use locally available images and the operator's
edge. Set `prompt_stage_edge` to the private overlay path and attach only
the API to the existing edge:

```yaml
services:
  api:
    restart: unless-stopped
    networks:
      stage_edge:
        aliases: ["${PROMPTTUNE_STAGE_API_ALIAS:?set the stage API alias}"]
  postgres:
    restart: unless-stopped
  redis:
    restart: unless-stopped
networks:
  stage_edge:
    external: true
    name: ${PROMPTTUNE_STAGE_EDGE_NETWORK:?select the existing stage edge}
```

For an existing stage, update the restart policy on retained PostgreSQL and
Redis containers. The `--no-recreate` flag keeps their existing settings.

Run from the selected PromptTune checkout's `infra/` directory. On an empty
volume, the Compose healthcheck can pass while PostgreSQL is still initializing
over a Unix socket. Allow up to 60 seconds for TCP on `postgres:5432` before
stopping the API and running Alembic.

```bash
prompt_stage() {
  case "${prompt_stage_project:-}" in
    ''|infra|payments-portal-prod)
      printf '%s\n' 'Set prompt_stage_project to the approved PromptTune stage project name.' >&2
      return 1
      ;;
  esac
  docker compose --project-name "$prompt_stage_project" --env-file .env \
    -f docker-compose.base.yml -f docker-compose.release.yml \
    -f "$prompt_stage_edge" "$@"
}

prompt_stage config --quiet &&
prompt_stage up -d --wait --no-recreate --no-build --pull never postgres redis &&
prompt_stage exec -T postgres timeout 60 sh -ec '
  until pg_isready -q -h postgres -p 5432 -U "$POSTGRES_USER" -d "$POSTGRES_DB"; do
    sleep 1
  done
' &&
prompt_stage stop api &&
prompt_stage run --rm --no-deps --pull never api alembic upgrade head &&
prompt_stage up -d --wait --no-deps --no-build --pull never api
```

If the TCP check times out, inspect the PostgreSQL logs before retrying. The
selected PromptTune release includes migration `010`. On a migration failure
the API stays stopped. Inspect the error before retrying. Route the stage HTTPS
hostname to the stage API on port 8000, including `/v1/auth/callback`,
`/internal/v1/capability-manifest` and `/internal/v1/access-invalidations`.
Check `/readyz` and CORS at that hostname. Before enabling the Portal product
scope, verify that Portal can reach the authorized manifest over HTTPS
and that it enables `prompt_optimizer` and `prompt_optimizer.improvements`
with unit `improvement`.

## Launch Portal

Use the [reviewed image path](deployment.md#reviewed-image-installation-any-766-step-17).
For a shared edge, use the network-only overlay from that guide and route
the Portal [API and web paths](deployment.md#portal-api-ingress) to the stage
aliases.

Set `stage_env_file` to the private Portal environment file and
`stage_deploy_lock` to the shared deployment lock. Define `portal_stage` in
the Portal checkout for both rollout and operator commands:

```bash
portal_overlay=()
image_up_options=()
if [[ -n "${stage_network_overlay:-}" ]]; then
  portal_overlay=(-f "$stage_network_overlay")
  image_up_options=(--network-overlay "$stage_network_overlay")
fi

portal_stage() {
  case "${stage_project:-}" in
    ''|infra|payments-portal-prod)
      printf '%s\n' 'Set stage_project to the approved Portal stage project name.' >&2
      return 1
      ;;
  esac
  docker compose --project-name "$stage_project" --env-file "$stage_env_file" \
    -f docker-compose.prod.yml "${portal_overlay[@]}" -f deploy/compose.images.yml "$@"
}
```

Deploy only after Compose validates the selected project configuration:

```bash
portal_stage config --quiet &&
./.venv/bin/python scripts/repo.py image-up \
  --env-file "$stage_env_file" --project "$stage_project" \
  --lock-file "$stage_deploy_lock" "${image_up_options[@]}"
```

On a standalone stage host, start Caddy in the same Portal project after
`image-up` succeeds:

```bash
portal_stage up -d --no-deps --no-build --pull never caddy
```

Check stage `/api/health/ready` and `/api/health/billing` (`running`).
Verify sign-in through Portal and the same delegated user in PromptTune.
Check that pre-existing products and Prompt Optimizer appear in the catalog.

## Link the test offer

Use the same `portal_stage` function, API user and configured mapping lock.
Set `stage_allowance_quantity` to the agreed quantity. The tested value was
`2` and the LBX commercial quantity is `1`.

```bash
portal_operator() {
  portal_stage exec -T -e PYTHONPATH=apps/api api \
    python -m app.cli.commercial_mappings "$@"
}

offer_args=(
  --product-id prompt_optimizer --tariff-id 33 --tariff-service-id 1 --period-id 1
  --quantity 1 --metric-key prompt_optimizer.improvements --unit improvement
  --allowance-quantity "$stage_allowance_quantity"
)
portal_operator query --product-id prompt_optimizer
portal_operator dry-run "${offer_args[@]}"
```

Verify the intended source, current terms and both quantities. The tested
offer was RUB 100 prepaid for a month from activation, with no connection
charge. Reuse a matching stage mapping. For a new mapping, set
`stage_current_revision` to `revision_number` returned by `query` (`0` on
first publication). Publish in the approved test DB and read back:

```bash
portal_operator publish "${offer_args[@]}" --expected-previous-revision "$stage_current_revision"
portal_operator query --product-id prompt_optimizer
```

Resolve owner or revision conflicts against the active stage mapping. Open
`https://<portal-test-web-host>/ru/products/prompt_optimizer` and check
`CURRENT_OFFER` in the product API. Use the
[checkout and handoff procedure](../exec-plans/active/ANY-962-implementation-plan.md#step-3--publish-the-offer-and-verify-any-962-on-the-shared-stage)
for the authorized test purchase and delivery of the offer URL.

# Payment Portal sign-in for Python

`payments-portal-sdk` 0.1.0 is a pilot release candidate for Python 3.12 and
HTTPX 0.28.1. The declared HTTPX range is `>=0.28.1,<0.29`. The distribution
channel is the wheel asset on the Payment Portal GitHub release tagged `v0.1.0`.
After publication, the consumer install command is

```sh
python -m pip install https://github.com/gushinets/payments-portal/releases/download/v0.1.0/payments_portal_sdk-0.1.0-py3-none-any.whl
```

For release verification, download the wheel and compare its SHA-256 with the
release report before installing it locally. You can also use these commands
with the reviewed candidate wheel before publication.

```sh
python -m pip install ./payments_portal_sdk-0.1.0-py3-none-any.whl
python -I sign_in.py 0.1.0
```

The [offline example](examples/sign_in.py) runs without product source,
credentials or network access. The [HTTP guide](../../docs/contracts/product-backend-api/README.md#identity-and-complete-authaccess-example)
and [portable examples](../../docs/contracts/product-backend-api/session-examples.json)
describe the same exchange and checks for other languages.

## Configure the server

Register a consumer with Portal for the intended tenant and region and register
the fixed callback URL. The public authorize URL includes the Portal locale.
The private API URL is an origin with no path, query, credentials or fragment.
Store the service key in your server's secret manager and grant it
`backend-session:exchange` and `backend-session:introspect`.

```python
import os

from payments_portal_sdk import PortalClient

portal = PortalClient(
    authorize_url="https://portal.example/ru/backend/authorize",
    api_url="https://private-api.example",
    consumer_id="example-product",
    tenant_id="anytoolai",
    region="ru",
    service_key=os.environ["PORTAL_SERVICE_KEY"],
)
```

Use the client as an async context manager or await `portal.aclose()` during
application shutdown. Use verified HTTPS and set `allow_loopback_http=True`
only for a local development stand. Keep HTTP wire tracing and capture of
exception locals or request bodies disabled when processing credentials.

## Connect the application

1. Call `begin()` on the server. Store the verifier, state, expiry, generation
   and safe local return path under a browser-bound attempt. Redirect the
   browser to `authorize_url`. Keep the verifier on the server.
2. On the fixed callback page, read the fragment and immediately remove it
   with `history.replaceState(null, "", location.pathname + location.search)`
   before telemetry or third-party code runs. Post the fragment fields to your
   own server over a same-origin protected endpoint. Validate the browser
   binding, attempt expiry and exact state. Atomically consume that attempt
   before calling `await portal.exchange(code, saved_verifier)`. A lost reply
   requires a fresh attempt.
3. Exchange returns a credential and an already verified owner. Persist the
   credential on the server with the owner and session generation. Use a
   fresh, opaque local session cookie with Secure, HttpOnly and SameSite
   attributes. Commit the observed revision floor under the full scoped owner
   key before checking deadlines and installing the session.
4. On each protected request, match the opaque cookie to the stored local
   session for this browser, then call `await portal.introspect(credential)`.
   Match the scoped owner to the saved owner, verify that the session generation
   is still current, and commit the maximum policy revision before checking
   deadline or calling the handler. Deny a lower revision or a failed commit.
   Store a matching higher revision even when the session expires in transit.
   The example's single-process dictionary demonstrates ordering. Use a
   durable transaction with concurrency control in production.
5. On exact code, expiry or revocation errors, require a fresh sign-in.
   On `PortalUnavailable`, deny protected work with 503 and preserve a
   recoverable session. Never replay exchange or fall back to guest access.
   On logout, clear the session and invalidate in-flight attempts and reads.
   A delayed response must have the current generation before it can modify
   a session or clear its cookie.

Replay `C03-required-verification` and `D06-temporary-introspection-outage`
from the shared sequences when implementing the HTTP path. The runnable
example performs the same exchange, verification, outage and successful
follow-up read through the SDK. Keep keys, tokens, codes and verifiers out of client-visible state,
exceptions and telemetry.

The client accepts UTF-8 JSON with identity encoding or one gzip member. Its
16,384-byte decoded limit and per-call budget apply to successes and exact
user refusals. Exchange and introspection have separate request budgets.

## Client generation

The pilot uses a manual client. A pinned generator trial used the Portal
OpenAPI export restricted to the two session POST operations, their
transitively referenced schemas and the BackendServiceBearer scheme.

```sh
uvx --python 3.12 --from openapi-python-client==0.28.3 \
  openapi-python-client generate --path portal-sessions.json --meta none \
  --output-path generated-portal-client
```

The generated models check literal values by equality. The trial accepted
`2.0` for the integer version, a boolean for the revision, duplicate keys and
a non-UTC deadline. The generated default transport trusts environment
settings and parses buffered responses. Strict validation, bounded streaming,
transport isolation and comparing both deadlines would still require
handwritten code.
The [shared sequences](../../docs/contracts/product-backend-api/session-examples.json)
exercise the same HTTP contract independently of this choice.

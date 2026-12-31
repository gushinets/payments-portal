"""Anonymous Portal reads with real routing and isolated peer HTTP transports."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
from pydantic import ValidationError

from app.composition.sources import SourceResources, source_resources
from app.core.settings import Settings
from app.domains.catalog.router import PublicFreeQuotaResponse
from app.http.dependencies import get_session_factory
from app.main import create_app
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.backend_consumers import backend_consumer, second_consumer
from apps.api.tests.support.kernel import TLSReadFailureStream, kernel_settings


pytestmark = pytest.mark.anyio
PATH = "/api/catalog/free-quota/"
PROMPT = "prompt_optimizer"
PROMPT_QUOTA = {"limit_count": 50, "unit": "improvement", "period": "monthly", "scope": "installation"}
LEGACY = {"prompt_input_max_chars": 30000}
KERNEL_QUOTA = {
    "quota_policy_id": "opaque.policy-v2",
    "limit_count": 3,
    "unit": "scenario_run",
    "period": "lifetime",
    "dimension": "product",
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def runtime(product: str = "brief_decoder", quota: object = KERNEL_QUOTA) -> dict[str, object]:
    modes = ["draft", "check"] if product == "acceptance_builder" else ["run"]
    hint = {"renderer": "json_schema", "schema_ref": "example", "schema_version": 1}
    return {
        "product_id": product,
        "quota_summary": quota,
        "frontend_ids": ["web_mirror"],
        "frontends": [{"frontend_id": "web_mirror", "type": "web", "enabled": True}],
        "scenario_ids": modes,
        "scenarios": [
            {"scenario_id": mode, "version": 1, "input_renderer_hint": hint, "output_renderer_hint": hint}
            for mode in modes
        ],
        "allowed_ui_capabilities": ["copy_result"],
    }


def configured(**overrides: object) -> Settings:
    return kernel_settings(
        **{
            "kernel_base_url": "",
            "kernel_service_token": "",
            "kernel_mock_enabled": False,
            "backend_consumers": (
                backend_consumer(consumer_id="custom-tools", technical_source_id="tools"),
                second_consumer(allowed_products=[PROMPT], consumer_id="custom-editor"),
            ),
            **overrides,
        }
    )


def forbidden(_: httpx.Request) -> httpx.Response:
    pytest.fail("unexpected HTTP request")


@asynccontextmanager
async def portal(
    respond: Callable[[httpx.Request], httpx.Response], config: Settings | None = None
) -> AsyncIterator[tuple[httpx.AsyncClient, SourceResources]]:
    async with source_resources(
        config or configured(),
        kernel_transport=httpx.MockTransport(forbidden),
        lbx_transport=httpx.MockTransport(forbidden),
        public_quota_transport=httpx.MockTransport(respond),
    ) as sources:
        app = create_app()
        app.state.sources = sources
        app.dependency_overrides[get_session_factory] = lambda: pytest.fail("unexpected database dependency")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://portal.test") as client:
            yield client, sources


def assert_error(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": {"code": code}}


@pytest.mark.parametrize(
    ("product", "quota"),
    [
        ("brief_decoder", KERNEL_QUOTA),
        ("proposal_ai", {**KERNEL_QUOTA, "limit_count": 10}),
        ("acceptance_builder", KERNEL_QUOTA),
        ("client_update_writer", None),
        (PROMPT, PROMPT_QUOTA),
    ],
)
async def test_policy_is_anonymous_for_both_audiences_even_after_set_cookie(product: str, quota: object) -> None:
    prompt = product == PROMPT
    expected_url = (
        "https://summary.example.test/v1/config"
        if prompt
        else f"https://kernel.example.test/v1/products/{product}/runtime-config"
    )
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.method == "GET" and request.content == b""
        assert dict(request.headers) == {
            "host": request.url.host,
            "accept": "application/json",
            "accept-encoding": "identity",
            "cache-control": "no-store",
        }
        payload = {**LEGACY, "free_quota": quota} if prompt else runtime(product, quota)
        return httpx.Response(200, json=payload, headers={"Set-Cookie": "peer=private; Path=/"})

    async with portal(respond) as (client, sources):
        assert not seen and sources.lbx is None
        guest = await client.get(PATH + product)
        signed_in = await client.get(
            PATH + product + "?guest_id=abc&installation_id=xyz&region=elsewhere",
            headers={
                "Authorization": "Bearer synthetic",
                "Cookie": "session=private",
                "X-User-ID": "private",
                "X-Request-ID": "private",
                "X-Forwarded-For": "192.0.2.1",
            },
        )
    assert seen == [expected_url, expected_url]
    for response in (guest, signed_in):
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        assert response.json() == {
            "product_id": product,
            "source": "prompt_tune" if prompt else "kernel",
            "provenance": "CONFIGURED_SOURCE",
            "state": "confirmed" if quota else "no_policy",
            "quota": quota,
        }


@pytest.mark.parametrize("period", ["calendar_day", "calendar_week", "calendar_month"])
async def test_changed_scenario_policy_and_calendar_period_survive_projection(period: str) -> None:
    changed = {**KERNEL_QUOTA, "limit_count": 17, "period": period, "dimension": "scenario"}
    policies = iter([KERNEL_QUOTA, changed])
    async with portal(lambda _: httpx.Response(200, json=runtime(quota=next(policies)))) as (client, _):
        for expected in (KERNEL_QUOTA, changed):
            assert (await client.get(PATH + "brief_decoder")).json()["quota"] == expected


async def test_legacy_is_rechecked_and_never_uses_the_input_limit_as_a_grant() -> None:
    updated = {**PROMPT_QUOTA, "limit_count": 7}
    configs = iter([LEGACY, {**LEGACY, "free_quota": updated}])
    async with portal(lambda _: httpx.Response(200, json=next(configs))) as (client, _):
        old = await client.get(PATH + PROMPT)
        assert old.status_code == 200
        assert old.headers["cache-control"] == "no-store"
        assert old.json() == {
            "product_id": PROMPT,
            "source": "prompt_tune",
            "state": "legacy",
            "quota": None,
            "provenance": "CONFIGURED_SOURCE",
        }
        fresh = await client.get(PATH + PROMPT)
        assert fresh.json() == {**old.json(), "state": "confirmed", "quota": updated}


@pytest.mark.parametrize("product", ["document_summary", "unknown", "kernel_demo"])
async def test_unsupported_even_if_owned(product: str) -> None:
    config = configured(backend_consumers=(backend_consumer(allowed_products=["brief_decoder", product]),))
    async with portal(forbidden, config) as (client, _):
        assert_error(await client.get(PATH + product), 404, "free_quota_unsupported")


@pytest.mark.parametrize(
    ("config", "product", "pool"),
    [
        (configured(backend_consumers=()), "brief_decoder", False),
        (kernel_settings(), PROMPT, True),
        (kernel_settings(backend_consumers=(backend_consumer(allowed_products=[]),)), "brief_decoder", False),
        (kernel_settings(backend_consumers=(second_consumer(),)), "brief_decoder", False),
        (
            kernel_settings(backend_consumers=(backend_consumer(allowed_products=["proposal_ai"]),)),
            "brief_decoder",
            True,
        ),
        (configured(backend_consumers=(backend_consumer(),)), PROMPT, True),
    ],
)
async def test_missing_scope_has_no_fallback(config: Settings, product: str, pool: bool) -> None:
    async with portal(forbidden, config) as (client, sources):
        assert (sources.public_quota is not None) is pool
        assert_error(await client.get(PATH + product), 503, "free_quota_not_configured")


@pytest.mark.parametrize("registry", [False, True])
async def test_simulated_kernel_is_independent_of_configured_billing_and_busy_preflight(registry: bool) -> None:
    config = step1_settings(
        preflight_max_active=1,
        preflight_max_waiting=0,
        backend_consumers=(backend_consumer(consumer_id="custom"),) if registry else (),
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == ("kernel.example.test" if registry else "kernel-client.test")
        return httpx.Response(200, json=runtime())

    async with portal(respond, config) as (client, sources):
        assert sources.lbx is not None
        async with sources.preflight.operation():
            response = await client.get(PATH + "brief_decoder")
        assert response.status_code == 200
        assert response.json()["provenance"] == "SIMULATED"


@pytest.mark.parametrize(
    ("product", "body"),
    [
        *(("brief_decoder", {k: v for k, v in runtime().items() if k != missing}) for missing in runtime()),
        ("brief_decoder", runtime("proposal_ai")),
        ("brief_decoder", {**runtime(), "frontend_ids": [1]}),
        ("brief_decoder", {**runtime(), "frontends": ["web_mirror"]}),
        ("brief_decoder", {**runtime(), "scenarios": [{}]}),
        ("brief_decoder", {**runtime(), "allowed_ui_capabilities": None}),
        ("brief_decoder", {**runtime(), "unexpected": True}),
        ("brief_decoder", runtime(quota={"limit_count": 1})),
        ("brief_decoder", runtime(quota={**KERNEL_QUOTA, "quota_policy_id": " "})),
        ("brief_decoder", runtime(quota={**KERNEL_QUOTA, "unit": "improvement"})),
        ("brief_decoder", runtime(quota={**KERNEL_QUOTA, "dimension": "installation"})),
        ("brief_decoder", runtime(quota={**KERNEL_QUOTA, "period": "monthly"})),
        ("brief_decoder", runtime(quota={**KERNEL_QUOTA, "remaining": 5})),
        (PROMPT, {"free_quota": PROMPT_QUOTA}),
        (PROMPT, {"prompt_input_max_chars": "30000"}),
        (PROMPT, {"prompt_input_max_chars": True, "free_quota": PROMPT_QUOTA}),
        (PROMPT, {**LEGACY, "free_quota": None}),
        (PROMPT, {**LEGACY, "free_quota": {"limit_count": 5}}),
        (PROMPT, {**LEGACY, "free_quota": {**PROMPT_QUOTA, "unit": "scenario_run"}}),
        (PROMPT, {**LEGACY, "free_quota": {**PROMPT_QUOTA, "period": "calendar_month"}}),
        (PROMPT, {**LEGACY, "free_quota": {**PROMPT_QUOTA, "scope": "user"}}),
    ],
)
async def test_invalid_envelope_or_policy(product: str, body: object) -> None:
    async with portal(lambda _: httpx.Response(200, json=body)) as (client, _):
        assert_error(await client.get(PATH + product), 502, "free_quota_invalid")


@pytest.mark.parametrize("count", [0, -1, True, False, 1.0, 1.5, "1", None, 2**53])
@pytest.mark.parametrize("product", ["brief_decoder", PROMPT])
async def test_only_exact_positive_grants(product: str, count: object) -> None:
    body = (
        {**LEGACY, "free_quota": {**PROMPT_QUOTA, "limit_count": count}}
        if product == PROMPT
        else runtime(quota={**KERNEL_QUOTA, "limit_count": count})
    )
    async with portal(lambda _: httpx.Response(200, json=body)) as (client, _):
        assert_error(await client.get(PATH + product), 502, "free_quota_invalid")


@pytest.mark.parametrize(
    ("upstream", "status", "code"),
    [
        (404, 404, "free_quota_source_not_found"),
        (301, 502, "free_quota_invalid"),
        (307, 502, "free_quota_invalid"),
        (401, 502, "free_quota_invalid"),
        (204, 502, "free_quota_invalid"),
        (429, 503, "free_quota_unavailable"),
        (500, 503, "free_quota_unavailable"),
        (503, 503, "free_quota_unavailable"),
    ],
)
async def test_http_failures_are_sanitized_and_retry_is_a_new_read(upstream: int, status: int, code: str) -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert str(request.url) == "https://summary.example.test/v1/config"
        if calls == 1:
            return httpx.Response(upstream, text="private", headers={"Location": "https://elsewhere.test"})
        return httpx.Response(200, json={**LEGACY, "free_quota": PROMPT_QUOTA})

    async with portal(respond) as (client, _):
        assert_error(await client.get(PATH + PROMPT), status, code)
        assert calls == 1
        assert (await client.get(PATH + PROMPT)).json()["quota"] == PROMPT_QUOTA
        assert calls == 2


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout, httpx.PoolTimeout])
async def test_network_timeout_or_saturation(failure: type[httpx.TransportError]) -> None:
    def respond(_: httpx.Request) -> httpx.Response:
        raise failure("private")

    async with portal(respond) as (client, _):
        assert_error(await client.get(PATH + PROMPT), 503, "free_quota_unavailable")


@pytest.mark.parametrize(
    ("body", "headers"),
    [
        (b"{", {}),
        (b"\xff", {}),
        (b'{"prompt_input_max_chars":1,"prompt_input_max_chars":2}', {}),
        (b'{"prompt_input_max_chars":1,"other":NaN}', {}),
        (b'{"prompt_input_max_chars":1}', {"Content-Type": "text/plain"}),
        (b'{"prompt_input_max_chars":1}', {"Content-Length": "1025"}),
        (b'{"prompt_input_max_chars":1}', {"Content-Length": "bad"}),
        (b'{"prompt_input_max_chars":1}', {"Content-Encoding": "unexpected"}),
    ],
)
async def test_invalid_json_or_headers(body: bytes, headers: dict[str, str]) -> None:
    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"Content-Type": "application/json", **headers})

    async with portal(respond, configured(kernel_max_response_bytes=1024)) as (client, _):
        assert_error(await client.get(PATH + PROMPT), 502, "free_quota_invalid")


async def test_tls_read_failure_closes_response() -> None:
    stream = TLSReadFailureStream()
    async with portal(lambda _: httpx.Response(200, stream=stream, headers={"content-type": "application/json"})) as (
        client,
        _,
    ):
        assert_error(await client.get(PATH + PROMPT), 503, "free_quota_unavailable")
    assert stream.closed


@pytest.mark.parametrize("failure", ["oversized", "deadline", "cancelled"])
async def test_stream_and_pool_lifetime(failure: str) -> None:
    started = asyncio.Event()

    class Stream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"prompt_input_max_chars":1}'
            started.set()
            if failure == "oversized":
                yield b" " * 1000
                pytest.fail("stream must stop when the byte limit is crossed")
            await asyncio.Event().wait()

        async def aclose(self) -> None:
            self.closed = True

    stream = Stream()

    class Transport(httpx.AsyncBaseTransport):
        closed = False

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream, headers={"Content-Type": "application/json"})

        async def aclose(self) -> None:
            self.closed = True

    transport = Transport()
    config = configured(
        kernel_max_response_bytes=1024, catalog_source_timeout_seconds=0.05 if failure == "deadline" else 2
    )
    async with source_resources(config, public_quota_transport=transport) as sources:
        assert not started.is_set() and not transport.closed
        assert sources.public_quota is not None
        if failure == "cancelled":
            from app.composition.free_quota import public_free_quota

            task = asyncio.create_task(public_free_quota(sources, PROMPT))
            await asyncio.wait_for(started.wait(), timeout=1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            app = create_app()
            app.state.sources = sources
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://portal.test"
            ) as client:
                response = await asyncio.wait_for(client.get(PATH + PROMPT), timeout=1)
            if failure == "deadline":
                assert_error(response, 503, "free_quota_unavailable")
            else:
                assert_error(response, 502, "free_quota_invalid")
        assert started.is_set() and stream.closed
    assert transport.closed


@pytest.mark.parametrize(
    ("source", "state", "quota"),
    [
        ("kernel", "confirmed", None),
        ("kernel", "confirmed", PROMPT_QUOTA),
        ("kernel", "no_policy", KERNEL_QUOTA),
        ("kernel", "legacy", None),
        ("prompt_tune", "confirmed", PROMPT_QUOTA),
    ],
)
def test_response_rejects_inconsistent_product_source_state_and_quota(source: str, state: str, quota: object) -> None:
    with pytest.raises(ValidationError):
        PublicFreeQuotaResponse.model_validate(
            {
                "product_id": "brief_decoder",
                "source": source,
                "state": state,
                "quota": quota,
                "provenance": "CONFIGURED_SOURCE",
            }
        )


def test_public_quota_openapi_contract() -> None:
    schema = create_app().openapi()
    operation = schema["paths"][PATH + "{product_id}"]["get"]
    assert not operation.get("security") and "requestBody" not in operation
    (parameter,) = operation["parameters"]
    assert (parameter["in"], parameter["name"], parameter["required"]) == ("path", "product_id", True)
    for status in ("200", "404", "502", "503"):
        response = operation["responses"][status]["content"]["application/json"]["schema"]
        model = "PublicFreeQuotaResponse" if status == "200" else "FreeQuotaErrorResponse"
        assert response == {"$ref": "#/components/schemas/" + model}
    models = schema["components"]["schemas"]
    for name, keys in {
        "PublicFreeQuotaResponse": {"product_id", "source", "provenance", "state", "quota"},
        "KernelFreeQuota": set(KERNEL_QUOTA),
        "PromptTuneFreeQuota": set(PROMPT_QUOTA),
        "FreeQuotaErrorResponse": {"detail"},
        "FreeQuotaErrorDetail": {"code"},
    }.items():
        assert set(models[name]["required"]) == set(models[name]["properties"]) == keys
    assert models["PublicFreeQuotaResponse"]["properties"]["quota"]["anyOf"] == [
        {"$ref": "#/components/schemas/KernelFreeQuota"},
        {"$ref": "#/components/schemas/PromptTuneFreeQuota"},
        {"type": "null"},
    ]
    assert set(models["FreeQuotaErrorCode"]["enum"]) == {
        "free_quota_unsupported",
        "free_quota_not_configured",
        "free_quota_source_not_found",
        "free_quota_invalid",
        "free_quota_unavailable",
    }

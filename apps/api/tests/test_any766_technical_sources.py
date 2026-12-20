"""Synthetic backend manifests reuse V1 validation and independent credentials."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
import json
import logging
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
import httpx
from pydantic import ValidationError
import pytest

from app.core.settings import Settings
from app.core.observability import JsonFormatter, request_id_context
from app.core.backend_consumers import BackendConsumer

from app.composition import catalog_discovery
from app.composition.mapping_operator import fresh_link_evaluation
from app.composition.sources import SourceResources, TechnicalSourceRefused, source_resources
from app.domains.catalog.admission import SelectedCapabilityUnavailable
from app.domains.catalog.mapping_evidence import MappingRefused
from app.domains.catalog.preview import CatalogCompleteness, CatalogProductNotFound
from app.domains.catalog.technical_offer import TechnicalOffer
from app.domains.catalog.technical_source import TechnicalOwnership
from app.domains.purchases.technical_terms import AcceptedTechnicalTerms, bind_published_terms
from app.domains.catalog import router as catalog_http
from app.http.dependencies import get_session_factory
from app.infrastructure import preflight
from app.main import create_app


from apps.api.tests.support.any709_step1 import link_selection, recording, step1_settings
from apps.api.tests.support.backend_consumers import backend_consumer, second_consumer
from apps.api.tests.support.kernel import TLSReadFailureStream, manifest_fixture, resign

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def fixed_billing_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime(2026, 10, 27, tzinfo=UTC))


def source_settings(**overrides: object) -> Settings:
    return step1_settings(
        **dict(
            kernel_base_url="",
            kernel_service_token="",
            kernel_mock_enabled=False,
            backend_consumers=(backend_consumer(), second_consumer()),
        )
        | overrides
    )


def summary_manifest() -> dict[str, object]:
    manifest = manifest_fixture()
    manifest["products"] = [{"product_id": "synthetic_summary", "enabled": True}]
    manifest["usage_metrics"] = [
        {
            "product_id": "synthetic_summary",
            "metric_key": "synthetic_summary.results",
            "unit": "result",
            "enabled": True,
        }
    ]
    return resign(manifest)


def summary_offer(quantity: int = 13) -> TechnicalOffer:
    return TechnicalOffer(
        product_id="synthetic_summary",
        metric_key="synthetic_summary.results",
        unit="result",
        quantity=quantity,
        quantity_mode="fixed_per_cycle",
    )


async def test_each_source_uses_own_endpoint_and_key_and_filters_discovery() -> None:
    config = source_settings()
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        consumer = next(item for item in config.backend_consumers if request.url.host in item.backend_base_url)
        assert (
            request.headers["authorization"] == "Bearer " + consumer.portal_to_backend_current_secret.get_secret_value()
        )
        document = summary_manifest() if consumer.consumer_id == "synthetic-summary" else manifest_fixture()
        # An advertised foreign product does not extend this source's configured authority.
        document["products"].append({"product_id": "unowned_product", "enabled": True})
        return httpx.Response(200, json=resign(document))

    async with source_resources(config, kernel_transport=httpx.MockTransport(respond)) as sources:
        assert sources.kernel is None and not requests
        async with sources.preflight.operation() as budget:
            selected = sources.technical_source("synthetic_summary")
            manifest = await selected.client.fetch_manifest(budget=budget)
        assert manifest.provenance == "CONFIGURED_SOURCE"
        assert selected.ownership == TechnicalOwnership("synthetic-summary", "synthetic-summary")
        assert [r.url.host for r in requests] == ["summary.example.test"]
        with pytest.raises(TechnicalSourceRefused):
            sources.technical_source(
                "synthetic_summary", expected=TechnicalOwnership("platform-kernel", "platform-kernel")
            )
        with pytest.raises(TechnicalSourceRefused):
            sources.technical_source("unowned_product")
        assert sources.discovery is not None
        result = await sources.discovery.read()
        assert result.completeness is CatalogCompleteness.COMPLETE
        assert [item.product_id for item in result.products] == ["brief_decoder", "proposal_ai", "synthetic_summary"]


async def test_source_ids_cannot_select_ambiguous_owners() -> None:
    with pytest.raises(ValidationError, match="Each technical source"):
        source_settings(backend_consumers=(backend_consumer(), second_consumer(technical_source_id="platform-kernel")))


@pytest.mark.parametrize("active_owner", [True, False])
async def test_discovery_never_contacts_empty_product_scopes(active_owner: bool) -> None:
    empty = second_consumer(allowed_products=[])
    config = source_settings(backend_consumers=(backend_consumer(), empty) if active_owner else (empty,))
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        if request.url.host != "kernel.example.test":
            raise httpx.ConnectError("Empty-scope backend is offline", request=request)
        return httpx.Response(200, json=manifest_fixture())

    async with source_resources(config, kernel_transport=httpx.MockTransport(respond)) as sources:
        assert sources.discovery is not None
        result = await sources.discovery.read()
    assert seen == (["kernel.example.test"] if active_owner else [])
    assert result.completeness is CatalogCompleteness.COMPLETE
    assert tuple(item.product_id for item in result.products) == (
        ("brief_decoder", "proposal_ai") if active_owner else ()
    )


@pytest.mark.parametrize("product_id,status", [("unknown-id", 404), ("proposal_ai", 503)])
async def test_catalog_distinguishes_unknown_product_from_owner_outage(
    monkeypatch: pytest.MonkeyPatch, product_id: str, status: int
) -> None:
    config = source_settings()
    monkeypatch.setattr(catalog_http, "settings", config)
    seen: list[str] = []

    def offline(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        raise httpx.ConnectError("Configured backend is offline", request=request)

    async with source_resources(config, kernel_transport=httpx.MockTransport(offline)) as sources:
        app = FastAPI()
        app.state.sources = sources
        app.include_router(catalog_http.router)
        app.dependency_overrides[get_session_factory] = lambda: lambda: pytest.fail("No DB needed")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal.test") as client:
            response = await client.get(f"/api/catalog/products/{product_id}")
    assert response.status_code == status
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == (
        "catalog_product_not_found" if status == 404 else "catalog_unavailable"
    )
    assert seen == ([] if status == 404 else ["kernel.example.test"])


@pytest.mark.parametrize(
    "change", ["foreign_product", "foreign_metric", "unit", "disabled", "simulated", "simulated_registered"]
)
async def test_selected_source_product_metric_unit_and_provenance_are_required(change: str) -> None:
    config = source_settings()
    manifest = summary_manifest()
    if change == "foreign_product":
        selection = link_selection()  # Selects Kernel, never the summary manifest's owner.
    else:
        selection = link_selection(product_id="synthetic_summary")
    if change == "foreign_metric":
        manifest["products"].append({"product_id": "foreign", "enabled": True})
        manifest["usage_metrics"][0]["product_id"] = "foreign"
    elif change == "unit":
        manifest["usage_metrics"][0]["unit"] = "message"
    elif change == "disabled":
        manifest["usage_metrics"][0]["enabled"] = False
    elif change == "simulated_registered":
        config = source_settings(
            kernel_mock_enabled=True,
            backend_consumers=(backend_consumer(allowed_products=["synthetic_summary"]),),
        )
    elif change == "simulated":
        # Explicit legacy mock cannot publish configured quantities.
        config = step1_settings()
        selection = link_selection(product_id="synthetic_summary")
    with pytest.raises((SelectedCapabilityUnavailable, MappingRefused, CatalogProductNotFound)):
        await fresh_link_evaluation(
            config,
            selection=selection,
            technical_offer=summary_offer(),
            principal="os-euid:29001",
            kernel_transport=httpx.MockTransport(lambda request: httpx.Response(200, json=resign(manifest))),
            lbx_transport=httpx.MockTransport(recording().respond),
        )


async def test_new_versions_bind_owner_and_selected_meaning_without_global_audit_churn() -> None:
    evaluation = await fresh_link_evaluation(
        source_settings(),
        selection=link_selection(product_id="synthetic_summary"),
        technical_offer=summary_offer(),
        principal="os-euid:29001",
        kernel_transport=httpx.MockTransport(lambda request: httpx.Response(200, json=summary_manifest())),
        lbx_transport=httpx.MockTransport(recording().respond),
    )
    link = evaluation.document
    assert link.schema_version == "product-link-v4"
    assert "kernel_provenance" not in link.model_dump(mode="json")
    async with source_resources(
        source_settings(),
        kernel_transport=httpx.MockTransport(lambda request: httpx.Response(200, json=summary_manifest())),
    ) as sources:
        async with sources.preflight.operation() as budget:
            manifest = await sources.technical_source("synthetic_summary").client.fetch_manifest(budget=budget)
    terms = bind_published_terms(
        link, manifest, revision_id=uuid4(), commercial_fingerprint=evaluation.offer.fingerprint
    )
    encoded = terms.model_dump(mode="json")
    assert terms.schema_version == "purchased-technical-terms:v3"
    assert terms.ownership == link.ownership
    assert "kernel_manifest_version" not in encoded and "kernel_provenance" not in encoded
    later = bind_published_terms(
        link,
        replace(manifest, manifest_version="sha256:" + "2" * 64, generated_at=datetime.now(UTC)),
        revision_id=terms.revision_id,
        commercial_fingerprint=terms.commercial_fingerprint,
    )
    assert later.digest != terms.digest and later.confirmation_digest() == terms.confirmation_digest()
    for field, value in (("backend_consumer_id", "other"), ("technical_source_id", "other")):
        changed = terms.model_copy(update={field: value})
        assert changed.confirmation_digest() != terms.confirmation_digest()
        invalid = deepcopy(encoded)
        invalid[field] = value
        with pytest.raises(ValidationError):
            AcceptedTechnicalTerms.model_validate(invalid)
    for field in ("technical_source_id", "backend_consumer_id", "manifest_version", "manifest_provenance"):
        invalid = deepcopy(encoded)
        invalid.pop(field)
        with pytest.raises(ValidationError):
            AcceptedTechnicalTerms.model_validate(invalid)


@pytest.mark.parametrize(
    "consumer",
    [
        second_consumer(),
        backend_consumer(technical_source_id="other-source", allowed_products=["synthetic_summary"]),
    ],
)
async def test_unmetered_legacy_publication_cannot_erase_an_explicit_source_owner(consumer: BackendConsumer) -> None:
    config = source_settings(backend_consumers=(consumer,))
    with pytest.raises(MappingRefused, match="mapping_technical_offer_required"):
        await fresh_link_evaluation(
            config,
            selection=link_selection(product_id="synthetic_summary"),
            principal="os-euid:29001",
            kernel_transport=httpx.MockTransport(lambda request: httpx.Response(200, json=summary_manifest())),
            lbx_transport=httpx.MockTransport(recording().respond),
        )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("failed_host", ["kernel.example.test", "summary.example.test"])
@pytest.mark.parametrize("failure", ["network", "timeout", "tls", "server", "auth", "scope", "mismatch", "malformed"])
async def test_discovery_keeps_healthy_sibling_in_either_order(
    monkeypatch: pytest.MonkeyPatch, reverse: bool, failed_host: str, failure: str
) -> None:
    owners = (backend_consumer(), second_consumer())
    config = source_settings(backend_consumers=owners[::-1] if reverse else owners, kernel_max_retries=0)
    monkeypatch.setattr(catalog_http, "settings", config)

    async def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host != failed_host:
            return httpx.Response(
                200, json=summary_manifest() if failed_host == "kernel.example.test" else manifest_fixture()
            )
        if failure == "network":
            raise httpx.ConnectError("offline", request=request)
        if failure == "timeout":
            raise httpx.ReadTimeout("offline", request=request)
        if failure == "tls":
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=TLSReadFailureStream())
        if failure == "mismatch":
            manifest = summary_manifest()
            manifest["tenant_id"] = "other"
            return httpx.Response(200, json=resign(manifest))
        if failure == "malformed":
            return httpx.Response(200, json={"products": []})
        return httpx.Response({"auth": 401, "scope": 403, "server": 503}[failure])

    async with source_resources(config, kernel_transport=httpx.MockTransport(respond)) as sources:
        app = FastAPI()
        app.state.sources = sources
        app.include_router(catalog_http.router)
        app.dependency_overrides[get_session_factory] = lambda: lambda: pytest.fail("No DB needed")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal.test") as client:
            response = await client.get("/api/catalog/products")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["completeness"] == "partial"
    expected = ["synthetic_summary"] if failed_host == "kernel.example.test" else ["brief_decoder", "proposal_ai"]
    assert [row["product_id"] for row in response.json()["products"]] == expected
    assert all(row["offer"] is None for row in response.json()["products"])


@asynccontextmanager
async def discovery_client(
    config: Settings,
    respond: Callable,
) -> AsyncIterator[tuple[httpx.AsyncClient, SourceResources]]:
    async with source_resources(config, kernel_transport=httpx.MockTransport(respond)) as sources:
        app = FastAPI()
        app.state.sources = sources
        app.include_router(catalog_http.router)
        app.dependency_overrides[get_session_factory] = lambda: pytest.fail(
            "listing must not resolve the DB dependency"
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal.test") as client:
            yield client, sources


async def test_discovery_recovers_on_next_request_after_all_sources_fail_tls() -> None:
    failing = True
    streams: list[TLSReadFailureStream] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if failing:
            stream = TLSReadFailureStream()
            streams.append(stream)
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=stream)
        manifest = manifest_fixture() if request.url.host == "kernel.example.test" else summary_manifest()
        return httpx.Response(200, json=manifest)

    async with discovery_client(source_settings(kernel_max_retries=0), respond) as (client, _):
        unavailable = await client.get("/api/catalog/products")
        assert unavailable.status_code == 503
        assert unavailable.headers["cache-control"] == "no-store"
        assert unavailable.json() == {
            "detail": {"code": "catalog_unavailable", "reason": "catalog_sources_unavailable"}
        }
        assert len(streams) == 2
        assert all(stream.closed for stream in streams)

        failing = False
        recovered = await client.get("/api/catalog/products")
        assert recovered.status_code == 200
        assert recovered.headers["cache-control"] == "no-store"
        assert recovered.json()["completeness"] == "complete"
        assert [row["product_id"] for row in recovered.json()["products"]] == [
            "brief_decoder",
            "proposal_ai",
            "synthetic_summary",
        ]


@pytest.mark.parametrize(
    "case,expected_status,completeness,reason,hosts",
    [
        ("unconfigured", 503, None, "kernel_not_configured", ()),
        ("empty_scopes", 200, "complete", None, ()),
        ("valid_empty", 200, "complete", None, ("kernel.example.test",)),
        ("partial_empty", 200, "partial", None, ("kernel.example.test", "summary.example.test")),
        ("all_failed", 503, None, "catalog_sources_unavailable", ("kernel.example.test", "summary.example.test")),
        ("failed_and_empty_scope", 503, None, "catalog_sources_unavailable", ("kernel.example.test",)),
    ],
)
async def test_discovery_distinguishes_configuration_empty_partial_and_unavailable(
    case: str, expected_status: int, completeness: str | None, reason: str | None, hosts: tuple[str, ...]
) -> None:
    kernel, summary = backend_consumer(), second_consumer()
    configs = {
        "unconfigured": source_settings(backend_consumers=()),
        "empty_scopes": source_settings(
            backend_consumers=(second_consumer(allowed_products=[]),),
            kernel_base_url="http://legacy.example.test",
            kernel_service_token="isolated-legacy-service-token",
        ),
        "valid_empty": source_settings(backend_consumers=(kernel,)),
        "partial_empty": source_settings(backend_consumers=(kernel, summary)),
        "all_failed": source_settings(backend_consumers=(kernel, summary)),
        "failed_and_empty_scope": source_settings(backend_consumers=(kernel, second_consumer(allowed_products=[]))),
    }
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        if case in {"all_failed", "failed_and_empty_scope"} or request.url.host == "summary.example.test":
            return httpx.Response(503)
        empty = manifest_fixture()
        empty["products"] = [{"product_id": "unowned_product", "enabled": True}]
        empty["usage_metrics"] = []
        return httpx.Response(200, json=resign(empty))

    async with discovery_client(configs[case].model_copy(update={"kernel_max_retries": 0}), respond) as (client, _):
        response = await client.get("/api/catalog/products")
    assert response.status_code == expected_status
    assert response.headers["cache-control"] == "no-store"
    assert tuple(sorted(seen)) == hosts
    if reason is not None:
        assert response.json() == {"detail": {"code": "catalog_unavailable", "reason": reason}}
    else:
        assert response.json() == {"products": [], "completeness": completeness}


async def _until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(1):
        while not predicate():
            await asyncio.sleep(0)


@pytest.mark.parametrize("configured_active,configured_waiting,active,waiting", [(8, 8, 4, 4), (2, 0, 2, 0)])
async def test_discovery_healthy_burst_admits_queues_and_refuses(
    configured_active: int, configured_waiting: int, active: int, waiting: int
) -> None:
    config = source_settings(
        backend_consumers=(backend_consumer(),),
        preflight_max_active=configured_active,
        preflight_max_waiting=configured_waiting,
    )
    gates = [asyncio.Event() for _ in range(active + waiting)]
    identity: ContextVar[int] = ContextVar("discovery_test_identity")
    started: list[int] = []

    async def respond(_: httpx.Request) -> httpx.Response:
        current = identity.get()
        started.append(current)
        await gates[current].wait()
        return httpx.Response(200, json=manifest_fixture())

    async with discovery_client(config, respond) as (client, sources):
        assert sources.discovery is not None
        admission = sources.discovery._lanes[0].admission

        async def submit(index: int) -> httpx.Response:
            token = identity.set(index)
            try:
                return await client.get("/api/catalog/products")
            finally:
                identity.reset(token)

        accepted: list[asyncio.Task[httpx.Response]] = []
        try:
            for index in range(active + waiting):
                accepted.append(asyncio.create_task(submit(index)))
                if index < active:
                    await _until(lambda: len(started) == index + 1)
                else:
                    await _until(lambda: admission.waiting_count == index - active + 1)
            assert admission.active_count == active
            assert started == list(range(active))
            async with asyncio.timeout(1):
                refused = await submit(active + waiting)
            assert refused.status_code == 503
            assert started == list(range(active))
            for index, gate in enumerate(gates):
                gate.set()
                response = await accepted[index]
                assert response.status_code == 200 and response.json()["completeness"] == "complete"
                if index + active < len(gates):
                    await _until(lambda: len(started) == index + active + 1)
                    assert started[-1] == index + active
        finally:
            for task in accepted:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*accepted, return_exceptions=True)
        assert admission.active_count == admission.waiting_count == 0


async def test_discovery_failed_source_overload_keeps_healthy_sibling() -> None:
    config = source_settings(kernel_max_retries=0)
    blocked = [asyncio.Event() for _ in range(8)]
    kernel_calls = 0

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal kernel_calls
        if request.url.host == "summary.example.test":
            return httpx.Response(200, json=summary_manifest())
        index = kernel_calls
        kernel_calls += 1
        await blocked[index].wait()
        return httpx.Response(503) if index == 0 else httpx.Response(200, json=manifest_fixture())

    async with discovery_client(config, respond) as (client, sources):
        assert sources.discovery is not None
        lane, sibling = sources.discovery._lanes
        accepted: list[asyncio.Task[httpx.Response]] = []
        try:
            for index in range(8):
                accepted.append(asyncio.create_task(client.get("/api/catalog/products")))
                if index < 4:
                    await _until(lambda: kernel_calls == index + 1)
                else:
                    await _until(lambda: lane.admission.waiting_count == index - 3)
                await _until(lambda: sibling.admission.active_count == 0)
            response = await client.get("/api/catalog/products")
            assert response.status_code == 200 and response.json()["completeness"] == "partial"
            assert [item["product_id"] for item in response.json()["products"]] == ["synthetic_summary"]
            assert kernel_calls == 4
            blocked[0].set()
            assert (await accepted[0]).json()["completeness"] == "partial"
            await _until(lambda: kernel_calls == 5)
            for gate in blocked[1:]:
                gate.set()
            assert all(
                response.json()["completeness"] == "complete" for response in await asyncio.gather(*accepted[1:])
            )
            assert kernel_calls == 8
        finally:
            for task in accepted:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*accepted, return_exceptions=True)


async def test_discovery_overall_deadline_keeps_finished_results() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()
    config = source_settings(
        kernel_max_retries=0,
        catalog_source_timeout_seconds=1,
        catalog_total_timeout_seconds=0.5,
        preflight_cleanup_timeout_seconds=0.05,
    )

    async def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "summary.example.test":
            await started.wait()
            return httpx.Response(200, json=summary_manifest())
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async with discovery_client(config, respond) as (client, sources):
        result = await client.get("/api/catalog/products")
        assert result.status_code == 200 and result.json()["completeness"] == "partial"
        assert [product["product_id"] for product in result.json()["products"]] == ["synthetic_summary"]
        assert cancelled.is_set()
        assert sources.discovery is not None
        assert all(lane.admission.active_count == 0 for lane in sources.discovery._lanes)


async def test_catalog_source_events_are_correlated_safe_and_suppressed(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = source_settings(kernel_max_retries=0)
    logger_name = "app.composition.catalog_discovery"
    kernel_calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal kernel_calls
        if request.url.host == "summary.example.test":
            return httpx.Response(200, json=summary_manifest())
        kernel_calls += 1
        raise httpx.ConnectError("sensitive-outbound-credential-sentinel", request=request)

    token = request_id_context.set("any963-request-1")
    try:
        async with discovery_client(config, respond) as (client, _):
            with caplog.at_level(logging.INFO, logger=logger_name):
                for _ in range(3):
                    assert (await client.get("/api/catalog/products")).json()["completeness"] == "partial"
                assert kernel_calls == 3
                formatter = JsonFormatter()
                entries = [formatter.format(record) for record in caplog.records if record.name == logger_name]
                assert len(entries) == 1
                assert "sensitive-outbound" not in entries[0] and "kernel.example.test" not in entries[0]
                event = json.loads(entries[0])
                assert event["request_id"] == "any963-request-1"
                assert event["message"] == "catalog_source_outcome"
                assert event["fields"]["source_id"] == "platform-kernel"
                assert event["fields"]["reason"] == "source_unavailable"

        attempted = 0

        def unavailable_logger(*_args: object, **_kwargs: object) -> None:
            nonlocal attempted
            attempted += 1
            raise RuntimeError("sink unavailable")

        monkeypatch.setattr(logging.getLogger(logger_name), "log", unavailable_logger)
        async with discovery_client(config, respond) as (client, sources):
            assert (await client.get("/api/catalog/products")).json()["completeness"] == "partial"
            assert attempted > 0
            assert sources.discovery is not None
            assert all(lane.admission.active_count == 0 for lane in sources.discovery._lanes)
    finally:
        request_id_context.reset(token)


@pytest.mark.parametrize("termination", ["disconnect", "overall_expiry"])
async def test_discovery_cleanup_retains_source_capacity_until_stream_closes(termination: str) -> None:
    config = source_settings(
        backend_consumers=(backend_consumer(),),
        kernel_max_retries=0,
        preflight_max_active=1,
        preflight_max_waiting=0,
        catalog_source_timeout_seconds=1.5,
        catalog_total_timeout_seconds=0.45 if termination == "overall_expiry" else 1.5,
        preflight_cleanup_timeout_seconds=0.05,
    )
    calls = 0
    reading = asyncio.Event()
    closing = asyncio.Event()
    release = asyncio.Event()

    class HeldClose(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            reading.set()
            await asyncio.Event().wait()
            yield b""

        async def aclose(self) -> None:
            closing.set()
            await release.wait()

    def respond(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=HeldClose())
        return httpx.Response(200, json=manifest_fixture())

    async with source_resources(config, kernel_transport=httpx.MockTransport(respond)) as sources:
        assert sources.discovery is not None
        lane = sources.discovery._lanes[0]
        app = create_app()
        app.state.sources = sources
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal.test") as client:
            inbox = asyncio.Queue()
            inbox.put_nowait({"type": "http.request", "body": b"", "more_body": False})
            messages: list[dict] = []

            async def send(message: dict) -> None:
                messages.append(message)

            request_task = asyncio.create_task(
                app(
                    {
                        "type": "http",
                        "asgi": {"version": "3.0"},
                        "http_version": "1.1",
                        "scheme": "http",
                        "method": "GET",
                        "path": "/api/catalog/products",
                        "raw_path": b"/api/catalog/products",
                        "root_path": "",
                        "query_string": b"",
                        "headers": [],
                        "client": ("127.0.0.1", 1234),
                        "server": ("portal.test", 80),
                    },
                    inbox.get,
                    send,
                )
            )
            try:
                await asyncio.wait_for(reading.wait(), timeout=1)
                if termination == "disconnect":
                    inbox.put_nowait({"type": "http.disconnect"})
                await asyncio.wait_for(closing.wait(), timeout=1)
                await asyncio.wait_for(request_task, timeout=1)
                status = [message["status"] for message in messages if message["type"] == "http.response.start"]
                assert status == ([499] if termination == "disconnect" else [503])
                assert lane.admission.cleanup_pending_count == 1
                assert (await client.get("/api/catalog/products")).status_code == 503
                assert calls == 1
            finally:
                release.set()
                if not request_task.done():
                    request_task.cancel()
                await asyncio.gather(request_task, return_exceptions=True)
            await _until(lambda: lane.admission.active_count == 0)
            assert (await client.get("/api/catalog/products")).json()["completeness"] == "complete"
            assert calls == 2


async def test_catalog_retries_a_failed_source_on_each_new_request_and_recovers_immediately() -> None:
    config = source_settings(kernel_max_retries=0)
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.host == "summary.example.test":
            return httpx.Response(200, json=summary_manifest())
        calls += 1
        return httpx.Response(503) if calls < 3 else httpx.Response(200, json=manifest_fixture())

    async with discovery_client(config, respond) as (client, _):
        for expected_calls in (1, 2):
            assert (await client.get("/api/catalog/products")).json()["completeness"] == "partial"
            assert calls == expected_calls
        recovered = await client.get("/api/catalog/products")
        assert recovered.json()["completeness"] == "complete"
        assert [product["product_id"] for product in recovered.json()["products"]] == [
            "brief_decoder",
            "proposal_ai",
            "synthetic_summary",
        ]
        assert calls == 3


@pytest.mark.parametrize(
    "source,total",
    [(0.30, 0.90), (0.90, 0.30), (0.50, 0.90), (0.90, 0.50), (0.90, 0.10)],
)
async def test_catalog_timeout_environment_reaches_the_http_read(
    monkeypatch: pytest.MonkeyPatch,
    source: float,
    total: float,
) -> None:
    monkeypatch.setenv("CATALOG_SOURCE_TIMEOUT_SECONDS", str(source))
    monkeypatch.setenv("CATALOG_TOTAL_TIMEOUT_SECONDS", str(total))
    config = source_settings(backend_consumers=(backend_consumer(),), preflight_cleanup_timeout_seconds=0.25)
    clock = SimpleNamespace(monotonic=lambda: 100.0)
    monkeypatch.setattr(catalog_discovery, "time", clock)
    monkeypatch.setattr(preflight, "time", clock)

    def respond(request: httpx.Request) -> httpx.Response:
        shortest = min(source, total)
        assert request.extensions["timeout"]["read"] == pytest.approx(shortest - min(0.25, shortest / 2))
        return httpx.Response(200, json=manifest_fixture())

    async with discovery_client(config, respond) as (client, _):
        assert (await client.get("/api/catalog/products")).json()["completeness"] == "complete"


@pytest.mark.parametrize("name", ["CATALOG_SOURCE_TIMEOUT_SECONDS", "CATALOG_TOTAL_TIMEOUT_SECONDS"])
@pytest.mark.parametrize("invalid", ["-1", "0", "nan", "inf", "121"])
def test_invalid_catalog_timeout_environment_is_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, invalid: str
) -> None:
    monkeypatch.setenv(name, invalid)
    with pytest.raises(ValidationError, match=name.lower()):
        source_settings()

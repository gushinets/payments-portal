"""Anonymous product policy reads. No manifest, session or usage credentials."""

import asyncio
import json
import ssl
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.settings import Settings
from app.domains.catalog.free_quota import (
    FreeQuotaInvalid,
    FreeQuotaSource,
    FreeQuotaSourceNotFound,
    FreeQuotaUnavailable,
    KernelFreeQuota,
    PromptTuneFreeQuota,
)


class _KernelWire(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class _Frontend(_KernelWire):
    frontend_id: str
    type: Literal["web", "chrome_extension"]
    enabled: bool


class _RendererHint(_KernelWire):
    schema_ref: str
    renderer: Literal["json_schema"] = "json_schema"
    schema_version: int | None = None


class _Scenario(_KernelWire):
    scenario_id: str
    version: int
    allowed_next_actions: list[str] = Field(default_factory=list)
    input_renderer_hint: _RendererHint
    output_renderer_hint: _RendererHint


class _RuntimeConfig(_KernelWire):
    product_id: str
    frontend_ids: list[str]
    frontends: list[_Frontend]
    scenario_ids: list[str]
    scenarios: list[_Scenario]
    quota_summary: KernelFreeQuota | None
    allowed_ui_capabilities: list[str]


class _PromptConfig(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)

    prompt_input_max_chars: int
    free_quota: PromptTuneFreeQuota | None = None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("non-JSON number")


def _decode(body: bytes, source: FreeQuotaSource, product_id: str) -> KernelFreeQuota | PromptTuneFreeQuota | None:
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        if source is FreeQuotaSource.KERNEL:
            runtime = _RuntimeConfig.model_validate(data)
            if runtime.product_id != product_id:
                raise FreeQuotaInvalid()
            return runtime.quota_summary

        config = _PromptConfig.model_validate(data)
        if config.free_quota is None and "free_quota" in config.model_fields_set:
            raise FreeQuotaInvalid()
        return config.free_quota
    except (ValueError, RecursionError):
        raise FreeQuotaInvalid() from None


class PublicQuotaClient:
    def __init__(self, configuration: Settings, *, transport: httpx.AsyncBaseTransport | None) -> None:
        self._deadline = configuration.catalog_source_timeout_seconds
        self._max_bytes = configuration.kernel_max_response_bytes
        self._http = httpx.AsyncClient(
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=configuration.preflight_max_active,
                max_keepalive_connections=configuration.preflight_max_active,
            ),
            timeout=httpx.Timeout(
                configuration.kernel_connect_timeout_seconds, read=configuration.kernel_read_timeout_seconds
            ),
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def read(
        self, origin: str, source: FreeQuotaSource, product_id: str
    ) -> KernelFreeQuota | PromptTuneFreeQuota | None:
        path = f"/v1/products/{product_id}/runtime-config" if source is FreeQuotaSource.KERNEL else "/v1/config"
        url = httpx.URL(origin).copy_with(path=path, query=None, fragment=None)
        # build_request/get/stream would merge cookies from previous responses.
        request = httpx.Request(
            "GET",
            url,
            headers={"Accept": "application/json", "Accept-Encoding": "identity", "Cache-Control": "no-store"},
        )
        try:
            async with asyncio.timeout(self._deadline):
                response = await self._http.send(request, auth=None, stream=True)
                try:
                    if response.url != url:
                        raise FreeQuotaInvalid()
                    body = await self._read_body(response)
                finally:
                    await response.aclose()
                return _decode(body, source, product_id)
        except (TimeoutError, httpx.TransportError, ssl.SSLError):
            raise FreeQuotaUnavailable() from None
        except (httpx.InvalidURL, httpx.DecodingError):
            raise FreeQuotaInvalid() from None

    async def _read_body(self, response: httpx.Response) -> bytes:
        status = response.status_code
        if status == 404:
            raise FreeQuotaSourceNotFound()
        if status in (408, 429) or 500 <= status <= 599:
            raise FreeQuotaUnavailable()
        if (
            status != 200
            or response.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"
        ):
            raise FreeQuotaInvalid()
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise FreeQuotaInvalid()
        length = response.headers.get("content-length")
        if length is not None:
            try:
                if not length.isascii() or not length.isdigit() or int(length) > self._max_bytes:
                    raise FreeQuotaInvalid()
            except ValueError:
                raise FreeQuotaInvalid() from None
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > self._max_bytes:
                raise FreeQuotaInvalid()
            body.extend(chunk)
        return bytes(body)

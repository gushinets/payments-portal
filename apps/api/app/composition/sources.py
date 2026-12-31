from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

import httpx

from app.composition.catalog_discovery import CatalogDiscovery, discovery_policy
from app.core.settings import Settings
from app.core.errors import AppError
from app.domains.catalog.contracts import SourceProvenance
from app.domains.catalog.free_quota import FREE_QUOTA_SOURCES
from app.domains.catalog.technical_source import LEGACY_KERNEL_OWNERSHIP, TechnicalOwnership
from app.infrastructure.preflight import PreflightAdmission, PreflightCleanupPending, PreflightPolicy
from app.integrations.free_quota import PublicQuotaClient
from app.integrations.kernel.client import KernelNotConfigured, ManifestConnection, PlatformKernelClient
from app.integrations.lbx.client import LbxServerClient


class TechnicalSourceRefused(AppError):
    def __init__(self) -> None:
        super().__init__("technical_source_ownership_unavailable")


class TechnicalSourceNotFound(TechnicalSourceRefused):
    """No configured owner exists, unlike a conflicting retained owner."""


@dataclass(frozen=True)
class TechnicalSource:
    ownership: TechnicalOwnership
    products: frozenset[str] | None
    client: PlatformKernelClient
    origin: str | None = None


@dataclass(frozen=True)
class SourceResources:
    preflight: PreflightAdmission
    kernel: PlatformKernelClient | None
    lbx: LbxServerClient | None = None
    lbx_error: str | None = None
    billing: PreflightAdmission | None = None
    technical_sources: tuple[TechnicalSource, ...] = ()
    discovery: CatalogDiscovery | None = None
    public_quota: PublicQuotaClient | None = None
    legacy_kernel_origin: str | None = None
    kernel_mock_enabled: bool = False

    def _legacy_source(self) -> TechnicalSource:
        return TechnicalSource(LEGACY_KERNEL_OWNERSHIP, None, self.require_kernel(), self.legacy_kernel_origin)

    def technical_source(self, product_id: str, *, expected: TechnicalOwnership | None = None) -> TechnicalSource:
        if self.technical_sources:
            source = next(
                (item for item in self.technical_sources if item.products is None or product_id in item.products), None
            )
            if source is None:
                raise TechnicalSourceNotFound()
        else:
            source = self._legacy_source()
        if expected is not None and source.ownership != expected:
            raise TechnicalSourceRefused()
        return source

    def discovery_sources(self) -> tuple[TechnicalSource, ...]:
        if self.technical_sources:
            return tuple(source for source in self.technical_sources if source.products is None or source.products)
        return (self._legacy_source(),)

    def require_kernel(self) -> PlatformKernelClient:
        if self.kernel is None:
            raise KernelNotConfigured()
        return self.kernel

    def require_lbx(self) -> LbxServerClient:
        if self.lbx is None:
            raise AppError(self.lbx_error or "lbx_not_configured")
        return self.lbx


def build_manifest_clients(
    configuration: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None,
    max_connections: int | None = None,
    limit_discovery_only: bool = False,
) -> tuple[PlatformKernelClient | None, tuple[TechnicalSource, ...]]:
    kernel = (
        PlatformKernelClient(
            configuration,
            provenance=(
                SourceProvenance.SIMULATED if configuration.kernel_mock_enabled else SourceProvenance.CONFIGURED_SOURCE
            ),
            transport=transport,
            max_connections=max_connections
            if not limit_discovery_only or not configuration.backend_consumers
            else None,
        )
        if configuration.kernel_base_url
        else None
    )
    technical_sources = tuple(
        TechnicalSource(
            TechnicalOwnership(consumer.technical_source_id, consumer.consumer_id),
            consumer.allowed_products,
            PlatformKernelClient(
                configuration,
                provenance=(
                    SourceProvenance.SIMULATED
                    if consumer.consumer_id == "platform-kernel" and configuration.kernel_mock_enabled
                    else SourceProvenance.CONFIGURED_SOURCE
                ),
                connection=ManifestConnection(consumer.backend_base_url, consumer.portal_to_backend_current_secret),
                transport=transport,
                max_connections=max_connections if not limit_discovery_only or consumer.allowed_products else None,
            ),
            origin=consumer.backend_base_url,
        )
        for consumer in configuration.backend_consumers
    )
    return kernel, technical_sources


@asynccontextmanager
async def source_resources(
    configuration: Settings,
    *,
    kernel_transport: httpx.AsyncBaseTransport | None = None,
    lbx_transport: httpx.AsyncBaseTransport | None = None,
    public_quota_transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[SourceResources]:
    """Compose once per app lifespan or normal operator CLI operation.

    Only explicit dev/test configuration permits a provisional counterpart.
    Provenance is assigned here, never derived from its URL or wire response.
    The explicit development mock remains SIMULATED through URL changes.
    Other configured endpoints are CONFIGURED_SOURCE, never conformance approval.
    No client/pool is initialized at all for an unconfigured source.
    Admission limits are process-local. The operator CLI acquires its shared
    local file lock before entering this resource scope and holds it through DB.
    """
    admission = PreflightAdmission(
        PreflightPolicy(
            total_timeout_seconds=configuration.preflight_total_timeout_seconds,
            cleanup_timeout_seconds=configuration.preflight_cleanup_timeout_seconds,
            max_active=configuration.preflight_max_active,
            max_waiting=configuration.preflight_max_waiting,
        )
    )
    billing = PreflightAdmission(
        PreflightPolicy(
            total_timeout_seconds=configuration.preflight_total_timeout_seconds,
            cleanup_timeout_seconds=configuration.preflight_cleanup_timeout_seconds,
            max_active=2,
            max_waiting=4,
        )
    )
    catalog_policy = discovery_policy(configuration)
    discovery_connections = configuration.preflight_max_active + catalog_policy.max_active
    kernel, technical_sources = build_manifest_clients(
        configuration, transport=kernel_transport, max_connections=discovery_connections, limit_discovery_only=True
    )
    lbx_error = configuration.lbx_configuration_error
    lbx = LbxServerClient(configuration, transport=lbx_transport) if lbx_error is None else None
    has_public_source = (
        any(consumer.allowed_products.intersection(FREE_QUOTA_SOURCES) for consumer in configuration.backend_consumers)
        if technical_sources
        else kernel is not None
    )
    public_quota = PublicQuotaClient(configuration, transport=public_quota_transport) if has_public_source else None
    resources = SourceResources(
        admission,
        kernel,
        lbx,
        lbx_error,
        billing,
        technical_sources,
        public_quota=public_quota,
        legacy_kernel_origin=configuration.kernel_base_url,
        kernel_mock_enabled=configuration.kernel_mock_enabled,
    )
    discovery = (
        CatalogDiscovery(
            resources.discovery_sources(),
            policy=catalog_policy,
            source_timeout_seconds=configuration.catalog_source_timeout_seconds,
        )
        if technical_sources or kernel is not None
        else None
    )
    try:
        yield replace(resources, discovery=discovery)
    finally:
        # A pending drain still owns the shared HTTP client.
        drains = [billing.aclose(), admission.aclose()]
        if discovery is not None:
            drains.append(discovery.aclose())
        if public_quota is not None:
            drains.append(public_quota.aclose())
        for result in await asyncio.gather(*drains, return_exceptions=True):
            if isinstance(result, BaseException):
                raise result
        try:
            async with asyncio.timeout(configuration.preflight_cleanup_timeout_seconds):
                results = await asyncio.gather(
                    *(
                        client.aclose()
                        for client in (kernel, lbx, *(item.client for item in technical_sources))
                        if client is not None
                    ),
                    return_exceptions=True,
                )
        except TimeoutError:
            raise PreflightCleanupPending() from None
        if any(isinstance(result, BaseException) for result in results):
            raise PreflightCleanupPending()

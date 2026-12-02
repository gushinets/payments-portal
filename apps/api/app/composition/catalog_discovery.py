"""Read-only live catalog aggregation, with one admission lane per source."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
import logging
import time
from typing import TYPE_CHECKING

from app.domains.catalog.preview import (
    CatalogCompleteness,
    CatalogDiscoveryResult,
    CatalogUnavailable,
    ProductPreview,
    list_product_previews,
)
from app.infrastructure.preflight import (
    PreflightAdmission,
    PreflightClosed,
    PreflightDeadlineExceeded,
    PreflightPolicy,
    PreflightSaturated,
)
from app.integrations.kernel.client import (
    KernelAuthenticationFailed,
    KernelManifestInvalid,
    KernelPoolTimeout,
    KernelScopeForbidden,
    KernelScopeMismatch,
    KernelTimeout,
    KernelUnavailable,
)

if TYPE_CHECKING:
    from app.composition.sources import TechnicalSource
    from app.core.settings import Settings


_LOG_INTERVAL_SECONDS = 15
_logger = logging.getLogger(__name__)


def discovery_policy(configuration: Settings) -> PreflightPolicy:
    cleanup = min(
        configuration.preflight_cleanup_timeout_seconds,
        configuration.catalog_total_timeout_seconds / 2,
        configuration.catalog_source_timeout_seconds / 2,
    )
    return PreflightPolicy(
        configuration.catalog_total_timeout_seconds,
        cleanup,
        max_active=min(4, configuration.preflight_max_active),
        max_waiting=min(4, configuration.preflight_max_waiting),
    )


class SourceUnavailableReason(StrEnum):
    TIMEOUT = "source_timeout"
    UNAVAILABLE = "source_unavailable"
    AUTHENTICATION = "authentication"
    SCOPE = "scope"
    INVALID_MANIFEST = "invalid_manifest"
    SATURATED = "saturated"
    DEADLINE = "deadline"
    CLOSED = "closed"


class _LogReason(StrEnum):
    SUCCESS = "success"


_DiagnosticReason = SourceUnavailableReason | _LogReason
_SOURCE_FAILURES = (
    KernelTimeout,
    KernelUnavailable,
    KernelAuthenticationFailed,
    KernelScopeForbidden,
    KernelScopeMismatch,
    KernelManifestInvalid,
)


@dataclass(frozen=True)
class SourceReadSuccess:
    products: tuple[ProductPreview, ...]


@dataclass(frozen=True)
class SourceReadUnavailable:
    reason: SourceUnavailableReason


@dataclass(frozen=True)
class _DiscoverySource:
    source: TechnicalSource
    admission: PreflightAdmission


class CatalogDiscovery:
    def __init__(
        self, sources: tuple[TechnicalSource, ...], *, policy: PreflightPolicy, source_timeout_seconds: float
    ) -> None:
        self._policy = policy
        self._source_timeout_seconds = source_timeout_seconds
        self._last_logged: dict[tuple[str, _DiagnosticReason], float] = {}
        self._lanes = tuple(_DiscoverySource(source, PreflightAdmission(policy)) for source in sources)

    async def read(self) -> CatalogDiscoveryResult:
        deadline = time.monotonic() + self._policy.total_timeout_seconds
        if not self._lanes:
            return CatalogDiscoveryResult((), CatalogCompleteness.COMPLETE)
        tasks = [asyncio.create_task(self._read_source(lane, deadline)) for lane in self._lanes]
        try:
            done, _ = await asyncio.wait(tasks, timeout=max(0.0, deadline - time.monotonic()))
            successes = [outcome for task in done if isinstance(outcome := task.result(), SourceReadSuccess)]
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if not successes:
            raise CatalogUnavailable()
        products = sorted(
            (product for success in successes for product in success.products), key=lambda item: item.product_id
        )
        completeness = CatalogCompleteness.COMPLETE if len(successes) == len(tasks) else CatalogCompleteness.PARTIAL
        return CatalogDiscoveryResult(tuple(products), completeness)

    async def _read_source(self, lane: _DiscoverySource, deadline: float) -> SourceReadSuccess | SourceReadUnavailable:
        started = time.monotonic()
        outcome = await self._read_lane(lane, deadline)
        elapsed = time.monotonic() - started
        source_id = lane.source.ownership.technical_source_id
        if isinstance(outcome, SourceReadSuccess):
            self._log(source_id, _LogReason.SUCCESS, elapsed, logging.DEBUG)
        else:
            self._log(source_id, outcome.reason, elapsed, logging.INFO)
        return outcome

    def _log(self, source_id: str, reason: _DiagnosticReason, elapsed: float, level: int) -> None:
        now = time.monotonic()
        key = (source_id, reason)
        if now < self._last_logged.get(key, float("-inf")) + _LOG_INTERVAL_SECONDS:
            return
        self._last_logged[key] = now
        fields = {"source_id": source_id, "reason": reason.value, "duration_ms": round(elapsed * 1000)}
        try:
            _logger.log(level, "catalog_source_outcome", extra={"structured": fields})
        except Exception:
            # A local diagnostic failure cannot change the catalog response.
            pass

    async def _read_lane(self, lane: _DiscoverySource, deadline: float) -> SourceReadSuccess | SourceReadUnavailable:
        try:
            async with lane.admission.operation(bound_scope=False, deadline=deadline) as budget:
                budget.limit_deadline(
                    time.monotonic() + self._source_timeout_seconds,
                    max_cleanup_seconds=self._policy.cleanup_timeout_seconds,
                )
                manifest = await lane.source.client.fetch_manifest(budget=budget, retry_pool_timeout=False)
                allowed = lane.source.products
                products = tuple(
                    item for item in list_product_previews(manifest) if allowed is None or item.product_id in allowed
                )
                budget.check()
                return SourceReadSuccess(products)
        except PreflightDeadlineExceeded:
            return SourceReadUnavailable(SourceUnavailableReason.DEADLINE)
        except (PreflightSaturated, KernelPoolTimeout):
            return SourceReadUnavailable(SourceUnavailableReason.SATURATED)
        except PreflightClosed:
            return SourceReadUnavailable(SourceUnavailableReason.CLOSED)
        except _SOURCE_FAILURES as error:
            return SourceReadUnavailable(_source_failure(error))

    async def aclose(self) -> None:
        results = await asyncio.gather(*(lane.admission.aclose() for lane in self._lanes), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result


def _source_failure(
    error: KernelTimeout
    | KernelUnavailable
    | KernelAuthenticationFailed
    | KernelScopeForbidden
    | KernelScopeMismatch
    | KernelManifestInvalid,
) -> SourceUnavailableReason:
    if isinstance(error, KernelTimeout):
        return SourceUnavailableReason.TIMEOUT
    if isinstance(error, KernelUnavailable):
        return SourceUnavailableReason.UNAVAILABLE
    if isinstance(error, KernelAuthenticationFailed):
        return SourceUnavailableReason.AUTHENTICATION
    if isinstance(error, (KernelScopeForbidden, KernelScopeMismatch)):
        return SourceUnavailableReason.SCOPE
    return SourceUnavailableReason.INVALID_MANIFEST

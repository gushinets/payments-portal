"""Select one configured owner, independently of catalog discovery and sales."""

from app.composition.sources import SourceResources, TechnicalSourceNotFound
from app.domains.catalog.contracts import SourceProvenance
from app.domains.catalog.free_quota import (
    FREE_QUOTA_SOURCES,
    FreeQuotaNotConfigured,
    FreeQuotaResult,
    FreeQuotaSource,
    FreeQuotaUnsupported,
)


async def public_free_quota(sources: SourceResources, product_id: str) -> FreeQuotaResult:
    source = FREE_QUOTA_SOURCES.get(product_id)
    if source is None:
        raise FreeQuotaUnsupported()
    if sources.public_quota is None:
        raise FreeQuotaNotConfigured()
    try:
        owner = sources.technical_source(product_id)
    except TechnicalSourceNotFound:
        raise FreeQuotaNotConfigured() from None
    if not owner.origin or (owner.products is None and source is not FreeQuotaSource.KERNEL):
        raise FreeQuotaNotConfigured()

    quota = await sources.public_quota.read(owner.origin, source, product_id)
    simulated = sources.kernel_mock_enabled and source is FreeQuotaSource.KERNEL
    provenance = SourceProvenance.SIMULATED if simulated else SourceProvenance.CONFIGURED_SOURCE
    return FreeQuotaResult(source, provenance, quota)

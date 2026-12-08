"""Live source admission for an accepted purchase's original offer."""

from starlette.concurrency import run_in_threadpool

from app.composition.sources import SourceResources, TechnicalSourceRefused
from app.core.settings import Settings
from app.domains.catalog.admission import SelectedCapabilityUnavailable, require_selected_capability
from app.domains.catalog.commercial_offer import OfferRefusalKind, SelectedOfferRefused
from app.domains.catalog.preview import CatalogProductNotFound, require_enabled_product
from app.domains.catalog.product_link import current_offer_fingerprint
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial
from app.domains.purchases.contracts import Purchase, PurchaseRefused
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded
from app.integrations.kernel.client import KernelError
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.current_offer import read_current_offer


TERMS_CHANGED = "purchase_terms_changed_after_preparation"


async def _matches_live_offer(
    client: LbxServerClient, configuration: Settings, purchase: Purchase, budget: PreflightBudget
) -> bool:
    accepted = purchase.accepted
    offer = await read_current_offer(client, selection=accepted.selection, configuration=configuration, budget=budget)
    # A credential rotation can retain the historical account ID. Compare both
    # offers in the current connection scope without changing the accepted digest.
    return offer.fingerprint == current_offer_fingerprint(
        configuration.lbx_external_billing_account_id, accepted.selection, accepted.offer
    )


async def verify_live_price(
    client: LbxServerClient,
    configuration: Settings,
    purchase: Purchase,
    budget: PreflightBudget,
) -> None:
    if purchase.accepted.provider_origin != configuration.lbx_provider_origin:
        raise PurchaseRefused("billing_connection_conflict", 409)
    try:
        matches = await _matches_live_offer(client, configuration, purchase, budget)
    except SelectedOfferRefused as error:
        if error.kind == OfferRefusalKind.NOT_SELLABLE:
            raise PurchaseRefused(TERMS_CHANGED, 409) from None
        raise PurchaseRefused("purchase_offer_unavailable", 409) from None
    if not matches:
        raise PurchaseRefused(TERMS_CHANGED, 409)


def require_configured_seller(configuration: Settings) -> None:
    if error := configuration.lbx_purchase_configuration_error:
        raise PurchaseRefused(error, 503)


async def matches_billing_offer(
    sources: SourceResources, configuration: Settings, purchase: Purchase, budget: PreflightBudget
) -> bool:
    try:
        return await _matches_live_offer(sources.require_lbx(), configuration, purchase, budget)
    except SelectedOfferRefused as error:
        if error.kind != OfferRefusalKind.NOT_SELLABLE:
            raise
        return False


async def verify_original_capability(sources: SourceResources, purchase: Purchase, budget: PreflightBudget) -> None:
    accepted = purchase.accepted
    source = sources.technical_source(accepted.selection.product_id, expected=accepted.ownership)
    manifest = await source.client.fetch_manifest(budget=budget)
    require_enabled_product(manifest, accepted.selection.product_id)
    if technical := accepted.technical_terms:
        try:
            require_selected_capability(
                manifest,
                product_id=technical.offer.product_id,
                metric_units={technical.offer.metric_key: technical.offer.unit},
            )
        except SelectedCapabilityUnavailable:
            # Keep consent and any possible-send history for recovery of this capability.
            raise PurchaseRefused("purchase_technical_terms_unavailable", 503) from None


async def live_original(
    sources: SourceResources,
    configuration: Settings,
    purchase: Purchase,
    factory: SessionFactory,
    *,
    budget: PreflightBudget,
) -> bool:
    # One total deadline spans customer ensure, original-offer checks and financial I/O.
    require_configured_seller(configuration)
    if purchase.accepted.seller_id != int(configuration.lbx_seller_organization_id):
        await run_in_threadpool(financial.changed_unsent_terms, factory, purchase)
        return False
    try:
        await verify_original_capability(sources, purchase, budget)
    except CatalogProductNotFound:
        await run_in_threadpool(financial.changed_unsent_terms, factory, purchase)
        return False
    if not await matches_billing_offer(sources, configuration, purchase, budget):
        await run_in_threadpool(financial.changed_unsent_terms, factory, purchase)
        return False
    return True


async def verify_one_time_offer(
    sources: SourceResources, configuration: Settings, purchase: Purchase, budget: PreflightBudget
) -> None:
    await verify_live_price(sources.require_lbx(), configuration, purchase, budget)
    try:
        await verify_original_capability(sources, purchase, budget)
    except (TechnicalSourceRefused, KernelError, CatalogProductNotFound, PreflightDeadlineExceeded) as error:
        raise PurchaseRefused(error.code, 503) from None

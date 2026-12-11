"""Live source admission for an accepted purchase's original offer."""

from starlette.concurrency import run_in_threadpool

from app.composition.sources import SourceResources
from app.core.settings import Settings
from app.domains.catalog.admission import SelectedCapabilityUnavailable, require_selected_capability
from app.domains.catalog.commercial_offer import OfferRefusalKind, SelectedOfferRefused
from app.domains.catalog.preview import CatalogProductNotFound, require_enabled_product
from app.domains.catalog.product_link import current_offer_fingerprint
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import financial
from app.domains.purchases.contracts import Purchase, PurchaseRefused
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.current_offer import read_current_offer


def require_configured_seller(configuration: Settings) -> None:
    if error := configuration.lbx_purchase_configuration_error:
        raise PurchaseRefused(error, 503)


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
    source = sources.technical_source(purchase.accepted.selection.product_id, expected=purchase.accepted.ownership)
    manifest = await source.client.fetch_manifest(budget=budget)
    try:
        require_enabled_product(manifest, purchase.accepted.selection.product_id)
        if technical := purchase.accepted.technical_terms:
            try:
                require_selected_capability(
                    manifest,
                    product_id=technical.offer.product_id,
                    metric_units={technical.offer.metric_key: technical.offer.unit},
                )
            except SelectedCapabilityUnavailable:
                # Keep consent and any possible-send history intact. The same
                # purchase may resume when its accepted capability is available;
                # current test-offer quantities never reprice this acceptance.
                raise PurchaseRefused("purchase_technical_terms_unavailable", 503) from None
        matches = await original_lbx_terms_match(sources, configuration, purchase, budget=budget)
    except CatalogProductNotFound:
        await run_in_threadpool(financial.changed_unsent_terms, factory, purchase)
        return False
    if not matches:
        await run_in_threadpool(financial.changed_unsent_terms, factory, purchase)
        return False
    return True


async def original_lbx_terms_match(
    sources: SourceResources, configuration: Settings, purchase: Purchase, *, budget: PreflightBudget
) -> bool:
    try:
        offer = await read_current_offer(
            sources.require_lbx(), selection=purchase.accepted.selection, configuration=configuration, budget=budget
        )
    except SelectedOfferRefused as error:
        if error.kind != OfferRefusalKind.NOT_SELLABLE:
            raise
        return False
    # Recompute immutable historical fields under the current comparison and
    # connection scope. Historical account FKs and accepted digests stay unchanged.
    return offer.fingerprint == current_offer_fingerprint(
        configuration.lbx_external_billing_account_id, purchase.accepted.selection, purchase.accepted.offer
    )

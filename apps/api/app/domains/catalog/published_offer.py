"""Shared admission for the technical offer on a published revision."""

from app.domains.catalog.admission import require_selected_capability
from app.domains.catalog.contracts import CapabilityManifest, SourceProvenance
from app.domains.catalog.product_link import OWNED_LINK_SCHEMA, QUANTITY_LINK_SCHEMA, ProductLinkDocument
from app.domains.catalog.technical_offer import TechnicalOffer


def require_published_offer(link: ProductLinkDocument, manifest: CapabilityManifest) -> TechnicalOffer:
    offer = link.technical_offer
    if offer is None or link.schema_version not in (QUANTITY_LINK_SCHEMA, OWNED_LINK_SCHEMA):
        raise ValueError("published technical offer required")
    if manifest.provenance != SourceProvenance.CONFIGURED_SOURCE:
        raise ValueError("configured technical source required")
    require_selected_capability(manifest, product_id=offer.product_id, metric_units={offer.metric_key: offer.unit})
    return offer

"""One attempt's scoped inventory conclusions and original local versions."""

from dataclasses import dataclass
from uuid import UUID

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.discovery import ProductDiscovery
from app.domains.billing.reconciliation_contracts import ReconciliationResult, SubscriptionProof
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete, PurchaseRefused


class InventoryStale(PurchaseInventoryIncomplete):
    """Local versions changed during this attempt; repeat with a fresh subject."""


@dataclass(frozen=True)
class InventoryCandidateProof:
    purchase: Purchase
    provider_id: str | None
    proof: SubscriptionProof | None
    # The caller has already checked the provider customer's original key in this attempt.
    customer_verified: bool


@dataclass(frozen=True)
class InventoryResult:
    customer: CustomerOpen
    purchases: tuple[Purchase, ...]
    conflicts: tuple[UUID, ...]
    pending: tuple[UUID, ...]
    complete: bool
    products: tuple[ProductDiscovery, ...] = ()
    sources: tuple[ReconciliationResult, ...] = ()
    discovery_ids: tuple[UUID, ...] = ()
    late_incomplete_products: frozenset[str] = frozenset()

    def reads_incomplete(self, product_id: str, *, primary: bool = False) -> bool:
        # A primary decision needs its product's complete proof. Financial
        # admission also needs the customer-wide inventory to be complete.
        if product_id in self.late_incomplete_products:
            return True
        if primary:
            product = next((item for item in self.products if item.product_id == product_id), None)
            return product is None or not product.complete
        return not self.complete

    def require_clear(self, purchase: Purchase, *, original: bool = False, primary: bool = False) -> None:
        if purchase.id in self.conflicts:
            raise PurchaseRefused("purchase_existing_subscription_review", 409)
        product_id = purchase.accepted.selection.product_id
        relevant = {
            item.id
            for item in self.purchases
            if (
                item.accepted.selection.product_id == product_id
                if primary
                else item.accepted.selection.tariff_id == purchase.accepted.selection.tariff_id
            )
        }
        if self.reads_incomplete(product_id, primary=primary) or any(
            (identity != purchase.id or not original) and identity in relevant for identity in self.pending
        ):
            raise PurchaseInventoryIncomplete()

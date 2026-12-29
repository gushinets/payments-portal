import type { CatalogPeriodicAllowance, CatalogProductResponse, PurchaseReviewResponse } from "@/generated/api-contracts/types.gen";
import { isCommercialProduct } from "@/shared/config/products";

function hasQuantity(value: CatalogPeriodicAllowance, oneTime: boolean): boolean {
  return Number.isSafeInteger(value.quantity) && value.quantity >= (oneTime ? 1 : 0) && !!value.unit?.trim();
}

// Only for new sales. An accepted snapshot keeps its own historical meaning.
export function saleAvailable(productId: string, evidence: CatalogProductResponse | PurchaseReviewResponse): boolean {
  if (productId !== evidence.product_id || !isCommercialProduct(productId)) return false;

  if ("availability" in evidence) {
    const offer = evidence.offer;
    if (evidence.availability !== "CURRENT_OFFER" || !offer?.money?.currency ||
        offer.billing_provenance !== "CONFIGURED_SOURCE") return false;
    const { one_time: pack, periodic } = offer;
    if (pack) {
      return periodic == null && !!pack.product_name?.trim() && !!pack.amount && hasQuantity(pack, true);
    }
    return evidence.kernel_provenance === "CONFIGURED_SOURCE" && !!periodic && hasQuantity(periodic, false) &&
      !!offer.period && !!offer.money.recurring_amount && !!offer.money.connection_amount;
  }

  const technical = evidence.technical_terms;
  const offer = technical?.offer;
  const oneTime = evidence.terms.one_time_amount != null;
  return !!evidence.expected_technical_terms_digest?.trim() && !!evidence.documents.length &&
    technical?.provenance === "CONFIGURED_SOURCE" && offer?.product_id === productId &&
    offer.quantity_mode === (oneTime ? "fixed_per_purchase" : "fixed_per_cycle") &&
    hasQuantity(offer, oneTime);
}

export type CheckoutTarget = (
  | { kind: "plain" | "account" | "invalid" }
  | { kind: "product"; productId: string }
  | { kind: "purchase"; purchaseId: string }
) & { notice?: boolean };

type Query = Partial<Record<"product" | "purchase" | "purchaseUnavailable", string | string[]>>;
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;

export function parseCheckout({ product, purchase, purchaseUnavailable }: Query): CheckoutTarget {
  const notice = purchaseUnavailable === "1";
  if ((purchaseUnavailable !== undefined && !notice) || (product !== undefined && purchase !== undefined)) {
    return { kind: "invalid" };
  }
  if (purchase !== undefined) {
    return typeof purchase === "string" && uuid.test(purchase)
      ? { kind: "purchase", purchaseId: purchase.toLowerCase(), notice } : { kind: "invalid" };
  }
  if (product !== undefined) {
    return typeof product === "string" && product.trim() && Array.from(product).length <= 1024
      ? { kind: "product", productId: product, notice } : { kind: "invalid" };
  }
  return { kind: notice ? "account" : "plain", notice };
}

export function checkoutFromParams(query: URLSearchParams): CheckoutTarget {
  function value(key: string) {
    const values = query.getAll(key);
    return values.length > 1 ? values : values[0];
  }
  return parseCheckout({
    product: value("product"), purchase: value("purchase"), purchaseUnavailable: value("purchaseUnavailable")
  });
}

export function checkoutFromHistory(): CheckoutTarget {
  const target = checkoutFromParams(new URLSearchParams(window.location.search));
  return target.kind === "plain" && window.history.state?.accountView ? { kind: "account" } : target;
}

export function checkoutHref(target: CheckoutTarget): string {
  const params = new URLSearchParams();
  if (target.notice) params.set("purchaseUnavailable", "1");
  if (target.kind === "product") params.set("product", target.productId);
  if (target.kind === "purchase") params.set("purchase", target.purchaseId);
  return `/account${params.size ? "?" + params.toString() : ""}#billing`;
}

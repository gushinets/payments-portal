import { expect, it } from "vitest";
import { checkoutHref, parseCheckout } from "@/shared/config/checkout";

it.each([
  { product: "" }, { product: " " }, { product: "a".repeat(1025) }, { product: ["a", "b"] },
  { purchase: "unknown" }, { purchase: ["a", "a"] }, { purchase: "", product: "a" },
  { purchaseUnavailable: ["1", "1"] }, { purchaseUnavailable: "0" }
])("rejects malformed or competing selectors %j", (query) => {
  expect(parseCheckout(query)).toEqual({ kind: "invalid" });
});

it("round trips an opaque product once within the fixed account destination", () => {
  const productId = "Контракт +/&?#=%2F";
  const href = checkoutHref({ kind: "product", productId, notice: true });
  const url = new URL(href, "https://portal.test");
  expect(url.pathname).toBe("/account");
  expect(url.hash).toBe("#billing");
  expect(parseCheckout(Object.fromEntries(url.searchParams))).toEqual({ kind: "product", productId, notice: true });
  expect(parseCheckout({ product: "💼".repeat(1024) }).kind).toBe("product");
  expect(parseCheckout({ purchaseUnavailable: "1" })).toEqual({ kind: "account", notice: true });
  expect(parseCheckout({}).kind).toBe("plain");
});

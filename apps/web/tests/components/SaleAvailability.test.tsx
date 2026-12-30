import { act, cleanup, render, fireEvent, screen, within } from "@testing-library/react";
import { AccountBilling } from "@/features/billing";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProductCheckout, withAccountReads } from "../fixtures/checkout";
import { ProductDetailContent } from "@/features/catalog/ProductDetailContent";
import type { PurchaseIntentResponse } from "@/generated/api-contracts/types.gen";
import ru from "@/messages/ru.json";
import { sessionStorageKey } from "@/shared/api/auth";
import { configuredProduct, simulatedProduct } from "../fixtures/catalog";
import { configuredReview as purchaseReview, purchaseUser, savedPurchase } from "../fixtures/purchase";
import { renderWithIntl } from "../setup/render-with-intl";

const messages = ru;
const json = (payload: unknown, status = 200) => Response.json(payload, { status });
const review = vi.fn();
const confirm = vi.fn();
const advance = vi.fn();
const bootstrap = vi.fn();
const catalog = vi.fn();
let owned: PurchaseIntentResponse | null;

beforeEach(() => {
  window.localStorage.setItem(sessionStorageKey, "synthetic-portal-session");
  owned = null;
  catalog.mockReset().mockImplementation(() => json(configuredProduct));
  review.mockReset().mockImplementation(() => json(purchaseReview));
  confirm.mockReset().mockImplementation(() => json({ ...savedPurchase, state: "created" }));
  advance.mockReset().mockImplementation(() => json(savedPurchase));
  bootstrap.mockReset();
  vi.stubGlobal("fetch", withAccountReads(async (input, init) => {
    switch (new URL(String(input)).pathname) {
      case "/api/catalog/free-quota/proposal_ai": return json({ detail: { code: "free_quota_unavailable" } }, 503);
      case "/api/catalog/products/proposal_ai": return catalog();
      case "/api/auth/session": return json({ authenticated: true, user: purchaseUser });
      case `/api/purchase-intents/${savedPurchase.purchase_intent_id}`: return json(savedPurchase);
      case "/api/purchase-intents/current": return json({ purchase: owned });
      case "/api/purchases/review": return review();
      case "/api/purchase-intents": return confirm(init);
      case `/api/purchase-intents/${savedPurchase.purchase_intent_id}/advance`: return advance();
      case "/api/billing/widget-bootstrap": return bootstrap();
      default: throw new Error("unexpected_synthetic_request");
    }
  }));
});

afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.localStorage.clear(); });

function panel(selected: boolean) {
  return <NextIntlClientProvider locale="ru" messages={messages}>
    <AccountBilling userId={purchaseUser.user_id} emailVerified onNavigate={() => {}}
      target={selected ? { kind: "product", productId: "proposal_ai" } : { kind: "account" }} />
  </NextIntlClientProvider>;
}

function renderCheckout() {
  return renderWithIntl(<ProductCheckout />, { locale: "ru", messages });
}

async function accept() {
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  fireEvent.click(await screen.findByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm }));
}

const packageTerms = { product_name: "Proposal Assistant", amount: "10.00", quantity: 7, unit: "generation" };
const invalidOffers: readonly (readonly [string, unknown])[] = [
  ["old payload", simulatedProduct],
  ["price only", { ...simulatedProduct, kernel_provenance: "CONFIGURED_SOURCE" }],
  ["wrong product", { ...configuredProduct, product_id: "brief_decoder" }],
  ["simulated", { ...configuredProduct, kernel_provenance: "SIMULATED" }],
  ["unsupported", { ...configuredProduct, availability: "OFFER_UNSUPPORTED" }],
  ["no offer", { ...configuredProduct, offer: null }],
  ["ambiguous", { ...configuredProduct, offer: { ...configuredProduct.offer, one_time: packageTerms } }],
  ["empty package", { ...configuredProduct, offer: { ...simulatedProduct.offer, one_time: { ...packageTerms, quantity: 0 } } }],
  ...[null, { quantity: 7 }, { unit: "generation" }, { quantity: 7, unit: "  " },
    ...[-1, 0.5, Number.MAX_SAFE_INTEGER + 1].map((quantity) => ({ quantity, unit: "generation" }))
  ].map((periodic) => [JSON.stringify(periodic), { ...configuredProduct, offer: { ...configuredProduct.offer, periodic } }] as const)
] as const;

it.each(invalidOffers)("hides prices and new sales for %s but preserves the accepted purchase", async (_, product) => {
  catalog.mockImplementation(async () => json(product));
  const detail = <ProductDetailContent productId="proposal_ai">{null}</ProductDetailContent>;
  const view = renderWithIntl(detail, { locale: "ru", messages });
  expect(await screen.findByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
  expect(screen.queryByText(/RUB/)).toBeNull();
  expect(screen.queryByRole("link", { name: ru.ProductConditions.subscribe })).toBeNull();
  expect(screen.queryByRole("link", { name: ru.ProductConditions.buyPackage })).toBeNull();
  expect(document.querySelector('[href="#purchase"]')).toBeNull();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  view.unmount();

  owned = savedPurchase;
  const held = renderWithIntl(detail, { locale: "ru", messages });
  expect(await screen.findByRole("link", { name: ru.ProductConditions.continue }))
    .toHaveAttribute("href", `/ru/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  expect(screen.queryByText(ru.Purchase.acceptedTerms)).toBeNull();
  expect(screen.queryByRole("link", { name: ru.ProductConditions.subscribe })).toBeNull();
  expect(screen.getByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
  held.unmount();
  renderCheckout();
  fireEvent.click(await screen.findByText(ru.Purchase.acceptedTerms));
  expect(screen.getByText(ru.Purchase.simulatedTerms)).toBeVisible();
  expect(screen.getByText("100 generation")).toBeVisible();
  expect(review).not.toHaveBeenCalled();
});

const technical = purchaseReview.technical_terms!;
it.each([
  { technical_terms: null },
  { technical_terms: savedPurchase.accepted.technical_terms },
  { product_id: "other" },
  { expected_technical_terms_digest: null },
  { documents: [] },
  ...[{ quantity_mode: "fixed_per_purchase" }, { product_id: "other" }, { quantity: -1 }, { unit: " " }]
    .map((patch) => ({ technical_terms: { ...technical, offer: { ...technical.offer, ...patch } } }))
])("requires a fresh published review before consent %#", async (patch) => {
  review.mockResolvedValueOnce(json({ ...purchaseReview, ...patch }));
  renderCheckout();
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  expect(await screen.findByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByText(/RUB/)).toBeNull();
  expect(confirm).not.toHaveBeenCalled();
});

const refusals = [
  [409, "purchase_offer_unavailable"],
  [503, "purchase_technical_terms_unavailable"],
  [503, "catalog_product_not_found"],
  [409, "terms_changed"]
] as const;

it.each(refusals)("discards rejected confirmation %s %s until current and catalog are checked again", async (status, code) => {
  confirm.mockResolvedValueOnce(json({ detail: { code, request_id: "scope-123" } }, status));
  renderCheckout();
  await accept();
  expect(await screen.findByRole("alert")).toHaveTextContent("scope-123");
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByText(/RUB/)).toBeNull();
  for (const name of [ru.Purchase.confirm, ru.Purchase.retryConfirm, ru.Purchase.buy]) {
    expect(screen.queryByRole("button", { name })).toBeNull();
  }
  expect(advance).not.toHaveBeenCalled();
  expect(bootstrap).not.toHaveBeenCalled();
  catalog.mockResolvedValueOnce(json({ detail: { code: "catalog_unavailable" } }, 503));
  fireEvent.click(screen.getByRole("button", { name: ru.CatalogPreview.checkAvailability }));
  expect(await screen.findByText(ru.CatalogPreview.failed)).toBeVisible();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: ru.CatalogPreview.retry }));
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(review).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm }));
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(confirm.mock.calls[0][0].headers["Idempotency-Key"]).not.toBe(confirm.mock.calls[1][0].headers["Idempotency-Key"]);
});

it.each(refusals)("a retry refusal %s %s does not settle the earlier lost response", async (status, code) => {
  confirm.mockRejectedValueOnce(new TypeError("lost")).mockResolvedValueOnce(json({ detail: { code } }, status));
  renderCheckout();
  await accept();
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.retryConfirm }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
  expect(screen.getByRole("checkbox")).toBeDisabled();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  expect(confirm.mock.calls[1][0].headers["Idempotency-Key"]).toBe(confirm.mock.calls[0][0].headers["Idempotency-Key"]);
  expect(confirm.mock.calls[1][0].body).toBe(confirm.mock.calls[0][0].body);
  owned = savedPurchase;
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh }));
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(advance).not.toHaveBeenCalled();
});

it("adopts a held purchase on refusal recovery before a new review", async () => {
  confirm.mockResolvedValueOnce(json({ detail: { code: "purchase_offer_unavailable" } }, 409));
  renderCheckout();
  await accept();
  await screen.findByRole("alert");
  owned = savedPurchase;
  fireEvent.click(screen.getByRole("button", { name: ru.CatalogPreview.checkAvailability }));
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(review).toHaveBeenCalledTimes(1);
  expect(confirm).toHaveBeenCalledTimes(1);
});

it("retains the accepted snapshot on a post-pin missing product error", async () => {
  advance.mockResolvedValueOnce(json({ detail: { code: "catalog_product_not_found" } }, 503));
  renderCheckout();
  await accept();
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.offer);
  expect(screen.getByText(ru.Purchase.acceptedTerms)).toBeVisible();
  const billing = within(screen.getByRole("region", { name: ru.Billing.title }));
  expect(billing.getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
});


it("closing and reopening the gate invalidates a draft, including late review responses", async () => {
  const view = render(panel(true));
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  fireEvent.click(await screen.findByRole("checkbox"));
  view.rerender(panel(false));
  expect(screen.queryByRole("checkbox")).toBeNull();
  view.rerender(panel(true));
  expect(screen.queryByRole("checkbox")).toBeNull();
  let finish!: (response: Response) => void;
  review.mockReturnValueOnce(new Promise<Response>((resolve) => { finish = resolve; }));
  const buy = await screen.findByRole("button", { name: ru.Purchase.buy });
  await act(async () => fireEvent.click(buy));
  expect(review).toHaveBeenCalledTimes(2);
  view.rerender(panel(false));
  view.rerender(panel(true));
  await act(async () => finish(json(purchaseReview)));
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(confirm).not.toHaveBeenCalled();
});

it("returns to the pending confirmation without requiring another preview", async () => {
  let finish!: (response: Response) => void;
  confirm.mockReturnValueOnce(new Promise<Response>((resolve) => { finish = resolve; }));
  const view = render(panel(true));
  await accept();
  view.rerender(panel(false));
  expect(screen.queryByRole("checkbox")).toBeNull();
  catalog.mockRejectedValueOnce(new TypeError("offline"));
  await act(async () => view.rerender(panel(true)));
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  await act(async () => finish(json(savedPurchase)));
  expect(catalog).toHaveBeenCalledTimes(1);
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(confirm).toHaveBeenCalledTimes(1);
});

it("replaces a previous price and quantity with the latest zero-quantity review", async () => {
  review.mockReturnValueOnce(json({
    ...purchaseReview, technical_terms: { ...technical, offer: { ...technical.offer, quantity: 0 } }
  }));
  renderCheckout();
  expect(await screen.findByText("7 generation")).toBeVisible();
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(screen.getByText("0 generation")).toBeVisible();
  expect(screen.queryByText("7 generation")).toBeNull();
  expect(screen.queryByText(ru.CatalogPreview.previewNote)).toBeNull();
});

it("accepts a one-time package without a recurring allowance", async () => {
  catalog.mockReturnValueOnce(json({ ...configuredProduct, offer: { ...simulatedProduct.offer, one_time: packageTerms } }));
  review.mockReturnValueOnce(json({
    ...purchaseReview,
    terms: { ...purchaseReview.terms, one_time_amount: packageTerms.amount, product_name: packageTerms.product_name },
    technical_terms: { ...technical, offer: { ...technical.offer, quantity_mode: "fixed_per_purchase", quantity: 7 } }
  }));
  renderCheckout();
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(screen.queryByText(ru.CatalogPreview.recurring)).toBeNull();
  expect(screen.queryByText(ru.CatalogPreview.period)).toBeNull();
});

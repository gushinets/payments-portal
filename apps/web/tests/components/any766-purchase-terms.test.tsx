import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { NextIntlClientProvider } from "next-intl";
import { ProductCheckout, withAccountReads } from "../fixtures/checkout";
import { PurchaseTerms } from "@/features/billing/PurchaseTerms";
import type { PurchaseIntentResponse, PurchaseReviewResponse } from "@/generated/api-contracts/types.gen";
import ru from "@/messages/ru.json";
import { sessionStorageKey } from "@/shared/api/auth";
import { purchaseReview, savedPurchase } from "../fixtures/purchase";
import { configuredProduct } from "../fixtures/catalog";
import { renderWithIntl } from "../setup/render-with-intl";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function review(quantity: number): PurchaseReviewResponse {
  return {
    ...purchaseReview,
    technical_terms: {
      ...purchaseReview.technical_terms!, provenance: "CONFIGURED_SOURCE", source_version: "product-link-v3",
      offer: { product_id: "proposal_ai", metric_key: "proposal_ai.generations", unit: "generation", quantity, quantity_mode: "fixed_per_cycle" },
    },
  };
}

it.each([0, 7, Number.MAX_SAFE_INTEGER])("shows the exact configured quantity %s and unit independently of commercial quantity", (quantity) => {
  renderWithIntl(<PurchaseTerms review={review(quantity)} />, { locale: "ru", messages: ru });
  const technical = within(screen.getByText(ru.Purchase.technicalLimit).parentElement!);
  expect(technical.getByText(`${quantity.toLocaleString("ru-RU")} generation`.replaceAll("\u00a0", " "))).toBeVisible();
  expect(technical.getByText("proposal_ai.generations")).toBeVisible();
  expect(screen.queryByText(ru.Purchase.simulatedTerms)).not.toBeInTheDocument();
  const commercial = within(screen.getByText(ru.CatalogPreview.quantity).parentElement!);
  expect(commercial.getByText("1")).toBeVisible();
  expect(document.body).not.toHaveTextContent(/unlimited|безлимит/i);
});

it("keeps simulated history labelled and legacy technical quantity unknown", () => {
  const view = renderWithIntl(<PurchaseTerms review={purchaseReview} />, { locale: "ru", messages: ru });
  expect(screen.getByText(ru.Purchase.simulatedTerms)).toBeVisible();
  view.rerender(<NextIntlClientProvider locale="ru" messages={ru}><PurchaseTerms review={{ ...purchaseReview, technical_terms: null, expected_technical_terms_digest: null }} /></NextIntlClientProvider>);
  expect(screen.getByText(ru.Purchase.technicalUnknown)).toBeVisible();
  expect(screen.queryByText(ru.Purchase.simulatedTerms)).not.toBeInTheDocument();
  expect(screen.queryByText("100 generation")).not.toBeInTheDocument();
});

it("shows the one-time price and retained package terms without a renewal period", () => {
  const accepted = review(7);
  renderWithIntl(<PurchaseTerms review={{
    ...accepted,
    terms: { ...accepted.terms, product_name: "Proposal Assistant", one_time_amount: "10.00", recurring_amount: "0.00", connection_amount: "0.00" },
    technical_terms: {
      ...accepted.technical_terms!,
      offer: { ...accepted.technical_terms!.offer, quantity_mode: "fixed_per_purchase" },
    },
  }} />, { locale: "ru", messages: ru });
  expect(screen.getByText("Proposal Assistant")).toBeVisible();
  expect(screen.getByText(ru.CatalogPreview.oneTimePrice).parentElement).toHaveTextContent("10,00 RUB");
  const paymentTerms = within(screen.getByText(ru.CatalogPreview.terms).parentElement!);
  expect(paymentTerms.getByText(/Пакет действует бессрочно\./)).toBeVisible();
  expect(paymentTerms.getByText(/Автоматических платежей нет\./)).toBeVisible();
  const packageQuantity = within(screen.getByText("Количество в пакете").parentElement!);
  expect(packageQuantity.getByText("7 generation")).toBeVisible();
  expect(screen.queryByText(ru.Purchase.technicalLimit)).not.toBeInTheDocument();
  expect(screen.queryByText(ru.CatalogPreview.recurring)).not.toBeInTheDocument();
  expect(screen.queryByText(ru.CatalogPreview.period)).not.toBeInTheDocument();
});

it("opens checkout from an agreement prepared for an unpaid one-time purchase", async () => {
  window.localStorage.setItem(sessionStorageKey, "synthetic-session");
  const prepared: PurchaseIntentResponse = {
    ...savedPurchase, state: "preparing", one_time_payment_ready: true,
    accepted: { ...purchaseReview, terms: { ...purchaseReview.terms, one_time_amount: "10.00" } },
  };
  vi.stubGlobal("fetch", withAccountReads(async () => Response.json({ purchase: prepared }), () => [prepared]));
  renderWithIntl(<ProductCheckout />, { locale: "ru", messages: ru });
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  expect(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue(prepared.purchase_intent_id);
  expect(within(screen.getByRole("region", { name: ru.Billing.title })).queryByRole("button", { name: ru.Purchase.continue })).not.toBeInTheDocument();
});

it("updates the one-time purchase page when the queued recovery finishes", async () => {
  window.localStorage.setItem(sessionStorageKey, "synthetic-session");
  const review: PurchaseIntentResponse = {
    ...savedPurchase, state: "manual_review", reason: "purchase_outcome_unknown", one_time_payment_ready: false,
    accepted: { ...purchaseReview, terms: { ...purchaseReview.terms, one_time_amount: "10.00" } },
  };
  const pending = { ...review, reason: "purchase_pending" };
  const linked = { ...review, state: "linked", reason: null };
  let advances = 0;
  let statusReads = 0;
  let assigned = false;
  vi.stubGlobal("fetch", withAccountReads(async (input) => {
    const path = new URL(String(input)).pathname;
    if (path.endsWith("/current")) return Response.json({ purchase: review });
    if (path.endsWith("/advance")) {
      advances++;
      return Response.json(pending);
    }
    if (path.endsWith(review.purchase_intent_id)) {
      statusReads++;
      return Response.json(assigned ? linked : pending);
    }
    throw new Error(`Unexpected test request ${path}`);
  }, () => [review]));
  renderWithIntl(<ProductCheckout />, { locale: "ru", messages: ru });
  const recover = await screen.findByRole("button", { name: ru.Purchase.recover });
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(recover); });
  expect(advances).toBe(1);

  await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
  expect(statusReads).toBe(1);
  expect(screen.getByText(ru.Purchase.states.awaiting_external_result)).toBeVisible();
  expect(screen.queryByRole("button", { name: ru.Purchase.recover })).not.toBeInTheDocument();

  await act(async () => { await vi.advanceTimersByTimeAsync(5 * 60_000); });
  assigned = true;
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(screen.getByRole("heading", { name: ru.Purchase.oneTimePackage })).toBeVisible();
  const completedReads = statusReads;
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(statusReads).toBe(completedReads);
});

it("updates selected quantity before a new consent while retaining the original review object", () => {
  const original = review(7);
  const view = renderWithIntl(<PurchaseTerms review={original} />, { locale: "ru", messages: ru });
  expect(screen.getByText("7 generation")).toBeVisible();
  view.rerender(<NextIntlClientProvider locale="ru" messages={ru}><PurchaseTerms review={review(8)} /></NextIntlClientProvider>);
  expect(screen.getByText("8 generation")).toBeVisible();
  expect(screen.queryByText("7 generation")).not.toBeInTheDocument();
  expect(original.technical_terms!.offer.quantity).toBe(7);
});

it("shows configured terms before consent and requires unchecked consent again after a quantity change", async () => {
  window.localStorage.setItem(sessionStorageKey, "synthetic-session");
  let currentReview = review(7);
  const confirmations: unknown[] = [];
  vi.stubGlobal("fetch", withAccountReads(async (input, init) => {
    const path = new URL(String(input)).pathname;
    if (path === "/api/catalog/products/proposal_ai") return Response.json(configuredProduct);
    if (path === "/api/purchase-intents/current") return Response.json({ purchase: null });
    if (path === "/api/purchases/review") return Response.json(currentReview);
    if (path === "/api/purchase-intents") {
      confirmations.push(JSON.parse(String(init?.body)));
      if (confirmations.length === 1) {
        currentReview = { ...review(8), revision_id: "66666666-6666-4666-8666-666666666666", expected_technical_terms_digest: "sha256:" + "f".repeat(64) };
        return Response.json({ detail: { code: "terms_changed" } }, { status: 409 });
      }
      return Response.json({ ...savedPurchase, accepted: currentReview, state: "created" });
    }
    if (path.endsWith("/advance")) return Response.json({ ...savedPurchase, accepted: currentReview });
    throw new Error("unexpected_synthetic_request");
  }));
  renderWithIntl(<ProductCheckout />, { locale: "ru", messages: ru });
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  await screen.findByRole("checkbox");
  expect(screen.getByText("7 generation")).toBeVisible();
  expect(screen.queryByText(ru.Purchase.simulatedTerms)).not.toBeInTheDocument();
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByRole("button", { name: ru.Purchase.confirm })).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.termsChanged);
  fireEvent.click(screen.getByRole("button", { name: ru.CatalogPreview.checkAvailability }));
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  expect(await screen.findByText("8 generation")).toBeVisible();
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByRole("button", { name: ru.Purchase.confirm })).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm }));
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(confirmations).toHaveLength(2);
  expect(confirmations[1]).toMatchObject({ revision_id: currentReview.revision_id, expected_technical_terms_digest: currentReview.expected_technical_terms_digest });
});

it.each([["one_time_payment_review", ru.Purchase.paymentReview], ["purchase_terms_changed_after_preparation", ru.Purchase.preparedTermsReview]])("shows operator review without a buyer recovery action for %s", async (reason, message) => {
  window.localStorage.setItem(sessionStorageKey, "synthetic-session");
  const purchase = { ...savedPurchase, state: "manual_review", reason, one_time_payment_ready: false,
    accepted: { ...purchaseReview, terms: { ...purchaseReview.terms, one_time_amount: "10.00" } } };
  const closed = { ...purchase, state: "resolved_no_external_effect", scope_held: false, reason: null };
  vi.stubGlobal("fetch", withAccountReads(async (input) => {
    const path = new URL(String(input)).pathname;
    if (path.endsWith("/current")) return Response.json({ purchase });
    if (path.endsWith(purchase.purchase_intent_id)) return Response.json(closed);
    throw new Error(`Unexpected test request ${path}`);
  }));
  renderWithIntl(<ProductCheckout />, { locale: "ru", messages: ru });
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByRole("button", { name: ru.Purchase.recover })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh }));
  expect(await screen.findByRole("button", { name: ru.CatalogPreview.checkAvailability })).toBeEnabled();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  expect(screen.queryByText(ru.Purchase.awaitingVerification)).not.toBeInTheDocument();
});

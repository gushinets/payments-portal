import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AccountClient } from "@/features/account";
import { CheckoutSessionProvider } from "@/features/billing";
import ru from "@/messages/ru.json";
import { sessionChangedEvent, sessionStorageKey } from "@/shared/api/auth";
import { LocaleSwitchProvider } from "@/shared/ui/locale-switching";
import { LocaleSwitcher } from "@/shared/ui/LocaleSwitcher";
import { configuredProduct } from "../fixtures/catalog";
import { emptyPaidState } from "../fixtures/paid-access";
import { configuredReview, purchaseUser, savedPurchase } from "../fixtures/purchase";

const productId = configuredProduct.product_id;
const productUrl = `/ru/account?product=${productId}#billing`;
const purchase = { ...savedPurchase, accepted: configuredReview };
const released = { ...purchase, state: "failed_before_external_effect", scope_held: false, reason: "terms_changed" };
const replacement = { ...purchase, purchase_intent_id: "55555555-5555-4555-8555-555555555555" };
const json = (value: unknown, status = 200) => Response.json(value, { status });
const button = (name: string) => screen.findByRole("button", { name });
const click = async (name: string) => fireEvent.click(await button(name));
const localeMenu = () => document.querySelector(".locale-switcher");
const status = vi.fn<() => Response>();
const current = vi.fn<() => Promise<Response>>();
const confirmation = vi.fn<() => Promise<Response>>();
const catalog = vi.fn<() => Response>();
const review = vi.fn<() => Response>();
const advance = vi.fn<() => Response>();
const confirmations: { key: string | null; body: BodyInit | null | undefined }[] = [];

beforeEach(() => {
  globalThis.__NEXT_INTL_PATHNAME__ = "/account";
  window.localStorage.setItem(sessionStorageKey, "checkout-session");
  window.history.replaceState(null, "", productUrl);
  confirmations.length = 0;
  current.mockReset().mockImplementation(async () => json({ purchase: null }));
  status.mockReset().mockImplementation(() => json(purchase));
  catalog.mockReset().mockImplementation(() => json(configuredProduct));
  review.mockReset().mockImplementation(() => json(configuredReview));
  confirmation.mockReset().mockImplementation(async () => json({ ...purchase, state: "created" }));
  advance.mockReset().mockImplementation(() => json(released));
  vi.stubGlobal("fetch", vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input));
    switch (url.pathname) {
      case "/api/auth/session": return json({ authenticated: true, user: purchaseUser });
      case "/api/auth/logout": return new Response(null, { status: 204 });
      case "/api/paid-access": return json(emptyPaidState());
      case "/api/paid-usage": return json({ access_revision: 0, items: [] });
      case "/api/purchase-intents/current": return current();
      case `/api/catalog/products/${productId}`: return catalog();
      case "/api/purchases/review": return review();
      case "/api/purchase-intents":
        if (init?.method !== "POST") return json({ purchases: [], next_cursor: null });
        confirmations.push({ key: new Headers(init.headers).get("Idempotency-Key"), body: init.body });
        return confirmation();
      case `/api/purchase-intents/${purchase.purchase_intent_id}/advance`: return advance();
      case `/api/purchase-intents/${purchase.purchase_intent_id}`: return status();
      case `/api/purchase-intents/${replacement.purchase_intent_id}`: return json(replacement);
      default: throw new Error("unexpected_request");
    }
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function checkoutPage(inAccount = true) {
  return <NextIntlClientProvider locale="ru" messages={ru}>
    <LocaleSwitchProvider>
      <LocaleSwitcher locale="ru" />
      <CheckoutSessionProvider>
        {inAccount && <AccountClient languageTag="ru" initialTarget={{ kind: "product", productId }} />}
      </CheckoutSessionProvider>
    </LocaleSwitchProvider>
  </NextIntlClientProvider>;
}

async function submit() {
  const page = render(checkoutPage());
  await click(ru.Purchase.buy);
  fireEvent.click(await screen.findByRole("checkbox"));
  expect(localeMenu()).toBeInTheDocument();
  await click(ru.Purchase.confirm);
  await waitFor(() => expect(confirmation).toHaveBeenCalledTimes(1));
  return page;
}

function viewAccount() {
  fireEvent.change(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase }), { target: { value: "" } });
  expect(window.location.search).toBe("");
  expect(screen.queryByRole("checkbox")).toBeNull();
}

async function back() {
  await act(async () => {
    const navigation = new Promise<void>((resolve) => window.addEventListener("popstate", () => resolve(), { once: true }));
    window.history.back();
    await navigation;
  });
}

it("blocks locale changes during the POST and recovery until the exact saved purchase is found", async () => {
  const response = Promise.withResolvers<Response>();
  const inspection = Promise.withResolvers<Response>();
  confirmation.mockReturnValueOnce(response.promise);
  await submit();
  expect(localeMenu()).toBeNull();
  current.mockClear().mockReturnValueOnce(inspection.promise);
  await act(async () => response.reject(new TypeError("lost response")));
  expect(current).toHaveBeenCalledTimes(1);
  expect(localeMenu()).toBeNull();
  await act(async () => inspection.resolve(json({ purchase: null })));
  await button(ru.Purchase.retryConfirm);
  expect(localeMenu()).toBeNull();
  current.mockResolvedValueOnce(json({ purchase: replacement }));
  await click(ru.Purchase.refresh);
  expect(await button(ru.Billing.pay)).toBeEnabled();
  expect(screen.getByRole("combobox")).toHaveValue(replacement.purchase_intent_id);
  expect(localeMenu()).toBeInTheDocument();
  expect(review).toHaveBeenCalledTimes(1);
  expect(confirmation).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it("releases the language menu on logout even if the previous session's POST fails late", async () => {
  const response = Promise.withResolvers<Response>();
  confirmation.mockReturnValueOnce(response.promise);
  await submit();
  expect(localeMenu()).toBeNull();
  await click(ru.Account.authenticated.signOutAction);
  expect(localeMenu()).toBeInTheDocument();
  await act(async () => response.reject(new TypeError("lost response")));
  expect(localeMenu()).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: ru.Purchase.retryConfirm })).toBeNull();
  expect(confirmation).toHaveBeenCalledTimes(1);
});

it.each(["empty", "offline"])("restores frozen consent and identical request on Back after a lost reply (%s current)", async (result) => {
  confirmation.mockRejectedValueOnce(new TypeError("network disconnected"))
    .mockResolvedValueOnce(json({ detail: { code: "catalog_product_not_found" } }, 503));
  await submit();
  await button(ru.Purchase.retryConfirm);
  viewAccount();
  expect(localeMenu()).toBeNull();
  if (result === "offline") current.mockResolvedValueOnce(json({}, 503));
  await back();
  if (result === "offline") {
    await screen.findByRole("alert");
    await click(ru.Purchase.refresh);
  }
  expect(await screen.findByRole("checkbox")).toBeChecked();
  expect(screen.getByRole("checkbox")).toBeDisabled();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  expect(confirmation).toHaveBeenCalledTimes(1);
  await click(ru.Purchase.retryConfirm);
  await waitFor(() => expect(confirmation).toHaveBeenCalledTimes(2));
  expect(confirmations[0].key).toBeTruthy();
  expect(confirmations[1]).toEqual(confirmations[0]);
  expect(await button(ru.Purchase.retryConfirm)).toBeEnabled();
  expect(localeMenu()).toBeNull();
  expect(catalog).toHaveBeenCalledTimes(1);
  expect(review).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it("preserves an in-flight confirmation when switching away before the reply is lost", async () => {
  const response = Promise.withResolvers<Response>();
  confirmation.mockReturnValueOnce(response.promise);
  await submit();
  viewAccount();
  await back();
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  await act(async () => response.reject(new TypeError("lost response")));
  expect(await button(ru.Purchase.retryConfirm)).toBeEnabled();
  await click(ru.Purchase.retryConfirm);
  await screen.findByText(ru.Purchase.termsChanged);
  expect(localeMenu()).toBeInTheDocument();
  expect(confirmations).toEqual([confirmations[0], confirmations[0]]);
  expect(review).toHaveBeenCalledTimes(1);
});

it("reads the exact status when the original POST succeeds after an empty current on Back", async () => {
  const response = Promise.withResolvers<Response>();
  confirmation.mockReturnValueOnce(response.promise);
  await submit();
  viewAccount();
  await back();
  await act(async () => response.resolve(json({ ...purchase, state: "created" })));
  expect(await button(ru.Billing.pay)).toBeEnabled();
  expect(localeMenu()).toBeInTheDocument();
  expect(status).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
  expect(confirmation).toHaveBeenCalledTimes(1);
});

it("discards a definitively rejected first submission received while away", async () => {
  const response = Promise.withResolvers<Response>();
  confirmation.mockReturnValueOnce(response.promise);
  await submit();
  viewAccount();
  await act(async () => response.resolve(json({ detail: { code: "terms_changed" } }, 409)));
  expect(localeMenu()).toBeInTheDocument();
  await back();
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.termsChanged);
  expect(screen.queryByRole("checkbox")).toBeNull();
  await click(ru.CatalogPreview.checkAvailability);
  await click(ru.Purchase.buy);
  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(confirmation).toHaveBeenCalledTimes(1);
});

it("adopts a saved purchase on Back before offering any retry", async () => {
  confirmation.mockRejectedValueOnce(new TypeError("lost response"));
  await submit();
  await button(ru.Purchase.retryConfirm);
  viewAccount();
  current.mockImplementation(async () => json({ purchase }));
  await back();
  expect(await button(ru.Billing.pay)).toBeEnabled();
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(confirmation).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it("drops the frozen request on session replacement while viewing the account", async () => {
  confirmation.mockRejectedValueOnce(new TypeError("lost response"));
  await submit();
  await button(ru.Purchase.retryConfirm);
  viewAccount();
  await act(async () => {
    window.localStorage.setItem(sessionStorageKey, "another-session");
    window.dispatchEvent(new Event(sessionChangedEvent));
  });
  await back();
  await click(ru.Purchase.buy);
  expect(localeMenu()).toBeInTheDocument();
  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(confirmation).toHaveBeenCalledTimes(1);
});

it.each(["held", "replaced session"])("rechecks ownership after leaving the account during confirmation (%s)", async (outcome) => {
  const response = Promise.withResolvers<Response>();
  confirmation.mockReturnValueOnce(response.promise);
  const page = await submit();
  page.rerender(checkoutPage(false));
  expect(localeMenu()).toBeNull();
  if (outcome === "replaced session") {
    act(() => {
      window.localStorage.setItem(sessionStorageKey, "another-session");
      window.dispatchEvent(new Event(sessionChangedEvent));
    });
    expect(localeMenu()).toBeInTheDocument();
  } else {
    current.mockImplementation(async () => json({ purchase }));
  }
  await act(async () => response.reject(new TypeError("lost response")));
  page.rerender(checkoutPage());
  if (outcome === "held") {
    expect(await button(ru.Billing.pay)).toBeEnabled();
    expect(screen.getByRole("combobox")).toHaveValue(purchase.purchase_intent_id);
  } else {
    await click(ru.Purchase.buy);
    expect(await screen.findByRole("checkbox")).not.toBeChecked();
  }
  expect(localeMenu()).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: ru.Purchase.retryConfirm })).toBeNull();
  expect(confirmation).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it.each(["confirmed", "adopted"])("keeps a newly %s purchase in the cards and selector after leaving checkout", async (source) => {
  advance.mockImplementation(() => json(purchase));
  if (source === "adopted") {
    confirmation.mockRejectedValueOnce(new TypeError("lost response"));
    await submit();
    await button(ru.Purchase.retryConfirm);
    current.mockImplementation(async () => json({ purchase }));
    await click(ru.Purchase.refresh);
  } else {
    await submit();
  }
  await button(ru.Billing.pay);
  expect(screen.queryByText(ru.Account.products.empty)).toBeNull();
  expect(screen.getByRole("article")).toHaveTextContent(ru.Account.products.prepared);
  viewAccount();
  const selector = screen.getByRole("combobox", { name: ru.Billing.selectedPurchase });
  expect(selector).toHaveValue("");
  expect(screen.getAllByRole("option", { name: /proposal_ai/ })).toHaveLength(1);
  fireEvent.change(selector, { target: { value: purchase.purchase_intent_id } });
  expect(await button(ru.Billing.pay)).toBeEnabled();
  expect(selector).toHaveValue(purchase.purchase_intent_id);
  expect(confirmation).toHaveBeenCalledTimes(1);
  expect(advance).toHaveBeenCalledTimes(source === "confirmed" ? 1 : 0);
});

it.each(["replacement", "empty", "incomplete", "missing"])("offers one restart after release and checks the product again (%s current)", async (result) => {
  await submit();
  await screen.findByText(ru.Purchase.termsChanged);
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  expect(screen.getAllByRole("button", { name: ru.CatalogPreview.checkAvailability })).toHaveLength(1);
  current.mockClear();
  if (result === "replacement") current.mockImplementation(async () => json({ purchase: replacement }));
  if (result === "incomplete") catalog.mockImplementationOnce(() => json({ ...configuredProduct, availability: "OFFER_INCOMPLETE", offer: null }));
  if (result === "missing") catalog.mockImplementationOnce(() => json({ detail: { code: "catalog_product_not_found" } }, 404));
  await click(ru.CatalogPreview.checkAvailability);
  if (result === "replacement") {
    expect(await button(ru.Billing.pay)).toBeEnabled();
    expect(screen.getByRole("combobox")).toHaveValue(replacement.purchase_intent_id);
    expect(catalog).toHaveBeenCalledTimes(1);
  } else if (result === "empty") {
    expect(await button(ru.Purchase.buy)).toBeEnabled();
    expect(catalog).toHaveBeenCalledTimes(2);
  } else {
    await screen.findByText(ru.CatalogPreview.purchaseUnavailable);
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
    expect(await button(ru.CatalogPreview.checkAvailability)).toBeEnabled();
    expect(catalog).toHaveBeenCalledTimes(2);
  }
  expect(current).toHaveBeenCalledTimes(1);
  expect(review).toHaveBeenCalledTimes(1);
  expect(confirmation).toHaveBeenCalledTimes(1);
  expect(advance).toHaveBeenCalledTimes(1);
});

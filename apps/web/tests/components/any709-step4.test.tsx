import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProductCheckout, withAccountReads } from "../fixtures/checkout";
import { ProductDetailContent } from "@/features/catalog/ProductDetailContent";
import type { PurchaseIntentResponse } from "@/generated/api-contracts/types.gen";
import ru from "@/messages/ru.json";
import { sessionStorageKey } from "@/shared/api/auth";
import { configuredReview as purchaseReview, purchaseUser, savedPurchase, widgetResponse } from "../fixtures/purchase";
import { configuredProduct, simulatedProduct } from "../fixtures/catalog";
import { renderWithIntl } from "../setup/render-with-intl";

const { mount, dispose } = vi.hoisted(() => ({ mount: vi.fn(), dispose: vi.fn() }));
// Test-only SDK substitution; all Portal endpoint adapters/transport remain real.
vi.mock("@/features/billing/official-widget-sdk", () => ({ mountOfficialWidget: mount }));
const replace = vi.hoisted(() => vi.fn());
vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, ...props }: ComponentProps<"a"> & { href: string }) => (
    <a href={href.startsWith("/") ? `/ru${href}` : href} {...props} />
  ),
  useRouter: () => ({ replace })
}));
const messages = ru;
const fetcher = vi.fn<typeof fetch>();
let owned: PurchaseIntentResponse | null;
const review = vi.fn();
const confirm = vi.fn();
const advance = vi.fn();
const bootstrap = vi.fn();
const catalog = vi.fn();
const json = (payload: unknown, status = 200) => Response.json(payload, { status });

const billing = () => within(screen.getByRole("region", { name: ru.Billing.title }));

function renderCheckout(user = purchaseUser) {
  return renderWithIntl(<ProductCheckout verified={user.email_verified} />, { locale: "ru", messages });
}

it("keeps incomplete inventory retryable without a support conflict or another confirmation", async () => {
  advance.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "awaiting_external_result" };
    return json({ detail: { code: "purchase_inventory_incomplete", request_id: "inventory-pending" } }, 409);
  });
  renderCheckout();
  await accept();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(ru.Billing.errors.financialPending);
  expect(alert).toHaveTextContent("inventory-pending");
  expect(alert).not.toHaveTextContent(ru.Billing.errors.purchaseConflict);
  fireEvent.click(await billing().findByRole("button", { name: ru.Purchase.continue }));
  expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(advance).toHaveBeenCalledTimes(2);
});

it("recovers a concurrent confirmation without a false support warning or another advance", async () => {
  confirm.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "created" };
    return json({ detail: { code: "purchase_scope_occupied", request_id: "original-conflict" } }, 409);
  });
  renderCheckout();
  await accept();
  expect(await billing().findByRole("button", { name: ru.Purchase.continue })).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(advance).not.toHaveBeenCalled();
});

it("requires a new session when the conflict recovery lookup is refused", async () => {
  let lookupFails = false;
  const ordinaryFetch = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (input, init) => {
    if (lookupFails && new URL(String(input)).pathname === "/api/purchase-intents/current") {
      return json({ detail: { code: "billing_session_required", request_id: "lookup-failure" } }, 401);
    }
    return ordinaryFetch(input, init);
  });
  confirm.mockImplementationOnce(async () => {
    lookupFails = true;
    return json({ detail: { code: "purchase_scope_occupied", request_id: "original-conflict" } }, 409);
  });
  renderCheckout();
  await accept();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(ru.Billing.errors.session);
  expect(alert).toHaveTextContent("lookup-failure");
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  expect(advance).not.toHaveBeenCalled();
});

it("reports invalid currency configuration without blaming the offer source", async () => {
  review.mockResolvedValueOnce(json({ detail: { code: "lbx_currency_invalid", request_id: "currency-config" } }, 503));
  renderCheckout();
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.configuration);
  expect(confirm).not.toHaveBeenCalled();
});

it.each(["UNMAPPED", "OFFER_INCOMPLETE", "OFFER_UNSUPPORTED"] as const)(
  "hides new Buy for %s using the same offer read as its preview", async (availability) => {
    catalog.mockResolvedValueOnce(json({ ...simulatedProduct, availability, offer: null }));
    renderWithIntl(<ProductDetailContent productId="proposal_ai">{null}</ProductDetailContent>, { locale: "ru", messages });
    expect(await screen.findByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
    expect(screen.queryByText(ru.CatalogPreview.unmapped)).toBeNull();
    expect(screen.queryByText(ru.CatalogPreview.incomplete)).toBeNull();
    expect(screen.queryByText(ru.CatalogPreview.unsupported)).toBeNull();
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
    expect(screen.queryByRole("link", { name: ru.ProductConditions.subscribe })).toBeNull();
    expect(screen.queryByRole("link", { name: ru.ProductConditions.buyPackage })).toBeNull();
    await waitFor(() => expect(catalog).toHaveBeenCalledTimes(1));
    expect(review).not.toHaveBeenCalled();
  }
);

it("opens the localized account when the product requested after a paid denial is hidden", async () => {
  catalog.mockResolvedValueOnce(json({ detail: { code: "catalog_product_not_found" } }, 404));
  renderWithIntl(<ProductDetailContent productId="proposal_ai" redirectUnavailablePurchase>{null}</ProductDetailContent>, { locale: "ru", messages });

  await waitFor(() => expect(replace).toHaveBeenCalledWith("/account?purchaseUnavailable=1&product=proposal_ai#billing"));
  expect(catalog).toHaveBeenCalledTimes(1);
  expect(confirm).not.toHaveBeenCalled();
});

it.each([
  [503, true, { detail: { code: "catalog_unavailable" } }, ru.CatalogPreview.failed],
  [200, true, { ...simulatedProduct, availability: "UNMAPPED", offer: null }, ru.CatalogPreview.purchaseUnavailable],
] as const)("keeps the existing catalog outcome for status %s from marked entry %s", async (status, marked, payload, message) => {
  catalog.mockResolvedValueOnce(json(payload, status));
  renderWithIntl(<ProductDetailContent productId="proposal_ai" redirectUnavailablePurchase={marked}>{null}</ProductDetailContent>, { locale: "ru", messages });

  expect(await screen.findByText(message)).toBeVisible();
  expect(replace).not.toHaveBeenCalled();
});

it.each([true, false])("keeps Document Summary out of billing, signed in: %s", async (signedIn) => {
  if (!signedIn) window.localStorage.clear();
  catalog.mockResolvedValueOnce(json({ ...configuredProduct, product_id: "document_summary" }));
  renderWithIntl(<ProductDetailContent productId="document_summary">Summary</ProductDetailContent>, { locale: "ru", messages });
  await waitFor(() => expect(screen.queryByText(ru.CatalogPreview.loading)).toBeNull());
  expect(screen.getByText("Summary")).toBeVisible();
  expect(screen.queryByText(/RUB/)).toBeNull();
  expect(screen.queryByRole("region", { name: ru.Purchase.title })).toBeNull();
  expect(fetcher).not.toHaveBeenCalled();
  expect(screen.getByText(ru.ProductConditions.unavailable)).toBeVisible();
  expect(review).not.toHaveBeenCalled();
  expect(confirm).not.toHaveBeenCalled();
});

it.each(["proposal_ai", "document_summary"])("preserves %s on a commercial 404 without inviting a guest to buy", async (productId) => {
  window.localStorage.clear();
  catalog.mockResolvedValueOnce(json({ detail: { code: "catalog_product_not_found" } }, 404));
  renderWithIntl(<ProductDetailContent productId={productId}>Example</ProductDetailContent>, { locale: "ru", messages });
  await waitFor(() => expect(screen.queryByText(ru.CatalogPreview.loading)).toBeNull());
  expect(screen.getByText("Example")).toBeVisible();
  expect(screen.queryByText(ru.CatalogPreview.notFound)).toBeNull();
  expect(screen.queryByText(ru.Purchase.guest)).toBeNull();
  expect(replace).not.toHaveBeenCalled();
});

it("offers only the account handoff after the current offer loads", async () => {
  let resolve!: (response: Response) => void;
  catalog.mockImplementationOnce(() => new Promise<Response>((done) => { resolve = done; }));
  renderWithIntl(<ProductDetailContent productId="proposal_ai">{null}</ProductDetailContent>, { locale: "ru", messages });
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  resolve(json(configuredProduct));
  expect(await screen.findByRole("link", { name: ru.ProductConditions.subscribe }))
    .toHaveAttribute("href", "/ru/account?product=proposal_ai#billing");
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(review).not.toHaveBeenCalled();
});

it.each(["created", "linked"] as const)("keeps existing %s purchase usable when the catalog is down", async (state) => {
  owned = { ...savedPurchase, state };
  catalog.mockResolvedValueOnce(json({ detail: { code: "catalog_unavailable" } }, 503));
  renderWithIntl(<ProductDetailContent productId="proposal_ai">{null}</ProductDetailContent>, { locale: "ru", messages });
  const action = await screen.findByRole("link", { name: ru.ProductConditions.continue });
  expect(action).toHaveAttribute("href", `/ru/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  expect(screen.queryByText(ru.Purchase.acceptedTerms)).toBeNull();
});
async function accept() {
  fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
  fireEvent.click(await screen.findByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm }));
}

beforeEach(() => {
  replace.mockClear();
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.localStorage.setItem(sessionStorageKey, "synthetic-portal-session");
  owned = null;
  catalog.mockReset().mockImplementation(async () => json(configuredProduct));
  review.mockReset().mockImplementation(async () => json(purchaseReview));
  confirm.mockReset().mockImplementation(async () => {
    owned = { ...savedPurchase, state: "created" };
    return json(owned);
  });
  advance.mockReset().mockImplementation(async () => { owned = savedPurchase; return json(owned); });
  bootstrap.mockReset().mockImplementation(async (init: RequestInit) => json(widgetResponse(String(init.body).includes("purchase_intent_id"))));
  mount.mockReset().mockReturnValue(dispose);
  dispose.mockReset();
  fetcher.mockReset().mockImplementation(async (input, init) => {
    const path = new URL(String(input)).pathname;
    if (path.startsWith("/api/catalog/free-quota/")) return json({ detail: { code: "free_quota_source_not_found" } }, 404);
    if (path.startsWith("/api/catalog/products/")) return catalog();
    if (path === "/api/auth/session") return json({ authenticated: true, user: purchaseUser });
    if (path === "/api/purchase-intents/current") return json({ purchase: owned });
    if (path === "/api/purchases/review") return review(init);
    if (path === "/api/purchase-intents") return confirm(init);
    if (path.endsWith("/advance")) return advance(init);
    if (path === "/api/billing/widget-bootstrap") return bootstrap(init);
    if (path === `/api/purchase-intents/${savedPurchase.purchase_intent_id}`) return json(owned);
    throw new Error("unexpected_synthetic_request");
  });
  vi.stubGlobal("fetch", withAccountReads(fetcher, () => owned?.scope_held ? [owned] : []));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it.each(["awaiting_external_result", "preparing"] as const)("continues a saved purchase when the next status is %s", async (stateAfterPoll) => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "awaiting_external_result", reason: "purchase_pending" };
  await act(async () => { renderCheckout(); });
  const continuation = billing().getByRole("button", { name: ru.Purchase.continue });
  expect(continuation).toBeEnabled();
  expect(screen.getByText("Покупка сохранена.")).toBeVisible();

  owned = { ...owned, state: stateAfterPoll };
  await act(async () => vi.advanceTimersByTimeAsync(2100));
  const purchasePath = `/api/purchase-intents/${savedPurchase.purchase_intent_id}`;
  expect(fetcher.mock.calls.some(([url]) => new URL(String(url)).pathname === purchasePath)).toBe(true);
  const statusMessage = stateAfterPoll === "preparing" ? ru.Purchase.states.preparing : "Покупка сохранена.";
  expect(screen.getByText(statusMessage)).toBeVisible();
  expect(continuation).toBeEnabled();
  expect(screen.queryByRole("button", { name: ru.Billing.pay })).not.toBeInTheDocument();
  expect(advance).not.toHaveBeenCalled();

  continuation.focus();
  await act(async () => { fireEvent.click(continuation); });
  expect(screen.getByRole("button", { name: ru.Billing.pay })).toHaveFocus();
  expect(advance).toHaveBeenCalledTimes(1);
  expect(fetcher).toHaveBeenCalledWith(
    expect.stringContaining(`${purchasePath}/advance`),
    expect.objectContaining({ method: "POST" })
  );
  expect(confirm).not.toHaveBeenCalled();
});

it("announces recovery and moves focus from the status check to payment", async () => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "awaiting_external_result" };
  await act(async () => { renderCheckout(); });
  const status = screen.getByText(ru.Purchase.states.awaiting_external_result).closest('[role="status"]');
  expect(status).toBeInTheDocument();
  screen.getByRole("button", { name: ru.Purchase.refresh }).focus();

  owned = savedPurchase;
  await act(async () => vi.advanceTimersByTimeAsync(2100));

  expect(status).toHaveTextContent(ru.Purchase.states.linked);
  expect(screen.getByRole("button", { name: ru.Billing.pay })).toHaveFocus();
});

it("keeps accepted terms open and focused when polling makes payment available", async () => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "awaiting_external_result" };
  await act(async () => { renderCheckout(); });
  const summary = screen.getByText(ru.Purchase.acceptedTerms);
  const details = summary.closest("details")!;
  details.open = true;
  summary.focus();

  owned = savedPurchase;
  await act(async () => vi.advanceTimersByTimeAsync(2100));

  expect(screen.getByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(screen.getByText(ru.Purchase.acceptedTerms)).toBe(summary);
  expect(summary).toHaveFocus();
  expect(details).toHaveAttribute("open");
});

it("offers payment from saved status before advance replies and ignores the older reply", async () => {
  vi.useFakeTimers();
  const reply = Promise.withResolvers<Response>();
  advance.mockReturnValueOnce(reply.promise);
  await act(async () => { renderCheckout(); });
  await act(async () => vi.advanceTimersByTimeAsync(1));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.buy })); });
  fireEvent.click(screen.getByRole("checkbox"));
  const confirmButton = screen.getByRole("button", { name: ru.Purchase.confirm });
  confirmButton.focus();
  await act(async () => { fireEvent.click(confirmButton); });
  expect(advance).toHaveBeenCalledTimes(1);
  const preparing = billing().getByRole("button", { name: ru.Purchase.continue });
  expect(preparing).toHaveAttribute("aria-disabled", "true");
  expect(preparing).toHaveFocus();
  expect(screen.queryByRole("button", { name: ru.Billing.pay })).not.toBeInTheDocument();

  owned = savedPurchase;
  await act(async () => vi.advanceTimersByTimeAsync(10_000));

  expect(screen.getByRole("button", { name: ru.Billing.pay })).toHaveFocus();
  await act(async () => reply.resolve(json({ ...savedPurchase, state: "awaiting_external_result" })));
  expect(screen.getByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(advance).toHaveBeenCalledTimes(1);
});

it.each(["polling", "successful advance", "advance recovery", "manual check"] as const)("keeps polling after a mixed release status from %s", async (source) => {
  vi.useFakeTimers();
  const original = { ...savedPurchase, state: "created" } satisfies PurchaseIntentResponse;
  const statusPath = `/api/purchase-intents/${original.purchase_intent_id}`;
  const statusReadCount = () => fetcher.mock.calls.filter(([url]) => new URL(String(url)).pathname === statusPath).length;
  owned = original;
  await act(async () => { renderCheckout(); });
  const continueButton = billing().getByRole("button", { name: ru.Purchase.continue });
  continueButton.focus();

  // The response combines the old purchase state with the already removed hold.
  const mixed = { ...original, scope_held: false };
  owned = mixed;
  const usesAdvance = source === "successful advance" || source === "advance recovery";
  if (usesAdvance) {
    advance.mockResolvedValueOnce(source === "successful advance"
      ? json(mixed)
      : json({ detail: { request_id: "gateway-timeout" } }, 504));
    await act(async () => { fireEvent.click(continueButton); });
  } else if (source === "manual check") {
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh })); });
  } else {
    await act(async () => vi.advanceTimersByTimeAsync(2_000));
  }
  const initialStatusReads = source === "successful advance" ? 0 : 1;
  expect(statusReadCount()).toBe(initialStatusReads);
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
  if (source === "advance recovery") expect(screen.getByRole("alert")).toHaveTextContent("gateway-timeout");

  owned = { ...original, state: "failed_before_external_effect", scope_held: false, reason: "terms_changed" };
  // The cabinet immediately reconciles a conflicting command or manual read.
  await act(async () => vi.advanceTimersByTimeAsync(1));
  await act(async () => vi.advanceTimersByTimeAsync(5_000));

  expect(statusReadCount()).toBe(initialStatusReads + 1);
  expect(screen.getByText(ru.Purchase.termsChanged)).toBeVisible();
  expect(screen.getByRole("link", { name: ru.Account.products.detailAction })).toHaveFocus();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(statusReadCount()).toBe(initialStatusReads + 1);
  expect(advance).toHaveBeenCalledTimes(usesAdvance ? 1 : 0);
});

it("offers fresh terms and consent when polling confirms terminal resolution before advance replies", async () => {
  vi.useFakeTimers();
  const reply = Promise.withResolvers<Response>();
  const original = { ...savedPurchase, state: "created" } satisfies PurchaseIntentResponse;
  owned = original;
  advance.mockReturnValueOnce(reply.promise);
  await act(async () => { renderCheckout(); });
  const continueButton = billing().getByRole("button", { name: ru.Purchase.continue });
  continueButton.focus();
  await act(async () => { fireEvent.click(continueButton); });
  expect(advance).toHaveBeenCalledTimes(1);

  owned = { ...original, state: "resolved_external_terminal", scope_held: false };
  await act(async () => vi.advanceTimersByTimeAsync(5_000));

  expect(screen.getByText(ru.Purchase.states.resolved_external_terminal)).toBeVisible();
  expect(screen.queryByText(ru.Purchase.working)).not.toBeInTheDocument();
  expect(review).not.toHaveBeenCalled();
  const checkAvailability = screen.getByRole("button", { name: ru.CatalogPreview.checkAvailability });
  expect(screen.queryByRole("button", { name: ru.Purchase.buy })).toBeNull();
  expect(screen.getByRole("link", { name: ru.Account.products.detailAction })).toHaveFocus();
  const currentReview = { ...purchaseReview, expected_fingerprint: "sha256:" + "f".repeat(64) };
  review.mockResolvedValueOnce(json(currentReview));
  owned = null;
  await act(async () => { fireEvent.click(checkAvailability); });
  expect(screen.queryByRole("checkbox")).toBeNull();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.buy })); });
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByRole("button", { name: ru.Purchase.confirm })).toBeDisabled();

  await act(async () => reply.resolve(json(savedPurchase)));
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  expect(screen.queryByRole("button", { name: ru.Billing.pay })).not.toBeInTheDocument();
  expect(review).toHaveBeenCalledTimes(1);
  expect(confirm).not.toHaveBeenCalled();
  expect(advance).toHaveBeenCalledTimes(1);

  const replacement = { ...savedPurchase, purchase_intent_id: "55555555-5555-4555-8555-555555555555", accepted: currentReview };
  confirm.mockResolvedValueOnce(json(replacement));
  await act(async () => {
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm }));
  });
  expect(JSON.parse(String(confirm.mock.calls[0][0].body))).toMatchObject({ expected_fingerprint: currentReview.expected_fingerprint });
  expect(screen.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  expect(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue(replacement.purchase_intent_id);
});

it("moves focus to the description when polling confirms release before another offer read", async () => {
  vi.useFakeTimers();
  const reply = Promise.withResolvers<Response>();
  const original = { ...savedPurchase, state: "created" } satisfies PurchaseIntentResponse;
  owned = original;
  advance.mockReturnValueOnce(reply.promise);
  await act(async () => {
    renderCheckout();
  });
  const continueButton = billing().getByRole("button", { name: ru.Purchase.continue });
  continueButton.focus();
  await act(async () => { fireEvent.click(continueButton); });

  owned = { ...original, state: "failed_before_external_effect", scope_held: false, reason: "terms_changed" };
  await act(async () => vi.advanceTimersByTimeAsync(5_000));

  const refreshButton = screen.getByRole("button", { name: ru.Purchase.refresh });
  expect(refreshButton).toBeEnabled();
  expect(screen.getByRole("link", { name: ru.Account.products.detailAction })).toHaveFocus();
  expect(catalog).not.toHaveBeenCalled();
  await act(async () => reply.resolve(json(original)));
});

it("observes a subscription recovered after the fast polling window using status reads only", async () => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "awaiting_external_result", reason: "purchase_pending" };
  await act(async () => { renderCheckout(); });
  const continuation = billing().getByRole("button", { name: ru.Purchase.continue });
  expect(continuation).toBeEnabled();
  continuation.focus();

  await act(async () => { await vi.advanceTimersByTimeAsync(155_000); });
  owned = savedPurchase;
  await act(async () => { await vi.advanceTimersByTimeAsync(65_000); });

  expect(screen.getByRole("button", { name: ru.Billing.pay })).toHaveFocus();
  expect(advance).not.toHaveBeenCalled();
  expect(confirm).not.toHaveBeenCalled();
  expect(bootstrap).not.toHaveBeenCalled();
});

it("announces that polling has stopped and keeps the manual status check available", async () => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "awaiting_external_result", reason: "purchase_pending" };
  await act(async () => { renderCheckout(); });
  await act(async () => { await vi.advanceTimersByTimeAsync(123 * 60_000); });
  expect(screen.getByText(ru.Purchase.statusPollingPaused)).toBeVisible();

  fetcher.mockClear();
  owned = savedPurchase;
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(fetcher).not.toHaveBeenCalled();
  const refresh = screen.getByRole("button", { name: ru.Purchase.refresh });
  refresh.focus();
  await act(async () => { fireEvent.click(refresh); });
  expect(screen.getByRole("button", { name: ru.Billing.pay })).toHaveFocus();
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

describe("ANY-709 Step 4 purchase journey", () => {
  it("keeps guests read-only and verifies email before personal requests", async () => {
    window.localStorage.clear();
    const guest = renderWithIntl(<ProductDetailContent productId="proposal_ai">{null}</ProductDetailContent>, { locale: "ru", messages });
    expect(await screen.findByRole("link", { name: ru.ProductConditions.subscribe }))
      .toHaveAttribute("href", "/ru/account?product=proposal_ai#billing");
    expect(fetcher.mock.calls.map(([input]) => new URL(String(input)).pathname).sort())
      .toEqual(["/api/catalog/free-quota/proposal_ai", "/api/catalog/products/proposal_ai"]);
    guest.unmount();
    fetcher.mockClear();
    renderCheckout({ ...purchaseUser, email_verified: false });
    expect(screen.getByText(ru.Billing.verificationRequired)).toBeVisible();
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("reviews exact terms/consent then confirms once and enables explicit payment without opening billing", async () => {
    renderCheckout();
    expect(await screen.findByRole("button", { name: ru.Purchase.buy })).toBeVisible();
    expect(review).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.buy }));
    const checkbox = await screen.findByRole("checkbox");
    expect(screen.getByText(ru.Purchase.draftLegal)).toBeVisible();
    expect(screen.getByText("100 generation")).toBeVisible();
    expect(screen.queryByText(ru.Purchase.simulatedTerms)).toBeNull();
    expect(screen.getByText("proposal_ai.test_generations")).toBeVisible();
    expect(screen.getByRole("link", { name: /Тестовый проект/ })).toHaveAttribute("lang", "ru");
    expect(screen.getByRole("button", { name: ru.Purchase.confirm })).toBeDisabled();
    fireEvent.click(checkbox);
    const button = screen.getByRole("button", { name: ru.Purchase.confirm });
    fireEvent.click(button); fireEvent.click(button);
    expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeEnabled();
    expect(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue(savedPurchase.purchase_intent_id);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(advance).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(confirm.mock.calls[0][0].body))).toEqual({
      product_id: "proposal_ai", revision_id: purchaseReview.revision_id, expected_fingerprint: purchaseReview.expected_fingerprint,
      expected_technical_terms_digest: purchaseReview.expected_technical_terms_digest,
      documents: purchaseReview.documents.map(({ document_version_id, acceptance_text_hash }) => ({ document_version_id, acceptance_text_hash }))
    });
    expect(confirm.mock.calls[0][0].headers["Idempotency-Key"]).toBeTruthy();
    expect(bootstrap).not.toHaveBeenCalled();
    expect(mount).not.toHaveBeenCalled();
    expect(screen.getByRole("heading", { name: ru.Purchase.states.linked })).toBeVisible();
    expect(screen.getByText(ru.Purchase.acceptedTerms)).toBeVisible();
    expect(document.body).not.toHaveTextContent("synthetic-widget-token");
    expect(Object.keys(window.localStorage)).toEqual([sessionStorageKey]);
    expect(window.sessionStorage.length).toBe(0);
    expect(window.location.href).not.toContain("synthetic-widget-token");
  });

  it("keeps the same key and accepted meaning after a lost confirmation response", async () => {
    confirm.mockRejectedValueOnce(new TypeError("private-network-detail"));
    renderCheckout();
    await accept();
    expect(await screen.findByRole("alert")).not.toHaveTextContent("private-network-detail");
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh }));
    await waitFor(() => expect(screen.getByRole("button", { name: ru.Purchase.retryConfirm })).toBeEnabled());
    expect(screen.getByRole("checkbox")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.retryConfirm }));
    expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeEnabled();
    expect(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue(savedPurchase.purchase_intent_id);
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(confirm.mock.calls[0][0].headers["Idempotency-Key"]).toBe(confirm.mock.calls[1][0].headers["Idempotency-Key"]);
    expect(confirm.mock.calls[0][0].body).toBe(confirm.mock.calls[1][0].body);
    expect(review).toHaveBeenCalledTimes(1);
  });

  it("retains frozen consent and the same key for an explicit retry after billing contention", async () => {
    confirm.mockResolvedValueOnce(json({ detail: { code: "billing_busy", request_id: "synthetic-contention" } }, 503));
    renderCheckout();
    await accept();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(ru.Billing.errors.unavailable);
    expect(alert).toHaveTextContent("synthetic-contention");
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(advance).not.toHaveBeenCalled();
    expect(screen.getByRole("checkbox")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.retryConfirm }));
    expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(confirm.mock.calls[1][0].headers["Idempotency-Key"]).toBe(confirm.mock.calls[0][0].headers["Idempotency-Key"]);
    expect(confirm.mock.calls[1][0].body).toBe(confirm.mock.calls[0][0].body);
    expect(review).toHaveBeenCalledTimes(1);
    expect(advance).toHaveBeenCalledTimes(1);
  });

  it("finds a saved confirmation after a server error and requires explicit continuation", async () => {
    confirm.mockImplementationOnce(async () => {
      owned = { ...savedPurchase, state: "created" };
      return json({ detail: { code: "internal_server_error" } }, 500);
    });
    renderCheckout();
    await accept();
    const continuation = await billing().findByRole("button", { name: ru.Purchase.continue });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(advance).not.toHaveBeenCalled();
    expect(bootstrap).not.toHaveBeenCalled();
    fireEvent.click(continuation);
    expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeEnabled();
    expect(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue(savedPurchase.purchase_intent_id);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(advance).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
  });

  it.each([
    { state: "created", role: "button", name: ru.Purchase.continue, focus: "retry" },
    { state: "awaiting_external_result", role: "button", name: ru.Purchase.continue, focus: "retry" },
    { state: "linked", role: "button", name: ru.Billing.pay, focus: "retry" },
    { state: "created", role: "button", name: ru.Purchase.continue, focus: "status check" },
  ] as const)("finds a late committed confirmation in $state with focus on $focus", async ({ state, role, name, focus }) => {
    vi.useFakeTimers();
    confirm.mockRejectedValueOnce(new TypeError("synthetic_lost_reply"));
    await act(async () => { renderCheckout(); });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.buy })); });
    fireEvent.click(screen.getByRole("checkbox"));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm })); });
    expect(screen.getByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
    const retry = screen.getByRole("button", { name: ru.Purchase.retryConfirm });
    const statusCheck = screen.getByRole("button", { name: ru.Purchase.refresh });
    const previous = focus === "retry" ? retry : statusCheck;
    previous.focus();
    expect(previous).toHaveFocus();

    owned = { ...savedPurchase, state };
    await act(async () => vi.advanceTimersByTimeAsync(2_100));

    const action = billing().getByRole(role, { name });
    expect(action).toBeEnabled();
    expect(retry).not.toBeInTheDocument();
    expect(focus === "retry" ? action : statusCheck).toHaveFocus();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(advance).not.toHaveBeenCalled();
    expect(bootstrap).not.toHaveBeenCalled();
  });

  it("recovers a successful preparation after a browser timeout using only local status", async () => {
    advance.mockImplementationOnce(async () => {
      owned = savedPurchase;
      throw new DOMException("synthetic_timeout", "AbortError");
    });
    renderCheckout();
    await accept();
    expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
    expect(advance).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(bootstrap).not.toHaveBeenCalled(); // A local GET is not payment proof.
    expect(fetcher.mock.calls.some(([url]) => String(url).endsWith(`/${savedPurchase.purchase_intent_id}`))).toBe(true);

  });

  it("keeps the held intent and shows recovery when timeout status inspection also fails", async () => {
    advance.mockImplementationOnce(async () => {
      fetcher.mockRejectedValueOnce(new TypeError("synthetic_status_unavailable"));
      throw new DOMException("synthetic_timeout", "AbortError");
    });
    renderCheckout();
    await accept();
    expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
    expect(billing().getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(advance).toHaveBeenCalledTimes(1);
  });

  it("requires fresh review and unchecked consents after terms_changed", async () => {
    confirm.mockResolvedValueOnce(json({ detail: { code: "terms_changed", request_id: "changed-123" } }, 409));
    renderCheckout();
    await accept();
    expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.termsChanged);
    expect(advance).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: ru.CatalogPreview.checkAvailability }));
    const fresh = { ...purchaseReview, expected_technical_terms_digest: "sha256:" + "f".repeat(64), technical_terms: { ...purchaseReview.technical_terms!, offer: { ...purchaseReview.technical_terms!.offer, quantity: 101 } }, terms: { ...purchaseReview.terms, recurring_amount: "150" }, expected_fingerprint: "sha256:" + "d".repeat(64) };
    review.mockResolvedValueOnce(json(fresh));
    fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
    expect(await screen.findByRole("checkbox")).not.toBeChecked();
    expect(screen.getByText("150 RUB", { exact: false })).toBeVisible();
    expect(screen.getByText("101 generation")).toBeVisible();
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it.each(["created", "preparing", "awaiting_external_result", "manual_review"] as const)("reload resumes the same held %s purchase without a new review", async (state) => {
    owned = { ...savedPurchase, state, reason: state === "manual_review" ? "purchase_outcome_unknown" : "purchase_pending" };
    advance.mockImplementation(async () => json(owned));
    renderCheckout();
    const action = await billing().findByRole("button", { name: state === "manual_review" ? ru.Purchase.recover : ru.Purchase.continue });
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
    fireEvent.click(action);
    await waitFor(() => expect(advance).toHaveBeenCalledTimes(1));
    expect(fetcher.mock.calls.some(([url]) => String(url).endsWith(`/${savedPurchase.purchase_intent_id}/advance`))).toBe(true);
    expect(review).not.toHaveBeenCalled(); expect(confirm).not.toHaveBeenCalled();
    expect(bootstrap).not.toHaveBeenCalled();
  });

  it("restores the compact prepared state without current catalog or billing reads", async () => {
    owned = savedPurchase;
    renderCheckout();
    expect(await screen.findByRole("button", { name: ru.Billing.pay })).toBeEnabled();
    expect(screen.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue(savedPurchase.purchase_intent_id);
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: ru.Billing.open })).not.toBeInTheDocument();
    expect(review).not.toHaveBeenCalled(); expect(advance).not.toHaveBeenCalled();
    expect(bootstrap).not.toHaveBeenCalled();
    expect(fetcher.mock.calls.some(([url]) => String(url).includes("catalog"))).toBe(false);
  });

  it("keeps legacy missing technical history unavailable without current fixture values", async () => {
    owned = { ...savedPurchase, accepted: { ...purchaseReview, technical_terms: null, expected_technical_terms_digest: null } };
    renderCheckout();
    fireEvent.click(await screen.findByText(ru.Purchase.acceptedTerms));
    expect(screen.getByText(ru.Purchase.technicalUnknown)).toBeVisible();
    expect(screen.queryByText("100 generation")).not.toBeInTheDocument();
    expect(screen.queryByText(ru.Purchase.simulatedTerms)).not.toBeInTheDocument();
    expect(review).not.toHaveBeenCalled();
  });

  it("keeps unknown status distinct from no purchase and retries without Buy", async () => {
    fetcher.mockRejectedValueOnce(new TypeError("offline"));
    renderCheckout();
    expect(await screen.findByText(ru.Purchase.unknown)).toBeVisible();
    expect(screen.queryByRole("button", { name: ru.Purchase.buy })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh }));
    expect(await screen.findByRole("button", { name: ru.Purchase.buy })).toBeVisible();
  });

  it.each([["lbx_provider_rejected", "rejected"], ["lbx_unavailable", "unavailable"], ["lbx_authentication_failed", "serverAuth"], ["lbx_response_invalid", "response"], ["purchase_pending", "financialPending"]] as const)("uses normalized %s diagnostics without provider text", async (code, key) => {
    review.mockResolvedValueOnce(json({ detail: { code, request_id: "support-123", error: "secret-provider-text" } }, 503));
    renderCheckout();
    fireEvent.click(await screen.findByRole("button", { name: ru.Purchase.buy }));
    expect(await screen.findByRole("alert")).toHaveTextContent("support-123");
    expect(screen.getByRole("alert")).toHaveTextContent(ru.Billing.errors[key]);
    expect(document.body).not.toHaveTextContent("secret-provider-text");
  });


});

it("official SDK accepts the server payment presentation and keeps all unsupported actions disabled", async () => {
  const actual = await vi.importActual<typeof import("@/features/billing/official-widget-sdk")>("@/features/billing/official-widget-sdk");
  const port = () => ({ close: vi.fn(), postMessage: vi.fn(), onmessage: null });
  vi.stubGlobal("MessageChannel", class { port1 = port(); port2 = port(); });
  const node = document.createElement("div");
  const response = widgetResponse(true);
  const destroy = actual.mountOfficialWidget(node, response, "Synthetic billing", () => true, vi.fn(), vi.fn());
  expect(node.querySelector("iframe")).not.toBeNull();
  expect(node.querySelector("iframe")).toHaveAttribute("sandbox", expect.stringContaining("allow-forms allow-popups"));
  expect(response.credential).toBe("");
  expect(node.innerHTML).not.toContain("synthetic-widget-token");
  destroy();
  expect(node.childElementCount).toBe(0);
});

it("keeps checking for a saved confirmation after a gateway failure and an empty manual check", async () => {
  confirm.mockResolvedValueOnce(new Response("Bad Gateway", { status: 502 }));
  renderCheckout();
  await accept();
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);

  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh }));
  });
  expect(screen.getByRole("button", { name: ru.Purchase.retryConfirm })).toBeEnabled();

  owned = { ...savedPurchase, state: "created" };
  expect(await billing().findByRole("button", { name: ru.Purchase.continue }, { timeout: 3000 })).toBeEnabled();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it("keeps the unknown-outcome warning through preparation and clears it once the purchase is linked", { timeout: 10_000 }, async () => {
  advance.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "awaiting_external_result", reason: "purchase_pending" };
    throw new TypeError("synthetic_lost_advance_reply");
  });
  renderCheckout();
  await accept();
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
  expect(billing().getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();

  owned = { ...savedPurchase, state: "preparing", reason: "purchase_pending" };
  expect(await screen.findByText(ru.Purchase.states.preparing, {}, { timeout: 3000 })).toBeVisible();
  expect(billing().getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();
  expect(screen.getByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
  expect(advance).toHaveBeenCalledTimes(1);

  owned = savedPurchase;
  expect(await screen.findByRole("button", { name: ru.Billing.pay }, { timeout: 3000 })).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(advance).toHaveBeenCalledTimes(1);
});

it.each(["immediate status", "subsequent poll"] as const)("keeps an unknown-outcome warning when preparing first arrives via %s", async (firstRead) => {
  advance.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "preparing", reason: "purchase_pending" };
    if (firstRead === "subsequent poll") fetcher.mockResolvedValueOnce(json({ detail: { code: "unavailable" } }, 503));
    throw new TypeError("synthetic_lost_advance_reply");
  });
  renderCheckout();
  await accept();

  if (firstRead === "subsequent poll") {
    expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
  }
  await screen.findByText(ru.Purchase.states.preparing, {}, { timeout: 4000 });
  expect(billing().getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();
  expect(screen.getByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
  expect(advance).toHaveBeenCalledTimes(1);
  expect(bootstrap).not.toHaveBeenCalled();
});

it("keeps the expired advance request ID when an explicit status check still shows preparation", async () => {
  const requestId = "expired-advance-check";
  advance.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "awaiting_external_result", reason: "purchase_pending" };
    return json({ detail: { code: "preflight_deadline_exceeded", request_id: requestId } }, 503);
  });
  renderCheckout();
  await accept();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(requestId);

  owned = { ...savedPurchase, state: "preparing", reason: "purchase_pending" };
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh })); });
  expect(screen.getByText(ru.Purchase.states.preparing)).toBeVisible();
  expect(billing().getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();
  expect(screen.getByRole("alert")).toHaveTextContent(requestId);

  fetcher.mockResolvedValueOnce(json({ detail: { code: "unavailable" } }, 503));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh })); });
  expect(screen.getByRole("alert")).toHaveTextContent(requestId);

  expect(billing().queryByRole("button", { name: ru.Purchase.continue })).toBeNull();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.refresh })); });
  advance.mockResolvedValueOnce(json(owned));
  await act(async () => { fireEvent.click(billing().getByRole("button", { name: ru.Purchase.continue })); });
  expect(screen.getByRole("alert")).toHaveTextContent(requestId);
  expect(advance).toHaveBeenCalledTimes(2);
  expect(bootstrap).not.toHaveBeenCalled();
});

it("inspects the original purchase after a gateway timeout on advance", async () => {
  advance.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "preparing" };
    return new Response("Gateway Timeout", { status: 504 });
  });
  renderCheckout();
  await accept();
  expect(await screen.findByText(ru.Purchase.states.preparing)).toBeVisible();
  expect(screen.getByRole("alert")).toHaveTextContent(ru.Billing.errors.financialPending);
  expect(advance).toHaveBeenCalledTimes(1);
  expect(bootstrap).not.toHaveBeenCalled();
});

it.each([
  [401, "billing_session_required", ru.Billing.errors.session],
  [403, "billing_email_verification_required", ru.Billing.errors.verification],
  [404, "purchase_not_found", ru.Billing.selectionUnavailable],
] as const)("ends polling on HTTP %s and offers the appropriate account recovery", async (status, code, message) => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "awaiting_external_result" };
  await act(async () => { renderCheckout(); });
  const continuation = billing().getByRole("button", { name: ru.Purchase.continue });
  const refresh = screen.getByRole("button", { name: ru.Purchase.refresh });
  continuation.focus();
  expect(continuation).toHaveFocus();
  fetcher.mockClear().mockResolvedValueOnce(json({ detail: { code, request_id: "read-refused" } }, status));
  await act(async () => vi.advanceTimersByTimeAsync(120_000));
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("alert")).toHaveTextContent(message);
  expect(screen.getByRole("alert")).toHaveTextContent("read-refused");
  expect(continuation).not.toBeInTheDocument();
  if (status !== 404) {
    expect(screen.getByRole("button", { name: ru.Purchase.retry })).toHaveFocus();
    expect(refresh).not.toBeInTheDocument();
    expect(advance).not.toHaveBeenCalled();
    return;
  }
  expect(refresh).toHaveFocus();

  owned = { ...savedPurchase, state: "preparing" };
  await act(async () => { fireEvent.click(refresh); });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(billing().getByRole("button", { name: ru.Purchase.continue })).toBeEnabled();
  expect(advance).not.toHaveBeenCalled();
});

it("moves focus from accepted terms to session retry on a refused status poll", async () => {
  vi.useFakeTimers();
  owned = { ...savedPurchase, state: "preparing" };
  await act(async () => { renderCheckout(); });
  billing().getByRole("button", { name: ru.Purchase.continue }).focus();
  const response = Promise.withResolvers<Response>();
  fetcher.mockClear().mockReturnValueOnce(response.promise);
  await act(async () => vi.advanceTimersByTimeAsync(2_100));
  expect(fetcher).toHaveBeenCalledTimes(1);

  const terms = screen.getByText(ru.Purchase.acceptedTerms);
  terms.focus();
  await act(async () => response.resolve(json({ detail: { code: "billing_session_required" } }, 401)));

  expect(screen.getByRole("alert")).toHaveTextContent(ru.Billing.errors.session);
  expect(terms).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: ru.Purchase.retry })).toHaveFocus();
});

it.each(["retry confirmation", "terms link"] as const)("handles confirmation poll refusal with focus on %s", async (focused) => {
  vi.useFakeTimers();
  confirm.mockRejectedValueOnce(new TypeError("synthetic_lost_reply"));
  await act(async () => { renderCheckout(); });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.buy })); });
  fireEvent.click(screen.getByRole("checkbox"));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: ru.Purchase.confirm })); });

  const retry = screen.getByRole("button", { name: ru.Purchase.retryConfirm });
  const refresh = screen.getByRole("button", { name: ru.Purchase.refresh });
  retry.focus();
  expect(retry).toHaveFocus();
  const response = Promise.withResolvers<Response>();
  fetcher.mockClear().mockReturnValueOnce(response.promise);
  await act(async () => vi.advanceTimersByTimeAsync(2_100));
  expect(fetcher).toHaveBeenCalledTimes(1);
  const [input, init] = fetcher.mock.calls[0];
  expect(new URL(String(input)).pathname).toBe("/api/purchase-intents/current");
  expect(init?.method ?? "GET").toBe("GET");

  const { title, version } = purchaseReview.documents[0];
  const terms = screen.getByRole("link", { name: `${title} · ${version}` });
  if (focused === "terms link") terms.focus();
  await act(async () => response.resolve(json({ detail: { code: "billing_session_required" } }, 401)));

  expect(retry).not.toBeInTheDocument();
  expect(refresh).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: ru.Purchase.retry })).toHaveFocus();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it.each(["first inspection", "later poll"])("keeps frozen confirmation disabled after refusal during %s", async (when) => {
  confirm.mockImplementationOnce(async () => {
    if (when === "later poll") fetcher.mockResolvedValueOnce(json({ purchase: null }));
    fetcher.mockResolvedValueOnce(json({ detail: { code: "billing_session_required", request_id: "confirm-read" } }, 401));
    return json({ detail: { code: "internal_server_error" } }, 500);
  });
  renderCheckout();
  await accept();
  await screen.findByText(ru.Billing.errors.session, {}, { timeout: 4000 });
  expect(screen.getByRole("alert")).toHaveTextContent("confirm-read");
  expect(screen.queryByRole("button", { name: ru.Purchase.retryConfirm })).toBeNull();
  expect(screen.queryByRole("button", { name: ru.Purchase.refresh })).toBeNull();
  expect(screen.getByRole("button", { name: ru.Purchase.retry })).toBeEnabled();
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(advance).not.toHaveBeenCalled();
});

it("keeps a typed advance refusal visible while local status still says preparing", async () => {
  advance.mockImplementationOnce(async () => {
    owned = { ...savedPurchase, state: "preparing" };
    return json({ detail: { code: "purchase_billing_not_configured", request_id: "advance-config" } }, 503);
  });
  renderCheckout();
  await accept();
  expect(await screen.findByRole("alert")).toHaveTextContent(ru.Billing.errors.configuration);
  expect(await screen.findByText(ru.Purchase.states.preparing, {}, { timeout: 4000 })).toBeVisible();
  expect(screen.getByRole("alert")).toHaveTextContent("advance-config");
  expect(advance).toHaveBeenCalledTimes(1);
});

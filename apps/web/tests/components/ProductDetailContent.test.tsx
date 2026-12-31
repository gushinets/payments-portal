import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProductDetailContent } from "@/features/catalog/ProductDetailContent";
import type { PublicFreeQuotaResponse } from "@/generated/api-contracts/types.gen";
import ru from "@/messages/ru.json";
import { sessionChangedEvent, sessionStorageKey } from "@/shared/api/auth";
import { configuredProduct, proposalQuota } from "../fixtures/catalog";
import { purchaseUser, savedPurchase } from "../fixtures/purchase";
import { renderWithIntl } from "../setup/render-with-intl";

const replace = vi.hoisted(() => vi.fn());
vi.mock("@/i18n/navigation", () => ({
  Link: (props: ComponentProps<"a">) => <a {...props} />,
  useRouter: () => ({ replace })
}));

const t = ru.ProductConditions;
const conditions = () => screen.getByRole("region", { name: t.title });
const link = (name: string) => screen.queryByRole("link", { name });
const json = (payload: unknown, status = 200) => Response.json(payload, { status });
const failure = (code: string, status: number) => json({ detail: { code } }, status);
const free = vi.fn<(id: string) => Response | Promise<Response>>();
const catalog = vi.fn<(id: string) => Response | Promise<Response>>();
const session = vi.fn<() => Response | Promise<Response>>();
const current = vi.fn<(id: string) => Response | Promise<Response>>();
const requests = vi.fn<typeof fetch>();
const prompt: PublicFreeQuotaResponse = {
  product_id: "prompt_optimizer", source: "prompt_tune", provenance: "CONFIGURED_SOURCE", state: "confirmed",
  quota: { unit: "improvement", scope: "installation", period: "monthly", limit_count: 32 }
};

function detail(productId = "proposal_ai", marked = false) {
  return <ProductDetailContent productId={productId} redirectUnavailablePurchase={marked}>
    <h1>{productId}</h1>
  </ProductDetailContent>;
}

function open(productId = "proposal_ai", marked = false) {
  return renderWithIntl(detail(productId, marked), { locale: "ru", messages: ru });
}

function signIn() {
  window.localStorage.setItem(sessionStorageKey, "synthetic");
}

beforeEach(() => {
  replace.mockClear();
  free.mockReset().mockImplementation((id) => json({ ...proposalQuota, product_id: id }));
  catalog.mockReset().mockImplementation((id) => json({ ...configuredProduct, product_id: id }));
  session.mockReset().mockImplementation(() => json({ authenticated: true, user: purchaseUser }));
  current.mockReset().mockImplementation(() => json({ purchase: null }));
  requests.mockReset().mockImplementation(async (input, init) => {
    const url = new URL(String(input));
    if (init?.method && init.method !== "GET") throw new Error("unexpected_command");
    const id = decodeURIComponent(url.pathname.split("/").at(-1)!);
    if (url.pathname.startsWith("/api/catalog/products/")) return catalog(id);
    if (url.pathname.startsWith("/api/catalog/free-quota/")) return free(id);
    if (url.pathname === "/api/auth/session") return session();
    if (url.pathname === "/api/purchase-intents/current") return current(url.searchParams.get("product_id")!);
    throw new Error("unexpected_read");
  });
  vi.stubGlobal("fetch", requests);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

it("keeps public terms identical while a verified customer can continue only their exact hold", async () => {
  const guest = open();
  expect(await screen.findByRole("link", { name: t.subscribe })).toHaveAttribute("href", "/account?product=proposal_ai#billing");
  expect(conditions()).toHaveTextContent("17 успешных запусков");
  expect(conditions()).toHaveTextContent("7 generation");
  expect(conditions()).toHaveTextContent("бразильский португальский");
  expect(conditions()).toHaveTextContent(t.privacy);
  expect(within(conditions()).getByRole("link", { name: t.draft })).toHaveAttribute("href", "/ru/privacy");
  const copy = conditions().textContent;
  expect(conditions()).not.toContainElement(link(t.subscribe));
  expect(document.querySelector('#purchase, [href="#purchase"], .approved-offer-detail')).toBeNull();
  expect(screen.queryByText(ru.CatalogPreview.unverified)).toBeNull();
  expect(screen.queryByText(ru.CatalogPreview.previewNote)).toBeNull();
  expect(screen.getAllByText(/7 generation/)).toHaveLength(1);
  expect(requests).toHaveBeenCalledTimes(2);
  guest.unmount();
  signIn();
  current.mockReturnValueOnce(json({ purchase: savedPurchase }));
  open();
  expect(await screen.findByRole("link", { name: t.continue }))
    .toHaveAttribute("href", `/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  expect(conditions().textContent).toBe(copy);
  expect(link(t.subscribe)).toBeNull();
  expect(conditions()).not.toContainElement(link(t.continue));
  expect(current).toHaveBeenCalledWith("proposal_ai");
  expect(requests).toHaveBeenCalledTimes(6);
  for (const [url, init] of requests.mock.calls) {
    if (String(url).includes("/api/catalog/")) expect(new Headers(init?.headers).has("Authorization")).toBe(false);
    if (String(url).includes("/free-quota/")) expect(init?.credentials).toEqual("omit");
  }
  expect(document.body).not.toHaveTextContent("100 generation");
  expect(document.body).not.toHaveTextContent(purchaseUser.email);
  expect(screen.queryByRole("checkbox")).toBeNull();
});

it.each([
  [404, "free_quota_source_not_found"], [404, "free_quota_unsupported"], [502, "free_quota_invalid"],
  [503, "free_quota_not_configured"], [503, "free_quota_unavailable"]
] as const)("recovers quota alone after %s %s without a Kernel redirect", async (status, code) => {
  free.mockReturnValueOnce(failure(code, status));
  open("proposal_ai", true);
  expect(await screen.findByText(t.failed)).toBeVisible();
  expect(link(t.subscribe)).toBeVisible();
  expect(conditions()).not.toHaveTextContent("17");
  fireEvent.click(screen.getByRole("button", { name: t.retry }));
  expect(await screen.findByText(/17 успешных запусков/)).toBeVisible();
  expect(screen.queryByText(t.failed)).toBeNull();
  expect(replace).not.toHaveBeenCalled();
  expect(catalog).toHaveBeenCalledTimes(1);
  expect(free).toHaveBeenCalledTimes(2);
});

it("keeps a delayed free read independent and recovers just the commercial offer", async () => {
  const pending = Promise.withResolvers<Response>();
  free.mockReturnValueOnce(pending.promise);
  catalog.mockReturnValueOnce(failure("catalog_unavailable", 503));
  open("proposal_ai", true);
  expect(await screen.findByText(ru.CatalogPreview.failed)).toBeVisible();
  expect(conditions()).toHaveTextContent(t.loading);
  expect(document.querySelector('[href="#purchase"]')).toBeNull();
  await act(async () => pending.resolve(json(proposalQuota)));
  expect(conditions()).toHaveTextContent(t.lifetime);
  fireEvent.click(screen.getByRole("button", { name: ru.CatalogPreview.retry }));
  expect(await screen.findByRole("link", { name: t.subscribe })).toBeVisible();
  expect(catalog).toHaveBeenCalledTimes(2);
  expect(free).toHaveBeenCalledTimes(1);
  expect(replace).not.toHaveBeenCalled();
});

it("omits an explicit null policy without inferring a price, a quota or a retry", async () => {
  free.mockReturnValueOnce(json({ ...proposalQuota, product_id: "client_update_writer", quota: null, state: "no_policy" }));
  catalog.mockReturnValueOnce(failure("catalog_product_not_found", 404));
  open("client_update_writer");
  expect(await screen.findByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
  expect(conditions()).toHaveTextContent(t.usage.clientUpdateWriter);
  expect(conditions().textContent?.replace(t.usage.clientUpdateWriter, "")).not.toMatch(/бесплат|безлимит|оплат|\d/i);
  expect(document.querySelector('[href="#purchase"]')).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
  expect(replace).not.toHaveBeenCalled();
});

it("upgrades a legacy config on retry and never lists extension interface languages", async () => {
  free.mockReturnValueOnce(json({ ...prompt, state: "legacy", quota: null })).mockReturnValueOnce(json(prompt));
  open("prompt_optimizer");
  expect(await screen.findByText(t.unavailable)).toBeVisible();
  expect(conditions()).not.toHaveTextContent(/интерфейса|32/);
  fireEvent.click(screen.getByRole("button", { name: t.retry }));
  expect(await screen.findByText(/32 улучшения в месяц на одну установку/)).toBeVisible();
  expect(conditions()).toHaveTextContent(t.monthly);
  expect(free).toHaveBeenCalledWith("prompt_optimizer");
  expect(catalog).toHaveBeenCalledTimes(1);
});

it.each([
  ["calendar_day", "scenario"], ["calendar_week", "product"], ["calendar_month", "scenario"], ["lifetime", "product"]
] as const)("shows %s renewal and %s grouping from the current policy", async (period, dimension) => {
  free.mockReturnValueOnce(json({ ...proposalQuota, product_id: "acceptance_builder", provenance: "SIMULATED",
    quota: { ...proposalQuota.quota, limit_count: 21, dimension, period } }));
  open("acceptance_builder");
  expect(await screen.findByText(/21 успешный запуск/)).toBeVisible();
  expect(conditions()).toHaveTextContent(t[dimension]);
  expect(conditions()).toHaveTextContent(t[period]);
  expect(conditions()).toHaveTextContent(ru.CatalogPreview.simulated);
});

it("allows the unverified buyer to select a package without any personal purchase lookup", async () => {
  signIn();
  session.mockReturnValueOnce(json({ authenticated: true, user: { ...purchaseUser, email_verified: false } }));
  catalog.mockReturnValueOnce(json({ ...configuredProduct, offer: { ...configuredProduct.offer, periodic: undefined,
    one_time: { product_name: "Example", quantity: 42, unit: "generation", amount: "12.00" } } }));
  open();
  expect(await screen.findByRole("link", { name: t.buyPackage })).toHaveAttribute("href", "/account?product=proposal_ai#billing");
  expect(conditions()).not.toContainElement(link(t.buyPackage));
  expect(conditions()).toHaveTextContent("42 generation");
  expect(conditions()).toHaveTextContent("12,00 RUB");
  expect(document.body).not.toHaveTextContent(ru.CatalogPreview.recurring);
  expect(current).not.toHaveBeenCalled();
});

it.each(["session", "current", "wrong product", "no hold"] as const)("keeps facts during %s failure and retries only personal reads", async (error) => {
  signIn();
  if (error === "session") session.mockRejectedValueOnce(new TypeError("offline"));
  if (error === "current") current.mockReturnValueOnce(failure("unavailable", 503));
  if (error === "wrong product") current.mockReturnValueOnce(json({ purchase: { ...savedPurchase, product_id: "other" } }));
  if (error === "no hold") current.mockReturnValueOnce(json({ purchase: { ...savedPurchase, scope_held: false } }));
  open();
  expect(await screen.findByText(t.unknown)).toBeVisible();
  expect(conditions()).toHaveTextContent("17 успешных запусков");
  expect(conditions()).toHaveTextContent("7 generation");
  expect(document.querySelector('[href="#purchase"]')).toBeNull();
  expect(link(t.subscribe)).toBeNull();
  const retry = screen.getByRole("button", { name: t.retryPurchase });
  expect(conditions()).not.toHaveTextContent(t.unknown);
  expect(conditions()).not.toContainElement(retry);
  fireEvent.click(retry);
  expect(await screen.findByRole("link", { name: t.subscribe })).toBeVisible();
  expect(free).toHaveBeenCalledTimes(1);
  expect(catalog).toHaveBeenCalledTimes(1);
});

it("ignores all late results after navigating to an encoded opaque product", async () => {
  signIn();
  const delayed = [free, catalog, current].map((mock) => {
    const pending = Promise.withResolvers<Response>();
    mock.mockReturnValueOnce(pending.promise);
    return pending;
  });
  const view = open("proposal_ai", true);
  await waitFor(() => expect(current).toHaveBeenCalledTimes(1));
  const id = "new & tool?A+B";
  view.rerender(<NextIntlClientProvider locale="ru" messages={ru}>{detail(id)}</NextIntlClientProvider>);
  const destination = await screen.findByRole("link", { name: t.subscribe });
  expect(destination).toHaveAttribute("href", "/account?product=new+%26+tool%3FA%2BB#billing");
  await act(async () => {
    delayed[0].resolve(json(proposalQuota));
    delayed[1].resolve(failure("catalog_product_not_found", 404));
    delayed[2].resolve(json({ purchase: savedPurchase }));
  });
  expect(destination).toBeVisible();
  expect(free).toHaveBeenCalledTimes(1);
  expect(current).toHaveBeenLastCalledWith(id);
  expect(catalog).toHaveBeenLastCalledWith(id);
  expect(replace).not.toHaveBeenCalled();
  expect(screen.queryByText(t.title)).toBeNull();
  expect(link(t.continue)).toBeNull();
});

it("cannot expose the previous session’s continuation after logout", async () => {
  signIn();
  const late = Promise.withResolvers<Response>();
  current.mockReturnValueOnce(late.promise);
  open();
  await waitFor(() => expect(current).toHaveBeenCalledTimes(1));
  expect(link(t.subscribe)).toBeNull();
  expect(screen.getByText(t.checking)).toBeVisible();
  expect(conditions()).not.toHaveTextContent(t.checking);
  expect(conditions()).toHaveTextContent("7 generation");
  act(() => {
    window.localStorage.clear();
    window.dispatchEvent(new Event(sessionChangedEvent));
  });
  const action = await screen.findByRole("link", { name: t.subscribe });
  await act(async () => late.resolve(json({ purchase: savedPurchase })));
  expect(action).toBeVisible();
  expect(link(t.continue)).toBeNull();
  expect(free).toHaveBeenCalledTimes(1);
  expect(catalog).toHaveBeenCalledTimes(1);
});

it("redirects immediately for marked detail 404 while both other reads are pending", async () => {
  signIn();
  session.mockReturnValueOnce(new Promise<Response>(() => {}));
  free.mockReturnValueOnce(new Promise<Response>(() => {}));
  catalog.mockReturnValueOnce(failure("catalog_product_not_found", 404));
  open("proposal_ai", true);
  await waitFor(() => expect(replace).toHaveBeenCalledWith("/account?purchaseUnavailable=1&product=proposal_ai#billing"));
});

it.each(["calendar_month", "instance_start", "first_instance_start"] as const)(
  "shows the published %s subscription period anchor in the public terms",
  async (anchor) => {
    catalog.mockReturnValueOnce(json({
      ...configuredProduct,
      offer: { ...configuredProduct.offer, period: { ...configuredProduct.offer.period, anchor } }
    }));
    open();
    expect(await screen.findByRole("link", { name: t.subscribe })).toBeVisible();
    expect(conditions()).toHaveTextContent(ru.CatalogPreview.periodAnchors[anchor]);
  }
);

it("shows zero published periodic units without falling back to the commercial quantity", async () => {
  catalog.mockReturnValueOnce(json({ ...configuredProduct,
    offer: { ...configuredProduct.offer, periodic: { quantity: 0, unit: "generation" } } }));
  open();
  expect(await screen.findByRole("link", { name: t.subscribe })).toBeVisible();
  expect(conditions()).toHaveTextContent("0 generation");
  expect(screen.getAllByText(/0 generation/)).toHaveLength(1);
});

it.each([404, 503])("keeps a held purchase actionable on ordinary detail %s without a current price", async (status) => {
  signIn();
  current.mockReturnValueOnce(json({ purchase: savedPurchase }));
  catalog.mockReturnValueOnce(failure(status === 404 ? "catalog_product_not_found" : "catalog_unavailable", status));
  open();
  expect(await screen.findByRole("link", { name: t.continue })).toHaveAttribute(
    "href", `/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  expect(conditions()).not.toContainElement(link(t.continue));
  expect(link(t.subscribe)).toBeNull();
  expect(conditions()).toHaveTextContent(t.lifetime);
  expect(document.body).not.toHaveTextContent("RUB");
  expect(replace).not.toHaveBeenCalled();
});

it("does not confuse quota from another product with a confirmed policy", async () => {
  free.mockReturnValueOnce(json(prompt));
  open();
  expect(await screen.findByText(t.failed)).toBeVisible();
  expect(conditions()).not.toHaveTextContent("32 улучшения");
  expect(link(t.subscribe)).toBeVisible();
});

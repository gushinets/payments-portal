import AxeBuilder from "@axe-core/playwright";
import { expect, openHeader, test } from "./portal-test";
import type { Page } from "@playwright/test";
import type { PurchaseIntentResponse } from "../src/generated/api-contracts/types.gen";
import en from "../src/messages/en.json";
import pt from "../src/messages/pt.json";
import ru from "../src/messages/ru.json";
import { configuredProduct, proposalQuota } from "../tests/fixtures/catalog";
import { emptyPaidState } from "../tests/fixtures/paid-access";
import { configuredReview as purchaseReview, purchaseUser, savedPurchase, widgetResponse } from "../tests/fixtures/purchase";

// Browser-only network/SDK substitutions. Every API route is intercepted; no LBX
// writes, payment, access grant or production mock switch is involved.
async function syntheticBilling(page: Page, signedIn = true) {
  const state = {
    owned: null as PurchaseIntentResponse | null,
    originalHistory: null as PurchaseIntentResponse | null,
    purchaseId: savedPurchase.purchase_intent_id,
    review: purchaseReview, reviews: 0, failure: null as null | { status: number; code: string },
    termsChanged: false, catalogUnavailable: false, scriptFailure: false, readyFailure: false,
    confirmations: [] as { key: string; body: unknown; serialized: string | null }[], advances: 0, advanceIds: [] as string[], advanceDelayMs: 0,
    advanceState: "linked" as PurchaseIntentResponse["state"], loseAdvanceResponse: false,
    beforeAdvance: async (): Promise<void> => undefined,
    bootstraps: [] as unknown[], beforeBootstrap: async (): Promise<void> => undefined
  };
  if (signedIn) await page.addInitScript(() => localStorage.setItem("anytoolai_session_token_v1", "synthetic-portal-session"));
  await page.route("https://billing.test/lbxwidget.js", (route) => state.scriptFailure ? route.abort("failed") : route.fulfill({
    contentType: "application/javascript", body: `window.lbxwidget = function(options) {
      return { render: function(id) {
        const node = document.getElementById(id);
        const frame = document.createElement("iframe");
        frame.title = "Synthetic LBX";
        frame.src = "https://billing.test/widget/index.html";
        window.addEventListener("message", function ready(event) {
          if (event.source !== frame.contentWindow || event.origin !== "https://billing.test" || event.data?.type !== "READY") return;
          window.removeEventListener("message", ready);
          frame.contentWindow.postMessage({type:"INIT", payment:!options.disablePayments}, "https://billing.test");
        });
        node.replaceChildren(frame);
        // Neither a host message nor a sibling at the correct provider origin
        // may satisfy readiness for the selected nested Widget window.
        window.postMessage({source:"lbx-widget", type:"READY"}, "*");
        const sibling = document.createElement("iframe");
        sibling.hidden = true;
        sibling.src = "https://billing.test/widget/spoof.html";
        document.body.append(sibling);
      } };
    };`
  }));
  await page.route("https://billing.test/widget/*.html", (route) => route.fulfill({
    contentType: "text/html", body: `<!doctype html><html><body><script>
      window.addEventListener("message", (event) => {
        if (event.source === parent && event.data?.type === "INIT") document.body.textContent = event.data.payment ? "Synthetic payment view" : "Synthetic account view";
      });
      ${!state.readyFailure || route.request().url().endsWith("spoof.html") ? 'parent.postMessage({source:"lbx-widget", type:"READY"}, "*");' : ""}
    </script></body></html>`
  }));
  await page.route("**/api/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/auth/session") return route.fulfill({ json: { authenticated: true, user: purchaseUser } });
    if (path === "/api/paid-access") return route.fulfill({ json: emptyPaidState() });
    if (path === "/api/paid-usage") return route.fulfill({ json: { access_revision: 0, items: [] } });
    if (path === "/api/catalog/free-quota/proposal_ai") return route.fulfill({ json: proposalQuota });
    if (path === "/api/catalog/products" || path === "/api/catalog/products/proposal_ai") return route.fulfill(state.catalogUnavailable
      ? { status: 503, json: { detail: { code: "catalog_unavailable" } } }
      : { json: path === "/api/catalog/products" ? { products: [configuredProduct] } : configuredProduct });
    if (path === "/api/purchase-intents/current") return route.fulfill({ json: { purchase: state.owned } });
    if (path === "/api/purchases/review") {
      state.reviews += 1;
      return route.fulfill({ json: state.review });
    }
    if (path === "/api/purchase-intents" && route.request().method() === "GET") return route.fulfill({ json: { purchases: state.owned ? [{ ...state.owned, created_at: "2026-10-27T12:00:00Z" }] : [], next_cursor: null } });
    if (path === "/api/purchase-intents") {
      const request = route.request();
      state.confirmations.push({
        key: request.headers()["idempotency-key"], body: request.postDataJSON(), serialized: request.postData()
      });
      if (state.failure?.code === "lost") return route.abort("failed");
      if (state.failure) return route.fulfill({
        status: state.failure.status, json: { detail: { code: state.failure.code, request_id: "synthetic-refusal" } }
      });
      if (state.termsChanged) {
        state.termsChanged = false;
        return route.fulfill({ status: 409, json: { detail: { code: "terms_changed", request_id: "synthetic-terms-change" } } });
      }
      state.owned = { ...savedPurchase, purchase_intent_id: state.purchaseId, state: "created", accepted: state.review };
      return route.fulfill({ json: state.owned });
    }
    if (path === `/api/purchase-intents/${state.purchaseId}/advance` && state.owned) {
      state.advances += 1;
      state.advanceIds.push(state.purchaseId);
      state.owned = { ...state.owned, state: state.advanceState };
      await state.beforeAdvance();
      if (state.advanceDelayMs) await new Promise((resolve) => setTimeout(resolve, state.advanceDelayMs));
      if (state.loseAdvanceResponse) return route.fulfill({ status: 504, json: { detail: { code: "internal_server_error" } } });
      return route.fulfill({ json: state.owned });
    }
    if (state.originalHistory && path === `/api/purchase-intents/${state.originalHistory.purchase_intent_id}`) {
      return route.fulfill({ json: state.originalHistory });
    }
    if (path === `/api/purchase-intents/${state.purchaseId}`) return route.fulfill({ json: state.owned });
    if (path === "/api/billing/widget-bootstrap") {
      const body = route.request().postDataJSON();
      state.bootstraps.push(body);
      await state.beforeBootstrap();
      const response = widgetResponse(Boolean(body.purchase_intent_id));
      if (response.payment_target) response.payment_target.purchase_intent_id = body.purchase_intent_id;
      return route.fulfill({ json: response });
    }
    return route.fulfill({ status: 503, json: { detail: { code: "synthetic_unexpected_request" } } });
  });
  return state;
}

async function openProduct(page: Page) {
  await page.goto("/ru/products/proposal_ai");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  return page.getByRole("main");
}

async function openCheckout(page: Page, held = false) {
  const product = await openProduct(page);
  await expect(page.locator('#purchase, a[href="#purchase"]')).toHaveCount(0);
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await expect(page.locator("iframe")).toHaveCount(0);
  const action = product.getByRole("link", { name: held ? ru.ProductConditions.continue : ru.ProductConditions.subscribe });
  const query = held ? `purchase=${savedPurchase.purchase_intent_id}` : "product=proposal_ai";
  await expect(action).toHaveAttribute("href", `/ru/account?${query}#billing`);
  await action.click();
  await expect(page).toHaveURL(`/ru/account?${query}#billing`);
  return page.getByRole("region", { name: ru.Billing.title });
}

test("account uses the shared heading, purchase selector border and keyboard focus", async ({ page }, testInfo) => {
  await syntheticBilling(page);
  await page.goto("/ru/account");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const selector = page.getByRole("region", { name: ru.Billing.title }).getByRole("combobox");
  await expect(selector).toBeEnabled();
  if (testInfo.project.use.isMobile) {
    await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toHaveCSS("font-size", "30px");
  }
  await expect(selector).toHaveCSS("border-color", "rgb(165, 174, 214)");
  await selector.focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(selector).toBeFocused();
  await expect(selector).toHaveCSS("outline", "rgb(165, 180, 252) solid 2px");
});

test("unavailable offers hide new Buy while saved purchases remain resumable", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  await page.route("**/api/catalog/products/proposal_ai", (route) => route.fulfill(state.catalogUnavailable
    ? { status: 503, json: { detail: { code: "catalog_unavailable" } } }
    : { json: { ...configuredProduct, availability: "UNMAPPED", offer: null } }));
  const panel = await openProduct(page);
  await expect(panel.getByRole("region", { name: ru.ProductConditions.title })
    .getByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
  await expect(panel.getByRole("link", { name: ru.ProductConditions.subscribe })).toHaveCount(0);
  await expect(panel.getByRole("button", { name: ru.Purchase.buy, exact: true })).toHaveCount(0);
  expect(state.confirmations).toEqual([]);
  expect(state.bootstraps).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("unavailable-buy.png"), fullPage: true });
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  state.owned = { ...savedPurchase, state: "created" };
  state.catalogUnavailable = true;
  await page.reload();
  await panel.getByRole("link", { name: ru.ProductConditions.continue }).click();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await billing.getByRole("button", { name: ru.Purchase.continue, exact: true }).click();
  await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  expect(state.advances).toBe(1);
  expect(state.confirmations).toEqual([]);
});

test("guest enters the selected checkout before signing in", async ({ page }) => {
  const state = await syntheticBilling(page, false);
  const panel = await openProduct(page);
  await panel.getByRole("link", { name: ru.ProductConditions.subscribe }).click();
  await expect(page).toHaveURL("/ru/account?product=proposal_ai#billing");
  await expect(page.getByRole("heading", { name: ru.Auth.dialogTitle })).toBeVisible();
  await expect(panel.getByRole("button", { name: ru.Purchase.buy, exact: true })).toHaveCount(0);
  expect(state.confirmations).toEqual([]);
  expect(state.bootstraps).toEqual([]);
});

test("saved account link recovers the original and preserves its terminal outcome after replacement", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  const originalId = savedPurchase.purchase_intent_id;
  const savedUrl = `/ru/account?purchase=${originalId}#billing`;
  state.advanceState = "manual_review";
  const product = await openCheckout(page);
  await product.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  await product.getByRole("checkbox").check();
  await product.getByRole("button", { name: ru.Purchase.confirm }).click();
  await expect(product.getByText(ru.Purchase.states.manual_review)).toBeVisible();

  await page.goto(savedUrl);
  const billing = page.getByRole("region", { name: ru.Billing.title });
  const recover = billing.getByRole("button", { name: ru.Purchase.recover });
  await expect(recover).toBeVisible();
  state.advanceState = "linked";
  state.loseAdvanceResponse = true;
  await expect(billing.getByRole("combobox")).toHaveValue(originalId);
  await recover.focus();
  await recover.press("Enter");
  await expect(billing.getByRole("button", { name: ru.Billing.pay, exact: true })).toBeFocused();
  state.loseAdvanceResponse = false;
  await expect(billing.getByRole("alert")).toHaveCount(0);
  expect(state.advanceIds).toEqual([originalId, originalId]);
  expect(state.confirmations).toHaveLength(1);
  expect(state.bootstraps).toEqual([]);

  state.originalHistory = { ...savedPurchase, state: "resolved_external_terminal", scope_held: false };
  state.owned = null;
  state.purchaseId = "55555555-5555-4555-8555-555555555555";
  state.review = {
    ...purchaseReview,
    expected_fingerprint: `sha256:${"f".repeat(64)}`,
    terms: { ...purchaseReview.terms, recurring_amount: "125", recurring_unit_amount: "125" },
  };
  await page.reload();
  await expect(billing.getByText(ru.Purchase.states.resolved_external_terminal)).toBeVisible();
  const productLink = billing.getByRole("link", { name: ru.Account.products.detailAction });
  await productLink.focus();
  await productLink.press("Enter");
  await page.getByRole("link", { name: ru.ProductConditions.subscribe }).click();
  await product.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  const consent = product.getByRole("checkbox");
  const confirm = product.getByRole("button", { name: ru.Purchase.confirm });
  await expect(consent).not.toBeChecked();
  await expect(confirm).toBeDisabled();
  await consent.focus();
  await consent.press("Space");
  await confirm.focus();
  await confirm.press("Enter");
  await expect(product.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  await expect(page).toHaveURL(`/ru/account?purchase=${state.purchaseId}#billing`);
  expect(state.confirmations).toHaveLength(2);
  expect(state.confirmations[1].key).not.toBe(state.confirmations[0].key);
  expect(state.confirmations[1].body).toMatchObject({ expected_fingerprint: state.review.expected_fingerprint });
  expect(state.advanceIds).toEqual([originalId, originalId, state.purchaseId]);

  await page.goto(savedUrl);
  await page.reload();
  await expect(billing.getByText(ru.Purchase.states.resolved_external_terminal)).toBeVisible();
  await expect(billing.getByText(ru.Purchase.reference.replace("{id}", originalId))).toBeVisible();
  await expect(billing.locator(`option[value="${state.purchaseId}"]`)).toHaveCount(1);
  await expect(billing.locator(`option[value="${originalId}"]`)).toHaveCount(0);
  await expect(billing.getByRole("button", { name: ru.Billing.pay, exact: true })).toHaveCount(0);
  await expect(page.locator("iframe")).toHaveCount(0);
  expect(state.bootstraps).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("saved-terminal-outcome.png"), fullPage: true });
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
});

test("explicit account payment shows the verified target before Widget READY after session loading and scroll", async ({ page }) => {
  await page.setViewportSize({ width: 568, height: 320 });
  const state = await syntheticBilling(page);
  state.owned = savedPurchase;
  state.readyFailure = true;
  const bootstrapReply = Promise.withResolvers<void>();
  state.beforeBootstrap = () => bootstrapReply.promise;

  const panel = await openProduct(page);
  const sessionStarted = Promise.withResolvers<void>();
  const sessionReply = Promise.withResolvers<void>();
  await page.route("**/api/auth/session", async (route) => {
    sessionStarted.resolve();
    await sessionReply.promise;
    await route.fallback();
  });

  const billing = page.getByRole("region", { name: ru.Billing.title });
  try {
    await panel.getByRole("link", { name: ru.ProductConditions.continue }).click();
    await sessionStarted.promise;
    await expect(billing).toHaveCount(0);
    sessionReply.resolve();
    expect(state.bootstraps).toEqual([]);
    await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
    await expect.poll(() => state.bootstraps.length).toBe(1);
    await page.mouse.move(540, 275);
    await page.mouse.wheel(0, 305);
    await expect.poll(() => billing.evaluate((section) => section.getBoundingClientRect().top)).toBeLessThan(-100);
  } finally {
    sessionReply.resolve();
    bootstrapReply.resolve();
  }

  const paymentTarget = billing.getByText(/synthetic-agreement/);
  await expect(paymentTarget).toContainText("synthetic-seller");
  await expect(paymentTarget).toBeInViewport({ ratio: 1 });
  await expect.poll(() => paymentTarget.evaluate((element) => {
    const header = document.querySelector(".top-nav")!;
    return element.getBoundingClientRect().top - header.getBoundingClientRect().bottom;
  })).toBeGreaterThanOrEqual(0);
  await expect(billing.getByRole("button", { name: ru.Billing.loading })).toBeDisabled();
  expect(state.bootstraps).toEqual([{ purchase_intent_id: savedPurchase.purchase_intent_id }]);
});

test("purchase prepares once, then one wide cabinet Widget verifies the selected purchase", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  state.termsChanged = true;
  const panel = await openCheckout(page);
  await panel.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  await expect(panel.getByRole("button", { name: ru.Purchase.confirm })).toBeDisabled();
  await panel.getByRole("checkbox").check();
  await panel.getByRole("button", { name: ru.Purchase.confirm }).click();
  await expect(panel.getByRole("alert")).toContainText(ru.Billing.errors.termsChanged);
  await expect(panel.getByRole("button", { name: ru.Purchase.buy })).toHaveCount(0);
  await panel.getByRole("button", { name: ru.CatalogPreview.checkAvailability }).click();
  await panel.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  await expect(panel.getByRole("checkbox")).not.toBeChecked();
  await panel.getByRole("checkbox").check();
  const acceptedAt = performance.now();
  const confirmation = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/purchase-intents" && response.request().method() === "POST")
    .then(() => performance.now());
  const advanced = page.waitForResponse((response) => new URL(response.url()).pathname.endsWith("/advance"))
    .then(() => performance.now());
  await panel.getByRole("button", { name: ru.Purchase.confirm }).click();
  await expect(panel.getByRole("heading", { name: ru.Purchase.states.linked })).toBeVisible();
  const preparedAt = performance.now();
  await expect(page.locator("iframe")).toHaveCount(0);
  expect(state.bootstraps).toEqual([]);
  const products = page.getByRole("region", { name: ru.Account.products.title });
  await expect(products.getByRole("article")).toHaveCount(1);
  await expect(products.getByText(ru.Account.products.empty)).toHaveCount(0);
  await expect(products.getByText(ru.Account.products.prepared)).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("purchase-prepared.png"), fullPage: true });
  const bootstrapPath = "/api/billing/widget-bootstrap";
  const bootstrapStart = page.waitForRequest((request) => new URL(request.url()).pathname === bootstrapPath)
    .then(() => performance.now());
  const bootstrapEnd = page.waitForResponse((response) => new URL(response.url()).pathname === bootstrapPath)
    .then(() => performance.now());
  await expect(panel.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  await expect(page).toHaveURL(`${new URL(page.url()).origin}/ru/account?purchase=${savedPurchase.purchase_intent_id}#billing`, { timeout: 20000 });
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await expect(billing.getByRole("combobox")).toHaveValue(savedPurchase.purchase_intent_id);
  await billing.getByRole("combobox").selectOption("");
  await expect(billing.getByRole("button", { name: ru.Billing.open, exact: true })).toBeEnabled();
  await billing.getByRole("combobox").selectOption(savedPurchase.purchase_intent_id);
  await expect(billing.getByRole("button", { name: ru.Billing.pay, exact: true })).toBeEnabled();
  expect(state.bootstraps).toEqual([]);
  const paymentClickAt = performance.now();
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  const frame = page.frameLocator(`iframe[title="${ru.Billing.frameTitle}"]`).frameLocator('iframe[title="Synthetic LBX"]');
  await expect(frame.getByText("Synthetic payment view")).toBeVisible();
  const readyAt = performance.now();
  const viewportHeight = await page.evaluate(() => window.innerHeight);
  await expect.poll(() => frame.locator("html").evaluate((element) => element.clientHeight))
    .toBeGreaterThanOrEqual(Math.max(800, viewportHeight));
  const bootstrapStartedAt = await bootstrapStart;
  const bootstrapFinishedAt = await bootstrapEnd;
  const confirmedAt = await confirmation;
  await testInfo.attach("synthetic-purchase-timings", {
    contentType: "application/json",
    body: JSON.stringify({
      confirmationMs: Math.round(confirmedAt - acceptedAt),
      advanceMs: Math.round(await advanced - confirmedAt),
      preparationVisibleMs: Math.round(preparedAt - acceptedAt),
      waitBeforePaymentClickMs: Math.round(paymentClickAt - preparedAt),
      paymentToBootstrapMs: Math.round(bootstrapStartedAt - paymentClickAt),
      bootstrapMs: Math.round(bootstrapFinishedAt - bootstrapStartedAt),
      widgetReadyMs: Math.round(readyAt - bootstrapFinishedAt),
      acceptanceToWidgetReadyMs: Math.round(readyAt - acceptedAt)
    })
  });
  await expect(page.locator("iframe")).toHaveCount(1);
  await expect(billing.getByText(/synthetic-agreement/)).toContainText("synthetic-seller");
  await expect(billing.getByText("Выбранный продукт: proposal_ai")).toBeVisible();
  await products.getByRole("button", { name: ru.Account.products.paid.refresh }).click();
  await expect(products.getByRole("article")).toHaveCount(1);
  await expect(products.getByRole("link", { name: ru.Account.products.allProducts })).toHaveAttribute("href", "/ru/products");
  await expect(products.getByRole("link", { name: ru.Account.products.detailAction })).toHaveAttribute("href", "/ru/products/proposal_ai");
  expect(state.confirmations).toHaveLength(2);
  expect(state.advances).toBe(1);
  expect(state.bootstraps).toEqual([{ purchase_intent_id: savedPurchase.purchase_intent_id }]);
  await page.screenshot({ path: testInfo.outputPath("cabinet-payment.png"), fullPage: true });
  await expect(billing.getByRole("button", { name: ru.Billing.refresh, exact: true })).toHaveAccessibleDescription(ru.Billing.refreshHint);
  await billing.getByRole("button", { name: ru.Billing.refresh, exact: true }).click();
  await expect(frame.getByText("Synthetic payment view")).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(1);
  await expect(billing.getByRole("combobox")).toHaveValue(savedPurchase.purchase_intent_id);
  expect(state.bootstraps).toEqual(Array(2).fill({ purchase_intent_id: savedPurchase.purchase_intent_id }));
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  const openAccessibility = await new AxeBuilder({ page }).analyze();
  expect(openAccessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await billing.getByRole("button", { name: ru.Billing.close }).click();
  await products.getByRole("button", { name: ru.Purchase.manage }).click();
  expect(state.bootstraps).toHaveLength(2);
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect(frame.getByText("Synthetic payment view")).toBeVisible();
  expect(state.bootstraps).toEqual(Array(3).fill({ purchase_intent_id: savedPurchase.purchase_intent_id }));
  await page.reload();
  await expect(billing.getByRole("combobox")).toHaveValue(savedPurchase.purchase_intent_id);
  await expect(page.locator("iframe")).toHaveCount(0);
  expect(state.bootstraps).toHaveLength(3);
  const storage = await page.evaluate(() => ({ local: { ...localStorage }, session: { ...sessionStorage }, url: location.href }));
  expect(JSON.stringify(storage)).not.toContain("synthetic-widget-token");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("cabinet-reload.png"), fullPage: true });
});

test("preparation beyond five seconds produces the compact state without opening billing", async ({ page }) => {
  const state = await syntheticBilling(page);
  state.advanceDelayMs = 5556;
  const panel = await openCheckout(page);
  await panel.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  await panel.getByRole("checkbox").check();
  await panel.getByRole("button", { name: ru.Purchase.confirm }).click();
  await expect(panel.getByRole("button", { name: ru.Billing.pay })).toBeVisible({ timeout: 15000 });
  await expect(panel.getByRole("alert")).toHaveCount(0);
  expect(state.confirmations).toHaveLength(1);
  expect(state.advances).toBe(1);
  expect(state.bootstraps).toEqual([]);
});

test("keyboard recovery keeps focus until polling offers payment", async ({ page }) => {
  const state = await syntheticBilling(page);
  state.owned = { ...savedPurchase, state: "awaiting_external_result" };
  state.advanceState = "awaiting_external_result";
  state.advanceDelayMs = 12_000;
  const panel = await openCheckout(page, true);
  const continuation = panel.getByRole("button", { name: ru.Purchase.continue, exact: true });
  await continuation.focus();
  await page.keyboard.press("Enter");
  await expect.poll(() => state.advances).toBe(1);
  await expect(continuation).toBeDisabled();
  await expect(continuation).toBeFocused();
  await page.keyboard.press("Enter");

  state.owned = savedPurchase;
  await expect(panel.getByRole("button", { name: ru.Billing.pay })).toBeFocused({ timeout: 9000 });
  expect(state.confirmations).toEqual([]);
  expect(state.advances).toBe(1);
  expect(state.bootstraps).toEqual([]);
});

for (const outcome of ["payment", "session refusal"] as const) {
  test(`keyboard confirmation keeps focus through ${outcome}`, async ({ page }) => {
    const state = await syntheticBilling(page);
    const confirmationReply = Promise.withResolvers<void>();
    const advanceReply = Promise.withResolvers<void>();
    let confirmationRequests = 0;
    state.beforeAdvance = () => advanceReply.promise;
    await page.route("**/api/purchase-intents", async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      confirmationRequests += 1;
      await confirmationReply.promise;
      return outcome === "payment" ? route.fallback() : route.abort("failed");
    });
    if (outcome !== "payment") {
      await page.route("**/api/purchase-intents/current?*", (route) => confirmationRequests
        ? route.fulfill({ status: 401, json: { detail: { code: "billing_session_required" } } })
        : route.fallback());
    }

    const panel = await openCheckout(page);
    try {
      await panel.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
      await panel.getByRole("checkbox").check();
      await panel.getByRole("button", { name: ru.Purchase.confirm, exact: true }).focus();
      await page.keyboard.press("Enter");
      const retry = panel.getByRole("button", { name: ru.Purchase.retryConfirm });
      await expect.poll(() => confirmationRequests).toBe(1);
      await expect(retry).toBeDisabled();
      await expect(retry).toBeFocused();
      await page.keyboard.press("Enter");

      confirmationReply.resolve();

      if (outcome === "payment") {
        const preparing = panel.getByRole("button", { name: ru.Purchase.continue, exact: true });
        await expect(preparing).toBeDisabled();
        await expect(preparing).toBeFocused();
        await page.keyboard.press("Enter");
        await expect(panel.getByRole("button", { name: ru.Billing.pay })).toBeFocused({ timeout: 9000 });
        expect(state.advances).toBe(1);
      } else {
        await expect(panel.getByRole("alert")).toContainText(ru.Billing.errors.session);
        await expect(retry).toHaveCount(0);
        await expect(panel.getByRole("button", { name: ru.Purchase.retry })).toBeFocused();
        expect(state.advances).toBe(0);
      }
      expect(confirmationRequests).toBe(1);
      expect(state.bootstraps).toEqual([]);
    } finally {
      confirmationReply.resolve();
      advanceReply.resolve();
    }
  });
}

test("recovered agreement allows explicit continuation of the same purchase", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  state.advanceState = "awaiting_external_result";
  const panel = await openCheckout(page);
  await panel.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  await panel.getByRole("checkbox").check();
  await panel.getByRole("button", { name: ru.Purchase.confirm }).click();
  await expect(panel.getByText(ru.Purchase.states.awaiting_external_result)).toBeVisible();

  state.owned = { ...savedPurchase, state: "preparing", reason: "purchase_pending" };
  const continuation = panel.getByRole("button", { name: ru.Purchase.continue, exact: true });
  await expect(continuation).toBeEnabled();
  await expect(panel.getByText(ru.Purchase.states.awaiting_external_result)).toHaveCount(0);
  expect(state.confirmations).toHaveLength(1);
  expect(state.advances).toBe(1);
  await page.screenshot({ path: testInfo.outputPath("agreement-recovered.png"), fullPage: true });
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);

  state.advanceState = "linked";
  await continuation.click();
  await expect(panel.getByRole("button", { name: ru.Billing.pay })).toBeVisible();
  expect(state.confirmations).toHaveLength(1);
  expect(state.advances).toBe(2);
  expect(state.bootstraps).toEqual([]);
});

test("UNKNOWN recovery remains available without catalog and billing can retry the same purchase", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  state.owned = { ...savedPurchase, state: "awaiting_external_result", reason: "purchase_pending" };
  state.catalogUnavailable = true;
  state.scriptFailure = true;
  const panel = await openCheckout(page, true);
  await expect(panel.getByText(ru.Purchase.states.awaiting_external_result)).toBeVisible();
  await expect(panel.getByRole("button", { name: ru.Purchase.buy, exact: true })).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("purchase-saved.png"), fullPage: true });
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await panel.getByRole("button", { name: ru.Purchase.continue, exact: true }).click();
  await expect(panel.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await expect(billing.getByRole("combobox")).toHaveValue(savedPurchase.purchase_intent_id);
  expect(state.bootstraps).toEqual([]);
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect(billing.getByRole("alert")).toContainText(ru.Billing.errors.sdk);
  await expect(billing.getByRole("alert")).toContainText("synthetic-request");
  await page.screenshot({ path: testInfo.outputPath("cabinet-sdk-failure.png"), fullPage: true });
  state.scriptFailure = false;
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect(page.frameLocator(`iframe[title="${ru.Billing.frameTitle}"]`).frameLocator('iframe[title="Synthetic LBX"]').getByText("Synthetic payment view")).toBeVisible();
  expect(state.confirmations).toEqual([]);
  expect(state.advances).toBe(1);
  await page.evaluate(() => {
    localStorage.removeItem("anytoolai_session_token_v1");
    window.dispatchEvent(new Event("anytoolai_session_changed"));
  });
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: ru.Auth.dialogTitle })).toBeVisible();
});

test("a late payment bootstrap cannot mount after cross-tab logout", async ({ page }) => {
  const state = await syntheticBilling(page);
  state.owned = savedPurchase;
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  state.beforeBootstrap = async () => pending;
  const panel = await openProduct(page);
  await panel.getByRole("link", { name: ru.ProductConditions.continue }).click();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await expect(billing.getByRole("combobox")).toHaveValue(savedPurchase.purchase_intent_id);
  expect(state.bootstraps).toEqual([]);
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect.poll(() => state.bootstraps.length).toBe(1);
  await page.evaluate(() => {
    localStorage.removeItem("anytoolai_session_token_v1");
    window.dispatchEvent(new StorageEvent("storage", { key: "anytoolai_session_token_v1", storageArea: localStorage }));
  });
  const response = page.waitForResponse((result) => new URL(result.url()).pathname === "/api/billing/widget-bootstrap");
  finish();
  await response;
  await expect(page.getByRole("heading", { name: ru.Auth.dialogTitle })).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(0);
});

test("an empty cabinet has no catalog cards and account viewing needs no purchase", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  await page.goto("/ru/account");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  await expect(page.getByText(ru.Account.products.empty)).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(0);
  await page.getByRole("button", { name: ru.Billing.open, exact: true }).click();
  await expect(page.frameLocator(`iframe[title="${ru.Billing.frameTitle}"]`).frameLocator('iframe[title="Synthetic LBX"]').getByText("Synthetic account view")).toBeVisible();
  expect(state.bootstraps).toEqual([{}]);
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("cabinet-empty.png"), fullPage: true });
});

test("nested Widget READY timeout keeps a correlated safe error and retries the same purchase", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  state.owned = savedPurchase;
  state.readyFailure = true;
  const diagnostics: string[] = [];
  page.on("console", (message) => { if (message.type() === "warning") diagnostics.push(message.text()); });
  await page.goto(`/ru/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect(billing.getByRole("alert")).toContainText(ru.Billing.errors.sdk, { timeout: 25000 });
  await expect(billing.getByRole("alert")).toContainText("synthetic-request");
  await expect(page.locator("iframe")).toHaveCount(0);
  expect(diagnostics.filter((entry) => entry.startsWith("billing_widget_load_failed"))).toHaveLength(1);
  expect(diagnostics.join("\n")).toContain("ready_timeout");
  expect(diagnostics.join("\n")).toContain("synthetic-request");
  expect(diagnostics.join("\n")).not.toContain("synthetic-widget-token");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("cabinet-ready-timeout.png"), fullPage: true });
  state.readyFailure = false;
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect(page.frameLocator(`iframe[title="${ru.Billing.frameTitle}"]`).frameLocator('iframe[title="Synthetic LBX"]').getByText("Synthetic payment view")).toBeVisible();
  // A valid READY cancels the deadline; a loaded checkout must survive it.
  await page.clock.install();
  await page.clock.fastForward(21000);
  await expect(billing.getByRole("alert")).toHaveCount(0);
  expect(state.bootstraps).toEqual(Array(2).fill({ purchase_intent_id: savedPurchase.purchase_intent_id }));
  expect(state.confirmations).toEqual([]);
  expect(state.advances).toBe(0);
  await page.screenshot({ path: testInfo.outputPath("cabinet-ready-retry.png"), fullPage: true });
});

test("returning to an abandoned account visit requires a fresh payment click", async ({ page }) => {
  const state = await syntheticBilling(page);
  state.owned = savedPurchase;
  const path = "/api/purchase-intents/" + savedPurchase.purchase_intent_id;
  let unblock!: () => void;
  const blocked = new Promise<void>((resolve) => { unblock = resolve; });
  let reads = 0;
  await page.route("**" + path, async (route) => {
    reads += 1;
    if (reads === 1) await blocked;
    await route.fulfill({ json: savedPurchase });
  });

  const panel = await openProduct(page);
  const firstCheck = page.waitForRequest((request) => new URL(request.url()).pathname === path);
  await panel.getByRole("link", { name: ru.ProductConditions.continue }).click();
  await firstCheck;
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await expect(billing.getByRole("combobox")).toBeDisabled();
  await page.evaluate(() => window.history.back());
  await expect(panel.getByRole("link", { name: ru.ProductConditions.continue })).toBeVisible();
  unblock();

  const secondCheck = page.waitForResponse((response) => new URL(response.url()).pathname === path);
  await page.evaluate(() => window.history.forward());
  await secondCheck;
  const pay = billing.getByRole("button", { name: ru.Billing.pay, exact: true });
  await expect(pay).toBeEnabled({ timeout: 4000 });
  expect(state.bootstraps).toEqual([]);

  await pay.click();
  await expect(billing.getByRole("button", { name: ru.Billing.refresh })).toBeEnabled();
  expect(state.bootstraps).toEqual([{ purchase_intent_id: savedPurchase.purchase_intent_id }]);
});

test("an expired session closes checkout and moves focus from the Widget to Retry", async ({ page }, testInfo) => {
  const state = await syntheticBilling(page);
  state.owned = savedPurchase;
  const purchasePath = "/api/purchase-intents/" + savedPurchase.purchase_intent_id;
  let permitListRead!: () => void;
  const beforeListRead = new Promise<void>((resolve) => { permitListRead = resolve; });
  let revoked = false;
  await page.route("**/api/purchase-intents", async (route) => {
    await beforeListRead;
    return route.fulfill({ json: { purchases: [{
      purchase_intent_id: savedPurchase.purchase_intent_id,
      product_id: savedPurchase.product_id,
      state: "manual_review",
      created_at: "2026-10-27T12:00:00Z",
    }], next_cursor: null } });
  });
  await page.route("**" + purchasePath, async (route) => {
    return route.fulfill(revoked
      ? { status: 401, json: { detail: { code: "billing_session_required", request_id: "revoked-session" } } }
      : { json: savedPurchase });
  });

  await page.goto(`/ru/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  expect(state.bootstraps).toEqual([]);
  await billing.getByRole("button", { name: ru.Billing.pay }).click();
  await expect(billing.getByRole("button", { name: ru.Billing.refresh })).toBeEnabled();
  const widget = billing.locator("iframe");
  await widget.focus();
  await expect(widget).toBeFocused();

  revoked = true;
  const refusal = page.waitForResponse((response) => new URL(response.url()).pathname === purchasePath && response.status() === 401);
  permitListRead();
  await refusal;

  await expect(billing.getByRole("button", { name: ru.Billing.open })).toBeDisabled();
  await expect(billing.locator("iframe")).toHaveCount(0);
  expect(state.bootstraps).toEqual([{ purchase_intent_id: savedPurchase.purchase_intent_id }]);
  await expect(billing.getByText(ru.Purchase.loading, { exact: true })).toHaveCount(0, { timeout: 4000 });
  await expect(billing.getByRole("alert")).toContainText(ru.Billing.errors.session);
  await expect(billing.getByRole("alert")).toContainText("revoked-session");
  await expect(billing.getByRole("button", { name: ru.Purchase.retry })).toBeFocused();
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("cabinet-expired-session-focus.png"), fullPage: true });
});

test("a paid-access refresh closes expired checkout and lets the buyer sign in again", async ({ page }) => {
  const state = await syntheticBilling(page);
  state.owned = savedPurchase;
  await page.goto("/ru/account");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await billing.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  const refresh = billing.getByRole("button", { name: ru.Billing.refresh });
  await expect(refresh).toBeEnabled();

  const paidAccess = Promise.withResolvers<void>();
  await page.route("**/api/paid-access", async (route) => {
    await paidAccess.promise;
    return route.fulfill({
      status: 401, json: { detail: { code: "billing_session_required", request_id: "expired-cabinet" } }
    });
  });
  await page.route("**/api/auth/session", (route) => route.fulfill({ status: 401, json: { detail: "invalid_session" } }));
  const refusal = page.waitForResponse((response) => new URL(response.url()).pathname === "/api/paid-access" && response.status() === 401);
  await page.getByRole("button", { name: ru.Account.products.paid.refresh }).click();
  await refresh.focus();
  await expect(refresh).toBeFocused();
  paidAccess.resolve();
  await refusal;
  await expect(billing.getByRole("alert")).toContainText(ru.Billing.errors.session);
  await expect(billing.getByRole("alert")).toContainText("expired-cabinet");
  await expect(billing.locator("iframe")).toHaveCount(0);
  await expect(billing.getByRole("button", { name: ru.Billing.open })).toBeDisabled();
  const retry = billing.getByRole("button", { name: ru.Purchase.retry });
  await expect(retry).toBeFocused();
  await retry.press("Enter");
  await expect(page.getByRole("heading", { name: ru.Auth.dialogTitle })).toBeVisible();
  expect(state.bootstraps).toEqual([{ purchase_intent_id: savedPurchase.purchase_intent_id }]);
});

async function startAccountReview(page: Page) {
  const state = await syntheticBilling(page);
  await page.goto("/ru/account?product=proposal_ai#billing");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const billing = page.getByRole("region", { name: ru.Billing.title });
  await billing.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
  await billing.getByRole("checkbox").check();
  return { state, billing };
}

for (const [code, status] of [
  ["purchase_offer_unavailable", 409],
  ["purchase_technical_terms_unavailable", 503],
  ["catalog_product_not_found", 503],
  ["terms_changed", 409]
] as const) {
  test(`account requires new consent and a new key after ${code}`, async ({ page }) => {
    const { state, billing } = await startAccountReview(page);
    state.failure = { code, status };
    const confirm = billing.getByRole("button", { name: ru.Purchase.confirm, exact: true });
    await confirm.click();
    await expect(billing.getByRole("alert")).toContainText("synthetic-refusal");
    await expect(page.locator(".locale-switcher")).toHaveCount(1);
    await expect(confirm).toHaveCount(0);
    await expect(billing.getByRole("checkbox")).toHaveCount(0);
    await expect(billing.getByRole("button", { name: ru.Purchase.retryConfirm })).toHaveCount(0);
    await expect(billing.getByText(ru.Purchase.reviewTitle)).toHaveCount(0);
    expect(state.confirmations).toHaveLength(1);
    expect(state.advances).toBe(0);
    expect(state.bootstraps).toEqual([]);
    state.failure = null;
    state.review = { ...purchaseReview, expected_fingerprint: "sha256:" + "1".repeat(64) };
    await billing.getByRole("button", { name: ru.CatalogPreview.checkAvailability }).click();
    await billing.getByRole("button", { name: ru.Purchase.buy, exact: true }).click();
    await expect(billing.getByRole("checkbox")).not.toBeChecked();
    await expect(confirm).toBeDisabled();
    expect(state.reviews).toBe(2);
    await billing.getByRole("checkbox").check();
    await confirm.click();
    await expect(page).toHaveURL(`/ru/account?purchase=${state.purchaseId}#billing`);
    expect(state.confirmations).toHaveLength(2);
    expect(state.confirmations[0].key).toBeTruthy();
    expect(state.confirmations[1].key).not.toBe(state.confirmations[0].key);
    expect(state.confirmations[1].body).toEqual({
      product_id: state.review.product_id, revision_id: state.review.revision_id,
      expected_fingerprint: state.review.expected_fingerprint,
      expected_technical_terms_digest: state.review.expected_technical_terms_digest,
      documents: state.review.documents.map(({ document_version_id, acceptance_text_hash }) => ({ document_version_id, acceptance_text_hash }))
    });
    expect(state.advanceIds).toEqual([state.purchaseId]);
    await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
    expect(state.bootstraps).toEqual([]);
    await billing.getByRole("button", { name: ru.Billing.pay }).click();
    await expect.poll(() => state.bootstraps).toEqual([{ purchase_intent_id: state.purchaseId }]);
  });
}

for (const failure of ["lost", "internal_server_error", "billing_busy"]) {
  test(`account preserves a frozen confirmation after ${failure}`, async ({ page }) => {
    const { state, billing } = await startAccountReview(page);
    state.failure = { code: failure, status: 503 };
    await billing.getByRole("button", { name: ru.Purchase.confirm, exact: true }).click();
    const retry = billing.getByRole("button", { name: ru.Purchase.retryConfirm });
    await expect(retry).toBeEnabled();
    await expect(billing.getByRole("checkbox")).toBeDisabled();
    expect(state.confirmations).toHaveLength(1);
    state.failure = failure === "billing_busy" ? null : { code: "catalog_product_not_found", status: 503 };
    await retry.click();
    if (failure !== "billing_busy") {
      await expect.poll(() => state.confirmations.length).toBe(2);
      await expect(retry).toBeEnabled();
      await expect(billing.getByRole("checkbox")).toBeDisabled();
      await expect(billing.getByRole("button", { name: ru.Purchase.buy, exact: true })).toHaveCount(0);
      await expect(page.locator(".locale-switcher")).toHaveCount(0);
      state.owned = savedPurchase;
    }
    await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled({ timeout: 9000 });
    await expect(page.locator(".locale-switcher")).toHaveCount(1);
    await expect(retry).toHaveCount(0);
    await expect(page).toHaveURL(`/ru/account?purchase=${state.purchaseId}#billing`);
    expect(state.reviews).toBe(1);
    expect(state.confirmations).toEqual([state.confirmations[0], state.confirmations[0]]);
    expect(state.advances).toBe(failure === "billing_busy" ? 1 : 0);
    expect(state.bootstraps).toEqual([]);
  });
}

test("locale switching waits for the lost confirmation and then follows the saved purchase", async ({ page }) => {
  const { state, billing } = await startAccountReview(page);
  const menu = page.locator(".locale-switcher");
  await expect(menu.locator("a")).toHaveCount(7);
  state.failure = { code: "lost", status: 503 };
  await billing.getByRole("button", { name: ru.Purchase.confirm, exact: true }).click();
  const retry = billing.getByRole("button", { name: ru.Purchase.retryConfirm });
  await expect(retry).toBeEnabled();
  await expect(billing.getByRole("checkbox")).toBeChecked();
  await expect(billing.getByRole("checkbox")).toBeDisabled();
  await expect(menu).toHaveCount(0);
  expect(state.confirmations).toHaveLength(1);

  state.failure = null;
  await retry.click();
  await expect(page).toHaveURL(`/ru/account?purchase=${state.purchaseId}#billing`);
  await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  const header = await openHeader(page);
  await header.locator(".locale-switcher summary").click();
  await header.locator('.locale-switcher a[hreflang="en"]').click();
  await expect(page).toHaveURL(`/en/account?purchase=${state.purchaseId}#billing`);
  await expect(page.getByRole("button", { name: en.Billing.pay, exact: true })).toBeEnabled();
  expect(state.reviews).toBe(1);
  expect(state.confirmations[0].key).toBeTruthy();
  expect(state.confirmations[0].serialized).toBeTruthy();
  expect(state.confirmations).toEqual([state.confirmations[0], state.confirmations[0]]);
  expect(state.advanceIds).toEqual([state.purchaseId]);
  expect(state.bootstraps).toEqual([]);
});

test("Back from account view restores only an explicit retry of the lost confirmation", async ({ page }) => {
  const { state, billing } = await startAccountReview(page);
  state.failure = { code: "lost", status: 503 };
  await billing.getByRole("button", { name: ru.Purchase.confirm, exact: true }).click();
  const retry = billing.getByRole("button", { name: ru.Purchase.retryConfirm });
  await expect(retry).toBeEnabled();
  await billing.getByRole("combobox").selectOption("");
  await expect(page).toHaveURL("/ru/account#billing");
  await expect(retry).toHaveCount(0);
  const menu = page.locator(".locale-switcher");
  await expect(menu).toHaveCount(0);
  await page.goBack();
  await expect(retry).toBeEnabled();
  await expect(menu).toHaveCount(0);
  await page.goForward();
  await expect(page).toHaveURL("/ru/account#billing");
  await expect(retry).toHaveCount(0);
  await expect(menu).toHaveCount(0);
  await page.goBack();
  await expect(retry).toBeEnabled();
  await expect(billing.getByRole("checkbox")).toBeChecked();
  await expect(billing.getByRole("checkbox")).toBeDisabled();
  expect(state.confirmations).toHaveLength(1);
  state.failure = null;
  await retry.click();
  await expect(page).toHaveURL(`/ru/account?purchase=${state.purchaseId}#billing`);
  expect(state.reviews).toBe(1);
  expect(state.confirmations[0].key).toBeTruthy();
  expect(state.confirmations).toEqual([state.confirmations[0], state.confirmations[0]]);
  expect(state.advanceIds).toEqual([state.purchaseId]);
  expect(state.bootstraps).toEqual([]);
});

test("a lost confirmation survives a trip through the catalog in the same tab", async ({ page }) => {
  const { state, billing } = await startAccountReview(page);
  state.failure = { code: "lost", status: 503 };
  await billing.getByRole("button", { name: ru.Purchase.confirm, exact: true }).click();
  const retry = billing.getByRole("button", { name: ru.Purchase.retryConfirm });
  await expect(retry).toBeEnabled();
  await page.getByRole("region", { name: ru.Account.products.title }).getByRole("link", { name: ru.Account.products.allProducts }).click();
  await expect(page).toHaveURL("/ru/products");
  await page.getByRole("article", { name: ru.Catalog.products.proposalAi.name }).getByRole("link").click();
  await page.getByRole("link", { name: ru.ProductConditions.subscribe }).click();
  await expect(page).toHaveURL("/ru/account?product=proposal_ai#billing");
  await expect(retry).toBeEnabled();
  await expect(billing.getByRole("checkbox")).toBeChecked();
  await expect(billing.getByRole("checkbox")).toBeDisabled();
  await expect(billing.getByRole("button", { name: ru.Purchase.buy, exact: true })).toHaveCount(0);
  await expect(page.locator(".locale-switcher")).toHaveCount(0);
  expect(state.confirmations).toHaveLength(1);
  state.failure = null;
  await retry.click();
  await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  expect(state.confirmations[0].key).toBeTruthy();
  expect(state.confirmations).toEqual([state.confirmations[0], state.confirmations[0]]);
  expect(state.reviews).toBe(1);
  expect(state.advanceIds).toEqual([state.purchaseId]);
  expect(state.bootstraps).toEqual([]);
});

test("checking availability after release resumes a new hold from another tab", async ({ page }) => {
  const { state, billing } = await startAccountReview(page);
  state.beforeAdvance = async () => {
    state.owned = { ...savedPurchase, accepted: state.review, state: "failed_before_external_effect", scope_held: false, reason: "terms_changed" };
  };
  await billing.getByRole("button", { name: ru.Purchase.confirm, exact: true }).click();
  await expect(billing.getByText(ru.Purchase.termsChanged)).toBeVisible();
  await expect(billing.getByRole("button", { name: ru.Purchase.buy, exact: true })).toHaveCount(0);
  const check = billing.getByRole("button", { name: ru.CatalogPreview.checkAvailability });
  await expect(check).toHaveCount(1);
  state.purchaseId = "55555555-5555-4555-8555-555555555555";
  state.owned = { ...savedPurchase, purchase_intent_id: state.purchaseId, accepted: state.review };
  await check.click();
  await expect(page).toHaveURL(`/ru/account?purchase=${state.purchaseId}#billing`);
  await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
  expect(state.reviews).toBe(1);
  expect(state.confirmations).toHaveLength(1);
  expect(state.advanceIds).toEqual([savedPurchase.purchase_intent_id]);
  expect(state.bootstraps).toEqual([]);
});

for (const outcome of ["held", "empty", "failed"] as const) {
  test(`marked catalog 404 keeps the requested product with ${outcome} current`, async ({ page }) => {
    const state = await syntheticBilling(page);
    const id = savedPurchase.purchase_intent_id;
    if (outcome === "held") state.owned = { ...savedPurchase, state: "created" };
    const other = { product_id: "brief_decoder", state: "linked", purchase_intent_id: "55555555-5555-4555-8555-555555555555", created_at: "2026-10-27T12:00:00Z" };
    const marked = "/ru/account?purchaseUnavailable=1&";
    await page.route("**/api/catalog/products/proposal_ai", (route) => route.fulfill({
      status: 404, json: { detail: { code: "catalog_product_not_found" } }
    }));
    await page.route("**/api/purchase-intents", (route) => route.request().method() === "GET"
      ? route.fulfill({ json: { purchases: [other], next_cursor: null } }) : route.fallback());
    const reads: string[] = [];
    let offline = outcome === "failed";
    await page.route("**/api/purchase-intents/current?*", (route) => {
      reads.push(new URL(route.request().url()).searchParams.get("product_id")!);
      return offline ? route.fulfill({ status: 503, json: { detail: { code: "unavailable" } } }) : route.fallback();
    });
    await page.goto("/ru/products/proposal_ai?from=paid-start-denied");
    const billing = page.getByRole("region", { name: ru.Billing.title });
    await expect(billing.getByText(ru.Account.purchaseUnavailable)).toBeVisible();
    await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
    await expect(page.getByRole("heading", { name: other.product_id })).toBeVisible();
    await expect(billing.getByRole("combobox")).not.toHaveValue(other.purchase_intent_id);
    const saved = marked + (outcome === "held" ? "purchase=" + id : "product=proposal_ai") + "#billing";
    await expect(page).toHaveURL(saved);
    const portuguese = page.locator('.locale-switcher a[hreflang="pt-BR"]').first();
    await expect(portuguese).toHaveAttribute("href", saved.replace("/ru/", "/pt/"));
    if (outcome === "empty") {
      const header = await openHeader(page);
      await header.locator(".locale-switcher summary").click();
      await portuguese.click();
      await expect(page).toHaveURL(saved.replace("/ru/", "/pt/"));
      await expect(page.getByText(pt.Account.purchaseUnavailable)).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(saved);
    }
    if (outcome === "held") {
      await billing.getByText(ru.Purchase.acceptedTerms).click();
      await expect(billing.getByText(savedPurchase.accepted.technical_terms!.offer.metric_key)).toBeVisible();
      expect(state.advances).toBe(0);
      await billing.getByRole("button", { name: ru.Purchase.continue, exact: true }).click();
      await expect(billing.getByRole("button", { name: ru.Billing.pay })).toBeEnabled();
      expect(state.advanceIds).toEqual([id]);
    } else {
      if (offline) {
        await expect(billing.getByRole("alert")).toContainText(ru.Billing.selectionUnavailable);
        offline = false;
        await billing.getByRole("button", { name: ru.Purchase.refresh, exact: true }).click();
      }
      await expect(billing.getByText(ru.CatalogPreview.notFound)).toBeVisible();
      expect(state.advances).toBe(0);
    }
    expect(new Set(reads)).toEqual(new Set(["proposal_ai"]));
    await billing.getByRole("combobox").selectOption("");
    await expect(page).toHaveURL("/ru/account#billing");
    await expect(billing.getByText(ru.Account.purchaseUnavailable)).toHaveCount(0);
    await page.goBack();
    await expect(page).toHaveURL(saved);
    await expect(billing.getByText(ru.Account.purchaseUnavailable)).toBeVisible();
    await expect(billing.getByRole("combobox")).not.toHaveValue(other.purchase_intent_id);
    await page.reload();
    await expect(billing.getByText(ru.Account.purchaseUnavailable)).toBeVisible();
    await expect(billing.getByRole("combobox")).not.toHaveValue(other.purchase_intent_id);
    expect(state.reviews).toBe(0);
    expect(state.confirmations).toEqual([]);
    expect(state.bootstraps).toEqual([]);
  });
}

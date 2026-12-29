import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./portal-test";
import type { Page } from "@playwright/test";

import ru from "../src/messages/ru.json";
import pt from "../src/messages/pt.json";
import { configuredProduct, simulatedProduct, proposalQuota } from "../tests/fixtures/catalog";
import { emptyPaidState } from "../tests/fixtures/paid-access";
import { purchaseUser, savedPurchase } from "../tests/fixtures/purchase";
import type { AccountPurchaseResponse, CatalogCompleteness } from "../src/generated/api-contracts/types.gen";

test.beforeEach(async ({ page }) => {
  await page.route("**/api/catalog/free-quota/proposal_ai", (route) => route.fulfill({ json: proposalQuota }));
});

async function mockCatalog(page: Page, path: "" | "/products" | "/account") {
  const owned: AccountPurchaseResponse = { purchase_intent_id: savedPurchase.purchase_intent_id, product_id: savedPurchase.product_id, state: "linked", created_at: "2026-10-27T12:00:00Z" };
  const state = {
    products: [configuredProduct], unavailable: false, completeness: "complete" as CatalogCompleteness,
    purchases: [owned], inventoryUnavailable: false, catalogReads: 0
  };
  await page.route("**/api/catalog/products{,/*}", async (route) => {
    state.catalogReads += 1;
    expect(route.request().headers().authorization).toBeUndefined();
    const productId = new URL(route.request().url()).pathname.split("/")[4];
    await route.fulfill(state.unavailable
      ? { status: 503, json: { detail: { code: "catalog_unavailable" } } }
      : { json: productId ? state.products.find((product) => product.product_id === productId) : {
        products: state.products, completeness: state.completeness
      } });
  });
  if (path === "/account") {
    await page.addInitScript(() => localStorage.setItem("anytoolai_session_token_v1", "catalog-session"));
    await page.route("**/api/auth/session", (route) => route.fulfill({ json: {
      authenticated: true,
      user: {
        tenant_id: "anytoolai", region: "ru",
        user_id: "11111111-1111-4111-8111-111111111111",
        email: "catalog@example.com", email_verified: true
      }
    } }));
    await page.route("**/api/paid-access", (route) => route.fulfill({ json: emptyPaidState() }));
    await page.route("**/api/paid-usage", (route) => route.fulfill({ json: { access_revision: 0, items: [] } }));
  }
  await page.route("**/api/purchase-intents", (route) => route.fulfill(state.inventoryUnavailable
    ? { status: 503, json: { detail: { code: "unavailable" } } }
    : { json: { purchases: state.purchases, next_cursor: null } }));
  await page.route("**/api/purchase-intents/current?*", (route) => route.fulfill({ json: { purchase: savedPurchase } }));
  await page.route(`**/api/purchase-intents/${owned.purchase_intent_id}`, (route) => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ json: savedPurchase });
  });
  return state;
}

async function expectCatalogRecovery(page: Page, messages: typeof ru.CatalogPreview, retry: () => Promise<void>) {
  const response = page.waitForResponse("**/api/catalog/products");
  await retry();
  expect((await response).ok()).toBe(true);
  const main = page.getByRole("main");
  await expect(main.getByText(messages.loading)).toHaveCount(0);
  await expect(main.getByText(messages.failed)).toHaveCount(0);
  await expect(main.getByText(messages.partial)).toHaveCount(0);
}

test("catalog detail survives a healthy source response beyond five seconds", async ({ page }, testInfo) => {
  let reads = 0;
  await page.route("**/api/catalog/products/proposal_ai", async (route) => {
    reads += 1;
    // A synthetic successful Portal response, with real browser time/fetch.
    await new Promise((resolve) => setTimeout(resolve, 5709));
    await route.fulfill({ json: simulatedProduct });
  });
  await page.goto("/ru/products/proposal_ai");
  const main = page.getByRole("main");
  await expect(main.getByText(ru.CatalogPreview.simulated)).toBeVisible({ timeout: 15000 });
  await expect(main.getByText(ru.CatalogPreview.failed)).toHaveCount(0);
  expect(reads).toBe(1);
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await testInfo.attach("delayed-catalog-detail", {
    body: await page.screenshot({ fullPage: true }), contentType: "image/png"
  });
});

for (const locale of ["ru", "pt"] as const) {
  for (const path of ["", "/products"] as const) {
    test(`${locale}${path || "/"} keeps the selection stable and published detail terms exact`, async ({ page }, testInfo) => {
      const messages = locale === "pt" ? pt : ru;
      const state = await mockCatalog(page, path);
      const main = page.getByRole("main");
      state.products.push({ ...configuredProduct, product_id: "new_published_tool" });
      await page.goto(`/${locale}${path}`);
      await expect(main.getByRole("article")).toHaveCount(6);
      await expect(main).not.toContainText("new_published_tool");
      await expect(main).not.toContainText("RUB");
      await page.getByRole("button", { name: messages.CookieBanner.acceptAction, exact: true }).click();
      const accessibility = await new AxeBuilder({ page }).analyze();
      expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      await testInfo.attach("published-catalog", { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });
      for (const product of state.products) {
        await page.goto(`/${locale}/products/${product.product_id}`);
        if (product.product_id === "proposal_ai") {
          const terms = main.getByRole("region", { name: messages.ProductConditions.title });
          await expect(terms).toContainText(messages.CatalogPreview.allowance);
          await expect(terms).toContainText(locale === "ru" ? "9 007 199 254 740 993,01 RUB" : "9.007.199.254.740.993,01 RUB");
          await expect(terms).toContainText(locale === "ru" ? "1 месяц" : "1 mês");
          await expect(terms).toContainText("7 generation");
          await expect(main.locator(".catalog-product-id, .approved-offer-detail")).toHaveCount(0);
          await expect(main).not.toContainText(messages.CatalogPreview.quantity);
          await expect(main).not.toContainText(messages.CatalogPreview.periodAnchors.instance_start);
          continue;
        }
        const card = main.locator(".tool-card");
        await expect(card.getByText(product.product_id, { exact: true })).toBeVisible();
        await expect(card.getByText(messages.CatalogPreview.allowance, { exact: true })).toBeVisible();
        await expect(card.getByText(locale === "ru" ? "9 007 199 254 740 993,01 RUB" : "9.007.199.254.740.993,01 RUB")).toBeVisible();
        await expect(card.getByText(locale === "ru" ? "1 месяц" : "1 mês", { exact: true })).toBeVisible();
        await expect(card.getByText(messages.CatalogPreview.periodAnchors.instance_start, { exact: true })).toBeVisible();
        await expect(card.getByText("7 generation")).toBeVisible();
        await expect(card.getByText(messages.CatalogPreview.quantity).locator("..")).toContainText("1");
        for (const slot of ["access", "usage"] as const) {
          const status = messages.Account.products.state[slot];
          await expect(card.getByText(status.label, { exact: true })).toHaveCount(0);
          await expect(card.getByText(status.description, { exact: true })).toHaveCount(0);
        }
        await expect(card.getByText(messages.Account.products.state.commercial.description, { exact: true })).toHaveCount(0);
      }
      await page.reload();
      await expect(main.getByText(messages.CatalogPreview.allowance, { exact: true })).toBeVisible();
    });

    test(`${locale}${path || "/"} combines filters without further requests and recovers from failure`, async ({ page }) => {
      const messages = locale === "pt" ? pt : ru;
      const state = await mockCatalog(page, path);
      const main = page.getByRole("main");
      const cards = main.getByRole("article");
      await page.goto(`/${locale}${path}?source=mail&category=prompts#products`);
      await page.getByRole("button", { name: messages.CookieBanner.acceptAction, exact: true }).click();
      await expect(cards).toHaveCount(1);
      await expect(cards).toHaveAttribute("id", "prompt_optimizer");
      const selected = main.getByRole("button", { pressed: true });
      await expect(selected).toBeInViewport({ ratio: 1 });
      await page.reload();
      await expect(cards).toHaveCount(1);
      await expect(cards).toHaveAttribute("id", "prompt_optimizer");
      await expect(selected).toBeInViewport({ ratio: 1 });
      await expect(main.locator(".chip__count")).toHaveText(["6", "2", "2", "1", "1"]);
      const filters = main.getByRole("group").getByRole("button");
      await main.getByRole("searchbox").fill(" Proposal ");
      await expect(main.getByText(messages.Discovery.empty)).toBeVisible();
      await filters.nth(2).click();
      await expect(page).toHaveURL(/\?source=mail&category=client_texts#products$/);
      await expect(cards).toHaveCount(1);
      await expect(cards).toHaveAttribute("id", "proposal_ai");
      await main.getByRole("button", { name: messages.Discovery.clear }).click();
      await expect(cards).toHaveCount(2);
      await filters.first().click();
      await expect(page).toHaveURL(/\?source=mail#products$/);
      await expect(cards).toHaveCount(6);
      expect(state.catalogReads).toBe(2);
      state.unavailable = true;
      await page.goto(`/${locale}${path}`);
      await expect(main.getByText(messages.CatalogPreview.failed)).toBeVisible();
      await expect(cards).toHaveCount(6);
      state.unavailable = false;
      const retry = main.getByRole("button", { name: messages.CatalogPreview.retry });
      await expectCatalogRecovery(page, messages.CatalogPreview, () => retry.click());
      await expect(cards).toHaveCount(6);
      state.products = [];
      await page.reload();
      await expect(main.getByText(messages.CatalogPreview.loading)).toHaveCount(0);
      await expect(cards).toHaveCount(6);
    });
  }
  test(`${locale}/account lists only owned purchases despite new catalog publications`, async ({ page }, testInfo) => {
    const messages = locale === "pt" ? pt : ru;
    const state = await mockCatalog(page, "/account");
    await page.goto(`/${locale}/account`);
    const products = page.getByRole("region", { name: messages.Account.products.title });
    await expect(products.getByRole("article")).toHaveCount(1);
    state.products.push({ ...configuredProduct, product_id: "new_published_tool" });
    await page.reload();
    await expect(products.getByRole("article")).toHaveCount(1);
    await expect(products.getByText("new_published_tool", { exact: true })).toHaveCount(0);
    await expect(products.getByRole("link", { name: messages.Account.products.detailAction })).toHaveAttribute("href", `/${locale}/products/proposal_ai`);
    await expect(products.getByRole("link", { name: messages.Account.products.allProducts })).toHaveAttribute("href", `/${locale}/products`);
    await expect(products.getByText(messages.Account.products.prepared)).toBeVisible();
    expect(state.catalogReads).toBe(0);
    await page.getByRole("button", { name: messages.CookieBanner.acceptAction, exact: true }).click();
    const accessibility = await new AxeBuilder({ page }).analyze();
    expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await testInfo.attach("owned-products", { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });
  });

  test(`${locale}/account opens product detail and distinguishes unavailable inventory from empty`, async ({ page }) => {
    const messages = locale === "pt" ? pt : ru;
    const state = await mockCatalog(page, "/account");
    await page.goto(`/${locale}/account`);
    await page.getByRole("button", { name: messages.CookieBanner.acceptAction, exact: true }).click();
    const products = page.getByRole("region", { name: messages.Account.products.title });
    await products.getByRole("link", { name: messages.Account.products.detailAction }).click();
    await expect(page).toHaveURL(new RegExp(`/${locale}/products/proposal_ai$`), { timeout: 20000 });
    await expect(page.getByRole("link", { name: messages.ProductConditions.continue })).toBeVisible();
    state.unavailable = true;
    await page.goto(`/${locale}/account`);
    await expect(products.getByRole("article")).toHaveCount(1);
    state.inventoryUnavailable = true;
    await page.reload();
    await expect(products.getByText(messages.Account.products.unavailable)).toBeVisible();
    await expect(products.getByText(messages.Account.products.empty)).toHaveCount(0);
    state.inventoryUnavailable = false;
    await products.getByRole("button", { name: messages.Purchase.retry }).click();
    await expect(products.getByRole("article")).toHaveCount(1);
    state.purchases = [];
    await page.reload();
    await expect(products.getByText(messages.Account.products.empty)).toBeVisible();
    await expect(products.getByRole("article")).toHaveCount(0);
  });
}

// Browser regression with a visibly simulated Portal HTTP response. Real
// PostgreSQL/API/browser acceptance is a separate human walkthrough.
test("anonymous list, canonical-ID direct load and hard reload retain the localized presentation", async ({ page }, testInfo) => {
  const authorization: (string | undefined)[] = [];
  let details = 0;
  await page.route("**/api/catalog/products{,/*}", async (route) => {
    authorization.push(route.request().headers().authorization);
    const list = new URL(route.request().url()).pathname === "/api/catalog/products";
    if (!list) details += 1;
    await route.fulfill({ json: list ? { products: [simulatedProduct] } : simulatedProduct });
  });
  await page.goto("/ru/products/proposal_ai");
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1, name: ru.Catalog.products.proposalAi.name })).toBeVisible();
  await expect(main.getByText(ru.Catalog.products.proposalAi.example)).toBeVisible();
  await expect(main.getByText(ru.CatalogPreview.simulated)).toBeVisible();
  await page.reload();
  await expect(main.getByText(ru.CatalogPreview.simulated)).toBeVisible();
  expect(details).toBeGreaterThanOrEqual(2);
  await main.getByRole("link", { name: ru.Catalog.backToCatalog }).click();
  await main.getByRole("link", { name: /ProposalAI/ }).click();
  await expect(page).toHaveURL(/\/ru\/products\/proposal_ai$/);
  await expect(main.getByText(ru.CatalogPreview.simulated)).toBeVisible();
  await expect(main.getByText(ru.CatalogPreview.purchaseUnavailable)).toBeVisible();
  await expect(main).not.toContainText("RUB");
  expect(authorization.length).toBeGreaterThanOrEqual(4);
  expect(authorization.every((value) => value === undefined)).toBe(true);
  await expect(main.getByRole("button")).toHaveCount(1);
  await expect(main.getByRole("button", { name: ru.ProductGuide.labels.copy })).toBeVisible();
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter((violation) => ["critical", "serious"].includes(violation.impact ?? ""))).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await testInfo.attach("simulated-catalog-preview", {
    body: await page.screenshot({ fullPage: true }), contentType: "image/png"
  });
});

test("Brazilian Portuguese uses exact localized money and product-ID routing", async ({ page }) => {
  await page.route("**/api/catalog/products/*", (route) => route.fulfill({ json: configuredProduct }));
  await page.goto("/pt/products/proposal_ai");
  const terms = page.getByRole("region", { name: pt.ProductConditions.title });
  await expect(terms).toContainText(pt.CatalogPreview.allowance);
  await expect(terms).toContainText("9.007.199.254.740.993,01 RUB");
  await expect(page.locator("html")).toHaveAttribute("lang", "pt-BR");
});

test("unknown ID and API failure remain distinct from an empty catalog", async ({ page }) => {
  await page.route("**/api/catalog/products{,/*}", (route) => {
    const list = new URL(route.request().url()).pathname === "/api/catalog/products";
    return route.fulfill(list ? { json: { products: [] } } : {
      status: 404, json: { detail: { code: "catalog_product_not_found" } }
    });
  });
  await page.goto("/ru/products");
  await expect(page.getByRole("main").getByRole("article")).toHaveCount(6);
  await page.goto("/ru/products/unknown-source-id");
  await expect(page.getByRole("main").getByRole("status").filter({ hasText: ru.CatalogPreview.notFound }))
    .toHaveText(ru.CatalogPreview.notFound);
  await page.route("**/api/catalog/products/*", (route) => route.fulfill({
    status: 503, json: { detail: { code: "catalog_unavailable" } }
  }));
  await page.reload();
  await expect(page.getByRole("main").getByRole("status").filter({ hasText: ru.CatalogPreview.failed }))
    .toContainText(ru.CatalogPreview.failed);
  await expect(page.getByRole("main")).not.toContainText("RUB");
});


for (const [locale, viewport, messages] of [
  ["ru", { width: 1280, height: 900 }, ru],
  ["pt", { width: 390, height: 844 }, pt]
] as const) {
  test(`${locale} partial catalog keeps healthy navigation and recovers after retry`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    const state = await mockCatalog(page, "/products");
    state.completeness = "partial";
    await page.goto(`/${locale}/products`);
    const main = page.getByRole("main");
    await expect(main.getByText(messages.CatalogPreview.partial)).toHaveAttribute("role", "status");
    await page.getByRole("button", { name: messages.CookieBanner.acceptAction, exact: true }).click();
    const accessibility = await new AxeBuilder({ page }).analyze();
    expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await testInfo.attach(`partial-catalog-${locale}`, { body: await page.screenshot(), contentType: "image/png" });
    await main.getByRole("link", { name: /ProposalAI/ }).click();
    await expect(page).toHaveURL(new RegExp(`/${locale}/products/proposal_ai$`));
    await expect(main.getByRole("region", { name: messages.ProductConditions.title })).toContainText(messages.CatalogPreview.allowance);

    state.unavailable = true;
    await page.goto(`/${locale}/products`);
    const retry = main.getByRole("button", { name: messages.CatalogPreview.retry });
    await expect(retry).toBeVisible();
    state.unavailable = false;
    state.completeness = "complete";
    await retry.focus();
    await expectCatalogRecovery(page, messages.CatalogPreview, () => page.keyboard.press("Enter"));
    await expect(main.getByRole("link", { name: /ProposalAI/ })).toBeVisible();
  });
}

test("a catalog miss after a Kernel denial returns to the localized account", async ({ page }) => {
  await page.route("**/api/catalog/products/brief_decoder", (route) => route.fulfill({
    status: 404, json: { detail: { code: "catalog_product_not_found" } }
  }));
  await page.route("**/api/catalog/free-quota/brief_decoder", (route) =>
    route.fulfill({ status: 503, json: { detail: { code: "free_quota_unavailable" } } }));
  await page.goto("/pt/products/brief_decoder?from=paid-start-denied");
  await expect(page).toHaveURL((url) => url.pathname === "/pt/account");
  const destination = new URL(page.url());
  expect(destination.searchParams.getAll("purchaseUnavailable")).toEqual(["1"]);
  expect(destination.searchParams.getAll("product")).toEqual(["brief_decoder"]);
  expect(destination.hash).toBe("#billing");
  await expect(page.getByText(pt.Account.purchaseUnavailable)).toBeVisible();
});

for (const signedIn of [false, true]) {
  test(`Document Summary ignores even a current offer (signed in: ${signedIn})`, async ({ page }) => {
    const state = await mockCatalog(page, signedIn ? "/account" : "/products");
    state.products = [{ ...configuredProduct, product_id: "document_summary" }];
    const purchases: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.startsWith("/api/purchase")) purchases.push(request.method());
    });
    await page.goto("/ru/products/document_summary");
    const main = page.getByRole("main");
    await expect(main.getByText(ru.CatalogPreview.loading)).toHaveCount(0);
    await expect(main.getByText(ru.CatalogPreview.failed)).toHaveCount(0);
    if (signedIn) {
      await expect(page.getByRole("banner").getByText("catalog@example.com", { exact: true })).toBeAttached();
    }
    expect(state.catalogReads).toBe(0);
    await expect(main.getByRole("heading", { name: "Document Summary" })).toBeVisible();
    await expect(main.getByText(ru.Catalog.products.documentSummary.example)).toBeVisible();
    await expect(main.getByRole("link", { name: ru.Catalog.backToCatalog })).toHaveAttribute("href", "/ru/products");
    await expect(main.getByRole("link", { name: ru.ProductConditions.draft })).toHaveAttribute("href", "/ru/privacy");
    await expect(main.getByText(ru.ProductConditions.unavailable)).toBeVisible();
    await expect(main.getByRole("button")).toHaveCount(1);
    await expect(main.getByRole("button", { name: ru.ProductGuide.labels.copy })).toBeVisible();
    await expect(main).not.toContainText("RUB");
    await expect(main).not.toContainText(ru.Purchase.guest);
    expect(purchases).toEqual([]);
  });
}

test("rotation keeps the selected category visible without moving focus", async ({ page }) => {
  await page.setViewportSize({ width: 844, height: 390 });
  await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
  await page.goto("/ru/products?category=prompts");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction }).click();
  const selected = page.getByRole("button", { pressed: true });
  await expect(page.getByRole("article")).toHaveAttribute("id", "prompt_optimizer");
  await page.evaluate(async () => { await document.fonts.ready; });
  const search = page.getByRole("searchbox");
  await search.focus();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(selected).toBeInViewport({ ratio: 1 });
  await expect(search).toBeFocused();
});

test("public conditions are identical and only the verified owner reads the current purchase", async ({ page }, testInfo) => {
  const reads: string[] = [];
  const unexpected: string[] = [];
  let signedIn = false;
  await page.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== new URL(testInfo.project.use.baseURL!).origin && ["fetch", "xhr"].includes(request.resourceType())) {
      unexpected.push(request.method() + " " + url.pathname);
      return route.abort();
    }
    if (!url.pathname.startsWith("/api/")) return route.fallback();
    reads.push(request.method() + " " + url.pathname);
    if (request.method() === "GET") {
      if (url.pathname === "/api/catalog/free-quota/proposal_ai") {
        expect(await request.headerValue("authorization")).toBeNull();
        expect(await request.headerValue("cookie")).toBeNull();
        expect(url.search).toBe("");
        return route.fulfill({ json: proposalQuota });
      }
      if (url.pathname === "/api/catalog/products/proposal_ai") {
        expect(await request.headerValue("authorization")).toBeNull();
        return route.fulfill({ json: configuredProduct });
      }
      if (signedIn && url.pathname === "/api/auth/session") {
        return route.fulfill({ json: { authenticated: true, user: purchaseUser } });
      }
      if (signedIn && url.pathname === "/api/purchase-intents/current") {
        expect(url.searchParams.get("product_id")).toBe("proposal_ai");
        return route.fulfill({ json: { purchase: savedPurchase } });
      }
    }
    unexpected.push(request.method() + " " + url.pathname);
    return route.abort();
  });
  await page.goto("/pt/products/proposal_ai");
  const t = pt.ProductConditions;
  const facts = page.getByRole("region", { name: t.title, exact: true });
  await expect(facts).toContainText("17 execuções");
  await expect(facts).toContainText("7 generation");
  await expect(facts.getByRole("link", { name: t.draft })).toHaveAttribute("href", "/ru/privacy");
  await expect(facts.getByRole("link", { name: t.subscribe })).toHaveAttribute("href", "/pt/account?product=proposal_ai#billing");
  const guestTerms = (await facts.innerText()).replace(t.subscribe, "");
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  expect(reads.sort()).toEqual(["GET /api/catalog/free-quota/proposal_ai", "GET /api/catalog/products/proposal_ai"]);
  await page.getByRole("button", { name: pt.CookieBanner.acceptAction, exact: true }).click();
  signedIn = true;
  await page.evaluate(() => localStorage.setItem("anytoolai_session_token_v1", "synthetic"));
  reads.length = 0;
  await page.reload();
  await expect(page.getByRole("link", { name: t.continue })).toHaveAttribute(
    "href", `/pt/account?purchase=${savedPurchase.purchase_intent_id}#billing`);
  await expect.poll(async () => (await facts.innerText()).replace(t.continue, "")).toBe(guestTerms);
  await expect(page.getByRole("link", { name: t.subscribe })).toHaveCount(0);
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(page.getByRole("main")).not.toContainText(savedPurchase.purchase_intent_id);
  await expect(page.getByRole("main")).not.toContainText("100 generation");
  expect(reads.filter((entry) => entry !== "GET /api/auth/session").sort()).toEqual([
    "GET /api/catalog/free-quota/proposal_ai", "GET /api/catalog/products/proposal_ai", "GET /api/purchase-intents/current"
  ]);
  expect(unexpected).toEqual([]);
  await page.evaluate(async () => { await document.fonts.ready; });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await testInfo.attach("verified-public-terms", { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });
});

import AxeBuilder from "@axe-core/playwright";
import { expect, openHeader, test } from "./portal-test";
import { capturePortalScreenshot } from "./visual-review";
import type { Locator, Page, TestInfo } from "@playwright/test";

import ruMessages from "../src/messages/ru.json";
import { emptyPaidState } from "../tests/fixtures/paid-access";
import { inventedSubscriptionState } from "../tests/helpers/subscription-state";

const removedContracts = [
  "/api/auth/checkout-intent",
  "/api/account/subscriptions",
  "/api/auth/payment-status"
];
const quotaPath = /^\/api\/catalog\/free-quota\/(brief_decoder|proposal_ai|client_update_writer|acceptance_builder|prompt_optimizer)$/;
const publicRead = (request: string) => request.startsWith("GET /api/catalog/products") ||
  (request.startsWith("GET ") && quotaPath.test(request.slice(4)));

test.beforeEach(async ({ page }) => {
  await page.route((url) => quotaPath.test(url.pathname), (route) => route.fulfill({
    status: 404, json: { detail: { code: "free_quota_source_not_found" } }
  }));
  await page.route("**/api/paid-access", (route) => route.fulfill({ json: emptyPaidState() }));
  await page.route("**/api/paid-usage", (route) => route.fulfill({ json: { access_revision: 0, items: [] } }));
  // These layout journeys cover a genuinely empty technical catalog. Unknown
  // product IDs are 404; source outages are covered separately in catalog-preview.
  // Positive source-ID and exact-money coverage lives in catalog-preview.spec.
  await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
  await page.route("**/api/catalog/products/*", (route) => route.fulfill({
    status: 404, json: { detail: { code: "catalog_product_not_found" } }
  }));
  await page.route("**/api/purchase-intents", (route) => route.fulfill({ json: { purchases: [], next_cursor: null } }));
  await page.route("**/api/purchase-intents/current?*", (route) => route.fulfill({ json: { purchase: null } }));
});
const portalRoutes = [
  "/ru",
  "/ru/products",
  "/ru/pricing",
  "/ru/welcome",
  "/ru/products/document_summary",
  "/ru/products/prompt_optimizer",
  "/ru/products/document-summary",
  "/ru/products/prompt-optimizer",
  "/ru/account"
];

function observePortalTraffic(page: Page) {
  const removedContractRequests: string[] = [];
  const scriptRequests: string[] = [];
  const apiRequests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) {
      apiRequests.push(`${request.method()} ${url.pathname}`);
    }
    if (removedContracts.includes(url.pathname.replace(/\/+$/, ""))) {
      removedContractRequests.push(`${request.method()} ${url.pathname}`);
    }
    if (request.resourceType() === "script") {
      scriptRequests.push(`${url.origin}${url.pathname}`);
    }
  });

  return { removedContractRequests, scriptRequests, apiRequests };
}

async function expectPortalBoundary(
  page: Page,
  traffic: ReturnType<typeof observePortalTraffic>,
  testInfo: TestInfo
) {
  const portalOrigin = new URL(page.url()).origin;
  const scriptSources = await page.locator("script[src]").evaluateAll((scripts) =>
    scripts.map((script) => script.getAttribute("src") ?? "")
  );
  const externalScriptRequests = traffic.scriptRequests.filter((url) =>
    new URL(url).origin !== portalOrigin
  );
  const externalScriptSources = scriptSources.filter((source) =>
    new URL(source, page.url()).origin !== portalOrigin
  );
  const providerScriptRequests = traffic.scriptRequests.filter((url) =>
    /cloudpayments|provider-adapters/i.test(url)
  );
  const providerScriptSources = scriptSources.filter((source) =>
    /cloudpayments|provider-adapters/i.test(source)
  );
  const hasCloudPaymentsSdk = await page.evaluate(() => "cp" in window);

  await testInfo.attach("portal-boundary-evidence", {
    body: JSON.stringify({
      route: new URL(page.url()).pathname,
      ...traffic,
      externalScriptRequests,
      externalScriptSources,
      providerScriptRequests,
      providerScriptSources,
      hasCloudPaymentsSdk
    }, null, 2),
    contentType: "application/json"
  });

  expect(traffic.removedContractRequests).toEqual([]);
  expect(providerScriptRequests).toEqual([]);
  expect(providerScriptSources).toEqual([]);
  expect(hasCloudPaymentsSdk).toBe(false);

  // Public browsing and local owned inventory do not open billing or create purchases.
  expect(traffic.apiRequests.filter((request) => request !== "GET /api/auth/session" &&
    request !== "GET /api/purchase-intents" &&
    request !== "GET /api/paid-access" &&
    request !== "GET /api/paid-usage" &&
    !publicRead(request)))
    .toEqual([]);
  const main = page.getByRole("main");
  const footer = page.getByRole("contentinfo");
  const navigation = page.getByRole("navigation", { name: ruMessages.Navigation.mainAriaLabel });
  await expect(main).not.toContainText(/CloudPayments/i);
  await expect(footer).not.toContainText(/CloudPayments/i);
  await expect(navigation).not.toContainText(/CloudPayments/i);
  await expect(main).not.toContainText(/(?:490|990)\s*₽|200\s*k\s*\+|320\s*\/\s*500|3\s*\/\s*10/i);
  await expect(footer).not.toContainText(/(?:490|990)\s*₽|200\s*k\s*\+|320\s*\/\s*500|3\s*\/\s*10/i);
  await expect(main).not.toContainText(inventedSubscriptionState);
  await expect(main).not.toContainText(
    /\d[\d\s.,]*\s*(?:₽|руб|RUB|€|\$)|[€$₽]\s*\d/i
  );
  const copy = (await main.innerText()).replace(ruMessages.Home.hero.note, "")
    .replace(ruMessages.ProductConditions.unavailable, "")
    .replace(ruMessages.ProductConditions.failed, "")
    .replace(ruMessages.ProductConditions.loading, "");
  expect(copy).not.toMatch(/\b(?:free|pro|default)\b|бесплатн[а-яё]*|по умолчанию/i);
  await expect(main).not.toContainText(
    /(?:^|\D)0\s*(?:\/\s*\d+|(?:из|of)\s+\d+|(?:запрос|использован|usage|quota))/i
  );
}

async function expectKeyboardFocus(page: Page, target: Locator) {
  // Reach the action through the real tab order rather than assigning focus.
  for (let attempt = 0; attempt < 24; attempt += 1) {
    await page.keyboard.press("Tab");
    if (await target.evaluate((element) => element === document.activeElement)) {
      break;
    }
  }
  await expect(target).toBeFocused();
  await expect(target).toBeInViewport();
  await expect.poll(() => target.evaluate((element) => {
    const style = window.getComputedStyle(element);
    return style.outlineStyle !== "none" &&
      Number.parseFloat(style.outlineWidth) > 0 &&
      style.outlineColor !== "transparent" &&
      style.outlineColor !== "rgba(0, 0, 0, 0)";
  })).toBe(true);
}

async function expectNoHorizontalOverflow(page: Page) {
  await expect.poll(() => page.evaluate(() =>
    Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) -
    document.documentElement.clientWidth
  )).toBeLessThanOrEqual(0);
}

async function expectMobileLayout(page: Page, testInfo: TestInfo, name: string) {
  await expectNoHorizontalOverflow(page);

  await testInfo.attach(`mobile-${name}-runtime-evidence`, {
    body: JSON.stringify(await page.evaluate(() => ({
      route: window.location.pathname,
      viewportWidth: document.documentElement.clientWidth,
      documentWidth: document.documentElement.scrollWidth,
      bodyWidth: document.body.scrollWidth
    })), null, 2),
    contentType: "application/json"
  });
  await capturePortalScreenshot(page, testInfo, `mobile-${name}`);
}

for (const route of portalRoutes) {
  test(`${route} stays independent of removed commerce contracts and provider scripts`, async ({
    page
  }, testInfo) => {
    const traffic = observePortalTraffic(page);
    const response = await page.goto(route, { waitUntil: "networkidle" });

    expect(response?.status()).toBe(200);
    await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toBeVisible();
    if (route === "/ru/account") {
      await expect(
        page.getByRole("main").getByRole("heading", { name: "Вход или регистрация" })
      ).toBeVisible();
    }
    if (route === "/ru" || route === "/ru/products") {
      await expect(page.getByRole("main").getByRole("article")).toHaveCount(6);
    } else if (route.includes("/products/")) {
      const known = route.includes("_");
      await expect(page.getByText(ruMessages.CatalogPreview.notFound)).toHaveCount(known ? 0 : 1);
      await expect(page.getByText(ruMessages.Purchase.guest)).toHaveCount(0);
    }
    expect(traffic.apiRequests.filter((request) => !publicRead(request))).toEqual([]);

    await expectPortalBoundary(page, traffic, testInfo);
  });
}

test("About uses a static example and both actions open the catalog", async ({ page }, testInfo) => {
  const traffic = observePortalTraffic(page);
  await page.goto("/ru/welcome");
  const main = page.getByRole("main");
  const { Welcome, Catalog, CookieBanner } = ruMessages;
  await expect(main.getByRole("heading", { level: 1 })).toHaveText(Welcome.heading);
  for (const name of Object.values(Catalog.workshops)) {
    await expect(main.getByRole("heading", { name, exact: true })).toBeVisible();
  }
  await expect(main.locator(".landing-steps > li")).toHaveCount(3);
  await expect(main.locator(".collection a")).toHaveCount(4);
  await expect(main.locator(".io .preview__rows dt")).toHaveCount(3);
  await expect(main).toContainText(Welcome.brief);
  await expect(main).toContainText(Catalog.products.briefDecoder.example);
  await expect(main.locator("form, button, input")).toHaveCount(0);
  await page.getByRole("button", { name: CookieBanner.acceptAction, exact: true }).click();
  expect(traffic.apiRequests).toEqual([]);
  const actions = main.getByRole("link", { name: Welcome.action });
  await expect(actions).toHaveCount(2);
  if (testInfo.project.use.hasTouch) {
    await actions.last().tap();
  } else {
    await actions.first().focus();
    await page.keyboard.press("Enter");
  }
  await expect(page).toHaveURL(/\/ru\/products$/);
  await expect(main.getByRole("article")).toHaveCount(6);
});

test("About tool cards retain visible keyboard focus in forced colors", async ({ page }, testInfo) => {
  await page.emulateMedia({ forcedColors: "active" });
  await page.goto("/ru/welcome");
  await page.getByRole("button", { name: ruMessages.CookieBanner.acceptAction, exact: true }).click();
  await page.evaluate(async () => { await document.fonts.ready; });

  const main = page.getByRole("main");
  const cards = main.locator(".collection__step");
  await expect(cards).toHaveCount(4);
  await main.getByRole("link", { name: ruMessages.Welcome.action }).last().focus();
  for (const card of await cards.all()) {
    await page.keyboard.press("Tab");
    await expect(card.getByRole("link")).toBeFocused();
    await expect(card).toHaveCSS("outline-style", "solid");
    await expect(card).toHaveCSS("outline-width", "2px");
  }
  await capturePortalScreenshot(page, testInfo, "welcome-forced-colors-focus", "local-ofl", cards.last());
});

test("home provides keyboard discovery with an empty technical catalog", async ({
  page
}, testInfo) => {
  const traffic = observePortalTraffic(page);
  await page.goto("/ru", { waitUntil: "networkidle" });
  await page.getByRole("button", { name: ruMessages.CookieBanner.acceptAction, exact: true }).click();
  const main = page.getByRole("main");
  const heading = main.getByRole("heading", {
    level: 1,
    name: ruMessages.Home.hero.heading,
    exact: true
  });
  const hero = main.locator("section").filter({ has: page.getByRole("heading", { level: 1 }) });
  await expect(heading).toBeVisible();
  await expect(hero.getByText(ruMessages.Home.hero.description, { exact: true })).toBeVisible();
  await expect(hero.getByText(ruMessages.Home.hero.note)).toBeVisible();
  await expect(hero.getByRole("link")).toHaveCount(0);
  const discovery = main.locator("#products");
  await expect(discovery.getByRole("heading", { level: 2, name: ruMessages.Discovery.title })).toBeVisible();
  await expect(discovery.getByRole("article")).toHaveCount(6);
  await expect(main).not.toContainText(/Proposal Checker|Scope Guard|следующий инструмент|лист ожидания/i);
  await expectKeyboardFocus(page, discovery.getByRole("searchbox"));
  await expectKeyboardFocus(page, discovery.getByRole("link", { name: /Brief Decoder/ }));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/ru\/products\/brief_decoder$/);
  await expect(main.getByRole("heading", { level: 1, name: "Brief Decoder" })).toBeVisible();
  await expectNoHorizontalOverflow(page);
  expect(traffic.apiRequests).toContain("GET /api/catalog/products");
  await expectPortalBoundary(page, traffic, testInfo);
});

for (const [authenticated, entry] of [
  [false, "/ru"], [false, "/ru/products"], [true, "/ru"], [true, "/ru/products"]
] as const) {
  test(`all six tools remain readable without commercial entries from ${entry} (authenticated: ${authenticated})`, async ({
    page
  }) => {
    const traffic = observePortalTraffic(page);
    const email = "cta-portal@example.com";
    if (authenticated) {
      await page.addInitScript(() => {
        window.localStorage.setItem("anytoolai_session_token_v1", "cta-session");
      });
      await page.route("**/api/auth/session", async (route) => {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            authenticated: true,
            user: {
              tenant_id: "anytoolai",
              region: "ru",
              user_id: "11111111-1111-4111-8111-111111111111",
              email,
              email_verified: true
            }
          })
        });
      });
    }

    const main = page.getByRole("main");
    const tools = [
      ["brief_decoder", ruMessages.Catalog.products.briefDecoder],
      ["proposal_ai", ruMessages.Catalog.products.proposalAi],
      ["client_update_writer", ruMessages.Catalog.products.clientUpdateWriter],
      ["acceptance_builder", ruMessages.Catalog.products.acceptanceBuilder],
      ["document_summary", ruMessages.Catalog.products.documentSummary],
      ["prompt_optimizer", ruMessages.Catalog.products.promptOptimizer]
    ] as const;
    await page.goto(entry);
    await page.getByRole("button", { name: ruMessages.CookieBanner.acceptAction }).click();
    for (const [id, product] of tools) {
      if (new URL(page.url()).pathname !== entry) await page.goto(entry);
      const link = main.getByRole("link", { name: `Открыть ${product.name}` });
      await expect(link).toHaveAttribute("href", `/ru/products/${id}`);
      await link.click();
      await expect(page).toHaveURL(new RegExp(`/ru/products/${id}$`));
      await expect(main.getByRole("heading", { level: 1, name: product.name })).toBeVisible();
      await expect(main.getByText(product.example)).toBeVisible();
      await expect(main.getByText(ruMessages.CatalogPreview.loading)).toHaveCount(0);
      await expect(main.getByText(ruMessages.CatalogPreview.notFound)).toHaveCount(0);
      await expect(main.getByText(ruMessages.Purchase.guest)).toHaveCount(0);
      await expect(main.getByRole("button", { name: ruMessages.Purchase.buy })).toHaveCount(0);
      await main.getByRole("link", { name: ruMessages.Catalog.backToCatalog }).click();
      await expect(page).toHaveURL(/\/ru\/products$/);
    }
    expect(traffic.apiRequests.filter((request) => !/^(GET|HEAD|OPTIONS) /.test(request))).toEqual([]);
    if (authenticated) {
      const accountAction = (await openHeader(page)).getByRole("link", { name: new RegExp(email) });
      await expect(accountAction).toHaveAttribute("href", "/ru/account");
      await accountAction.click();
      await expect(main.getByText(email, { exact: true })).toBeVisible();
      await expect(main.getByRole("heading", { name: ruMessages.Account.title, exact: true })).toBeVisible();
    }
  });
}

for (const route of [
  "/ru/auth-checkout",
  "/ru/payment-result"
]) {
  test(`${route} is not found without a compatibility redirect`, async ({ page, request }) => {
    const directResponse = await request.get(route, { maxRedirects: 0 });
    expect(directResponse.status()).toBe(404);
    expect(directResponse.headers().location).toBeUndefined();

    const response = await page.goto(route, { waitUntil: "networkidle" });
    expect(response?.status()).toBe(404);
    expect(response?.request().redirectedFrom()).toBeNull();
    expect(new URL(page.url()).pathname).toBe(route);
    await expect(page.getByRole("heading", { name: "404", exact: true })).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`${route}$`));
  });
}

for (const emailVerified of [true, false]) {
  test(`account preserves identity and email verification with an empty catalog (email verified: ${emailVerified})`, async ({
    page
  }, testInfo) => {
    const traffic = observePortalTraffic(page);
    if (testInfo.project.use.isMobile) {
      await page.setViewportSize({ width: 390, height: 844 });
    }
    const email = emailVerified ? "verified-portal@example.com" : "pending-portal@example.com";
    await page.addInitScript(() => {
      window.localStorage.setItem("anytoolai_session_token_v1", "portal-session");
    });
    await page.route("**/api/auth/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          authenticated: true,
          user: {
            tenant_id: "anytoolai",
            region: "ru",
            user_id: "11111111-1111-4111-8111-111111111111",
            email,
            email_verified: emailVerified
          }
        })
      });
    });

    await page.goto("/ru/account", { waitUntil: "networkidle" });
    await page.getByRole("button", { name: ruMessages.CookieBanner.acceptAction, exact: true }).click();
    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { level: 1, name: ruMessages.Account.title })).toBeVisible();
    await expect(main.locator("h1")).toHaveCount(1);
    const headingTags = await main.locator("h1, h2, h3, h4, h5, h6").evaluateAll((headings) => headings.map((heading) => heading.tagName));
    expect(headingTags[0]).toBe("H1");
    expect(headingTags.slice(1)).toEqual(emailVerified ? ["H2", "H2", "H2"] : ["H2", "H2", "H2", "H2"]);
    const identity = main.getByRole("complementary", { name: ruMessages.Account.authenticated.summaryTitle });
    await expect(identity.getByRole("heading", { level: 2, name: ruMessages.Account.authenticated.summaryTitle })).toBeVisible();
    await expect(identity.getByRole("term")).toHaveText([ruMessages.Account.authenticated.emailLabel]);
    await expect(identity.getByRole("definition")).toHaveText([email]);
    await expect(identity.getByRole("article")).toHaveCount(0);
    await expect(main.getByText(email, { exact: true })).toBeVisible();
    await expect(main.getByText(
      emailVerified ? "Email подтверждён" : "Email не подтверждён",
      { exact: true }
    )).toBeVisible();
    const verificationHeading = identity.getByRole("heading", { level: 2, name: "Подтвердите email", exact: true });
    if (emailVerified) {
      await expect(verificationHeading).toHaveCount(0);
    } else {
      await expect(verificationHeading).toBeVisible();
      await expect(main.getByRole("button", { name: "Отправить письмо ещё раз" })).toBeEnabled();
    }

    const productRegion = main.getByRole("region", { name: ruMessages.Account.products.title });
    await expect(productRegion.getByRole("heading", { level: 2, name: ruMessages.Account.products.title, exact: true })).toBeVisible();
    const billingRegion = main.getByRole("region", { name: ruMessages.Billing.title, exact: true });
    await expect(billingRegion.getByRole("heading", { level: 2, name: ruMessages.Billing.title, exact: true })).toBeVisible();
    const openBilling = billingRegion.getByRole("button", { name: ruMessages.Billing.open, exact: true });
    if (emailVerified) {
      await expect(openBilling).toBeEnabled();
    } else {
      await expect(openBilling).toBeDisabled();
    }
    const headingBox = await main.getByRole("heading", { level: 1 }).boundingBox();
    const identityBox = await identity.boundingBox();
    const productBox = await productRegion.boundingBox();
    expect(headingBox).not.toBeNull();
    expect(identityBox).not.toBeNull();
    expect(productBox).not.toBeNull();
    if (testInfo.project.use.isMobile) {
      expect(headingBox!.y + headingBox!.height).toBeLessThanOrEqual(identityBox!.y);
      expect(identityBox!.y + identityBox!.height).toBeLessThanOrEqual(productBox!.y);
    } else {
      expect(identityBox!.x + identityBox!.width).toBeLessThanOrEqual(headingBox!.x);
      expect(identityBox!.x + identityBox!.width).toBeLessThanOrEqual(productBox!.x);
      expect(headingBox!.y + headingBox!.height).toBeLessThanOrEqual(productBox!.y);
    }
    await expect(productRegion.getByText(ruMessages.Account.products.empty)).toBeVisible();
    await expect(productRegion.getByRole("article")).toHaveCount(0);
    await expect(productRegion.getByRole("link", { name: ruMessages.Account.products.allProducts })).toHaveAttribute("href", "/ru/products");
    await expect(main).not.toContainText(inventedSubscriptionState);
    await expect(main).not.toContainText(
      /\d[\d\s.,]*\s*(?:₽|руб|RUB|€|\$)|[€$₽]\s*\d/i
    );

    const accessibility = await new AxeBuilder({ page }).analyze();
    const seriousOrCritical = accessibility.violations.filter((violation) =>
      violation.impact === "serious" || violation.impact === "critical"
    );
    await testInfo.attach("account-accessibility-evidence", {
      body: JSON.stringify(seriousOrCritical, null, 2),
      contentType: "application/json"
    });
    expect(seriousOrCritical).toEqual([]);
    await expectPortalBoundary(page, traffic, testInfo);
    await expectNoHorizontalOverflow(page);
    const viewport = testInfo.project.use.isMobile ? "mobile" : "desktop";
    const verificationState = emailVerified ? "verified" : "pending-verification";
    await capturePortalScreenshot(page, testInfo, `${viewport}-account-${verificationState}`);
    if (!emailVerified) {
      await expectKeyboardFocus(page, identity.getByRole("button", { name: ruMessages.EmailVerification.pending.resend }));
    }
    await expectKeyboardFocus(page, identity.getByRole("button", { name: ruMessages.Account.authenticated.signOutAction }));
    expect(traffic.apiRequests.filter((request) => request.includes("/api/billing/widget-bootstrap"))).toEqual([]);
    expect(traffic.scriptRequests.filter((url) => new URL(url).pathname === "/lbxwidget.js")).toEqual([]);
    await expect(billingRegion.locator("iframe")).toHaveCount(0);
  });
}

test("RU Portal navigation, product discovery and account forms remain usable at 390x844", async ({
  page
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const traffic = observePortalTraffic(page);
  await page.goto("/ru", { waitUntil: "networkidle" });
  await page.getByRole("button", { name: "Принять", exact: true }).click();

  await expectMobileLayout(page, testInfo, "home");
  const banner = await openHeader(page);
  await expect(banner.getByRole("button", { name: "Войти", exact: true })).toBeEnabled();
  await page.keyboard.press("Escape");
  await page.getByRole("link", { name: /Brief Decoder/ }).click();
  await page.getByRole("link", { name: ruMessages.Catalog.backToCatalog }).click();
  await expect(page).toHaveURL(/\/ru\/products$/);

  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1, name: ruMessages.Catalog.page.title })).toBeVisible();
  await expect(main.getByRole("article")).toHaveCount(6);
  await expectMobileLayout(page, testInfo, "catalog");
  await main.getByRole("link", { name: /ProposalAI/ }).click();
  await expect(main.getByRole("heading", { level: 1, name: "ProposalAI" })).toBeVisible();
  await expect(main.getByText(ruMessages.Catalog.products.proposalAi.example)).toBeVisible();
  await expectMobileLayout(page, testInfo, "product-example");
  await expectKeyboardFocus(page, main.getByRole("link", { name: ruMessages.Catalog.backToCatalog }));
  await page.goto("/ru/account");
  await expect(main.getByRole("heading", { name: "Вход или регистрация" })).toBeVisible();
  await expectKeyboardFocus(page, main.getByLabel("Email"));
  await main.getByLabel("Email").fill("mobile-portal@example.com");
  await page.keyboard.press("Tab");
  await expect(main.getByLabel("Пароль", { exact: true })).toBeFocused();
  await main.getByLabel("Пароль", { exact: true }).fill("Synthetic-password-123!");
  await expect(main.getByRole("button", { name: "Войти", exact: true })).toBeEnabled();
  await expect(main.getByRole("link", { name: "Забыли пароль?" }))
    .toHaveAttribute("href", "/ru/forgot-password");
  await expectMobileLayout(page, testInfo, "account-login");

  await main.getByRole("button", { name: "Регистрация", exact: true }).click();
  const confirmation = main.getByLabel("Повторите пароль");
  await confirmation.fill("Synthetic-password-123!");
  await expect(confirmation).toBeInViewport();
  await expect(confirmation).toHaveValue("Synthetic-password-123!");
  await expect(main.getByRole("checkbox")).toHaveCount(2);
  await main.getByRole("checkbox").first().check();
  await main.getByRole("checkbox").last().check();
  await expect(main.getByRole("button", { name: "Создать аккаунт", exact: true })).toBeEnabled();
  await expectMobileLayout(page, testInfo, "account-registration");
  await expectPortalBoundary(page, traffic, testInfo);
});

test("discovery keeps controls clear of the cookie notice and exposes all six sample formats", async ({ page }, testInfo) => {
  const mobile = testInfo.project.use.isMobile;
  await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  await page.goto("/ru");
  const main = page.getByRole("main");
  const notice = page.locator(".cookie-banner");
  await expect(notice).toBeVisible();
  await expect(main.getByRole("article")).toHaveCount(6);
  await page.evaluate(async () => { await document.fonts.ready; });
  const box = await notice.boundingBox();
  const search = await main.getByRole("searchbox").boundingBox();
  expect(box!.y + box!.height).toBeLessThanOrEqual(search!.y);
  await notice.getByRole("button").click();
  await expect(page.locator("header .brand")).toHaveAttribute("aria-current", "page");
  await page.getByRole("link", { name: ruMessages.Navigation.skip }).press("Enter");
  await expect(main).toBeFocused();
  await expect(main.locator(".product-grid > li.catalog-item > article")).toHaveCount(6);
  await expect(main.locator(".product-card__preview dl")).toHaveCount(2);
  await expect(main.locator(".product-card__preview .preview__letter")).toHaveCount(2);
  await expect(main.locator(".product-card__preview .preview__bubble")).toHaveCount(1);
  await expect(main.locator(".product-card__preview .preview__code span")).toHaveCount(3);
  await main.getByRole("searchbox").fill("Decoder Разбор");
  await expect(main.getByRole("article")).toHaveAttribute("id", "brief_decoder");
  await main.getByRole("searchbox").fill("zzz999");
  await expect(main.getByRole("heading", { name: ruMessages.Discovery.empty })).toBeVisible();
  await expect(main.getByText(ruMessages.Discovery.emptyHint)).toBeVisible();
});

test("home and catalog show a readable reply and expose their sample results", async ({ page }, testInfo) => {
  const mobile = testInfo.project.use.isMobile;
  await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  const writer = ruMessages.Catalog.products.clientUpdateWriter;
  const sampleLabel = ruMessages.Catalog.example;
  const main = page.getByRole("main");

  for (const route of ["/ru", "/ru/products"]) {
    await page.goto(route);
    await expect(main.getByRole("article")).toHaveCount(6);
    await page.evaluate(async () => { await document.fonts.ready; });

    for (const { name, example } of Object.values(ruMessages.Catalog.products)) {
      const card = main.getByRole("article", { name });
      const sample = card.getByRole("figure", { name: sampleLabel });
      expect(await sample.ariaSnapshot()).toContain(example);
    }

    const brief = ruMessages.Catalog.products.briefDecoder;
    const analysis = main.getByRole("article", { name: brief.name }).getByRole("figure", { name: sampleLabel });
    const snapshot = await analysis.ariaSnapshot();
    expect(snapshot).toContain(brief.goalValue);
    expect(snapshot).toContain(brief.deadlineValue);
    expect(snapshot).toContain(brief.deadlineWarning);

    const visual = main.getByRole("article", { name: writer.name }).locator(".product-card__preview");
    const reply = visual.getByText(writer.example, { exact: true });
    const firstLineFits = await reply.evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const firstLine = range.getClientRects()[0];
      const frame = element.closest(".product-card__preview")!.getBoundingClientRect();
      return firstLine.bottom <= frame.bottom;
    });
    expect(firstLineFits).toBe(true);
  }

  await page.goto("/ru/products/client_update_writer");
  const fullExample = main.locator(".details-hero").getByRole("figure", { name: sampleLabel });
  await expect(fullExample.getByText(writer.incoming)).toBeVisible();
  await expect(fullExample.getByText(writer.example)).toBeVisible();
});

test("catalog samples and filter counts keep their full text opacity", async ({ page }, testInfo) => {
  await page.setViewportSize(testInfo.project.use.isMobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  for (const route of ["/ru", "/ru/products"]) {
    await page.goto(route);
    const preview = page.locator("#prompt_optimizer .product-card__preview");
    await expect(preview).toBeVisible();
    await page.evaluate(async () => { await document.fonts.ready; });
    await expect(preview).toHaveCSS("mask-image", "none");
    const task = preview.getByText(ruMessages.Catalog.products.promptOptimizer.task, { exact: true });
    expect(await task.evaluate((line) =>
      line.getBoundingClientRect().bottom <= line.closest(".product-card__preview")!.getBoundingClientRect().bottom
    )).toBe(true);
    await expect(page.locator('.chip[aria-pressed="false"] .chip__count').first()).toHaveCSS("opacity", "1");
  }
});

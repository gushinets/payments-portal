import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./portal-test";
import type { Locator, Page } from "@playwright/test";
import ru from "../src/messages/ru.json";
import { emptyPaidState, paidState } from "../tests/fixtures/paid-access";
import { purchaseUser, savedPurchase, widgetResponse } from "../tests/fixtures/purchase";

async function syntheticPaidCabinet(page: Page, firstActivationPending?: true) {
  const state = {
    paid: paidState(), deadlinePending: false, reads: 0, usageReads: 0, sourceRequests: 0,
    firstPurchase: { ...savedPurchase },
    bootstraps: [] as unknown[], widgetScripts: 0,
  };
  await page.addInitScript(() => localStorage.setItem("anytoolai_session_token_v1", "synthetic-paid-session"));
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/auth/session") return route.fulfill({ json: { authenticated: true, user: purchaseUser } });
    if (path === `/api/purchase-intents/${state.firstPurchase.purchase_intent_id}`) return route.fulfill({ json: state.firstPurchase });
    if (path === "/api/purchase-intents") return route.fulfill({ json: {
      purchases: [state.firstPurchase, { ...savedPurchase, purchase_intent_id: "55555555-5555-4555-8555-555555555555", product_id: "brief_decoder" }].map((item) => ({ ...item, created_at: "2026-10-27T12:00:00Z" })), next_cursor: null
    } });
    if (path === "/api/paid-access") {
      state.reads += 1;
      return route.fulfill(state.deadlinePending
        ? { status: 503, json: { detail: { code: "paid_access_deadline_pending", request_id: "synthetic-browser-paid" } } }
        : { headers: { "Cache-Control": "no-store" }, json: state.paid });
    }
    if (path === "/api/paid-usage") {
      state.usageReads += 1;
      return route.fulfill({ status: 503, json: { detail: { code: "paid_usage_unavailable" } } });
    }
    if (path === "/api/billing/widget-bootstrap") {
      state.bootstraps.push(route.request().postDataJSON());
      return route.fulfill({ json: widgetResponse(true, firstActivationPending) });
    }
    state.sourceRequests += 1;
    return route.fulfill({ status: 503, json: { detail: { code: "synthetic_unexpected_source" } } });
  });
  return state;
}

const a = ru.Account.products.paid;
for (const outcome of ["settled", "refunded"] as const) {
  test(`returning to the cabinet removes payment from an unselected ${outcome} purchase`, async ({ page }, testInfo) => {
    const state = await syntheticPaidCabinet(page);
    state.firstPurchase = { ...savedPurchase, state: "preparing", one_time_payment_ready: true };
    state.paid = emptyPaidState();
    await page.goto("/ru/account");
    const card = page.getByRole("article").filter({ hasText: savedPurchase.product_id });
    const pay = card.getByRole("button", { name: ru.Purchase.continue });
    await expect(page.getByText(a.empty, { exact: true })).toBeVisible();
    await expect(pay).toBeEnabled();
    await expect(page.getByRole("combobox", { name: ru.Billing.selectedPurchase })).toHaveValue("");

    state.firstPurchase = { ...savedPurchase, one_time_payment_ready: false };
    state.paid = outcome === "refunded" ? paidState({
      access_revision: 2, grants: [], allowances: [], effective_until: null,
      products: [{ product_id: savedPurchase.product_id, status: "no_paid_access", observed_at: null, effective_until: null }]
    }) : paidState();
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(card.getByText(outcome === "refunded" ? a.no_paid_access : a.confirmed)).toBeVisible();
    await expect(pay).toHaveCount(0);
    await expect(card.getByText(ru.Purchase.oneTimePackage)).toBeVisible();
    expect(state.bootstraps).toEqual([]);
    if (outcome === "refunded") await page.screenshot({ path: testInfo.outputPath("refunded-purchase.png") });
  });
}

const brief = { product_id: "brief_decoder", status: "unavailable", observed_at: null, effective_until: null } as const;
const pendingPackage = () => paidState({
  access_revision: 0, grants: [], allowances: [], products: [
    { product_id: "proposal_ai", status: "no_paid_access", observed_at: null, effective_until: null, purchase_progress: {
      status: "waiting_for_first_package", purchase_intent_id: savedPurchase.purchase_intent_id,
    } },
    brief,
  ], committed_at: null, effective_until: null,
});
function confirmedPackage() {
  const data = paidState();
  data.products[0].purchase_progress = { status: "confirmed_package", purchase_intent_id: savedPurchase.purchase_intent_id };
  data.products.push(brief);
  return data;
}

async function expectInViewport(locator: Locator) {
  await expect(locator).toBeInViewport({ ratio: 1 });
  expect(await locator.evaluate((element) => {
    const { top, bottom } = element.getBoundingClientRect();
    return top >= (document.querySelector(".top-nav")?.getBoundingClientRect().bottom ?? 0) && bottom <= innerHeight;
  })).toBe(true);
}

test("authenticated cabinet shows committed access independently per product with honest usage and accessible layout", async ({ page }, testInfo) => {
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.name));
  const state = await syntheticPaidCabinet(page);
  state.paid.products.push({ product_id: "brief_decoder", status: "unavailable", observed_at: null, effective_until: null });
  await page.goto("/ru/account");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  const products = page.getByRole("region", { name: ru.Account.products.title });
  const cards = products.getByRole("article");
  await expect(cards).toHaveCount(2);
  await expect(cards.filter({ hasText: "proposal_ai" }).getByText(a.confirmed)).toBeVisible();
  await expect(cards.filter({ hasText: "proposal_ai" }).getByText("Приобретённый лимит: 100 generation", { exact: true })).toBeVisible();
  await expect(cards.filter({ hasText: "brief_decoder" }).getByText(a.unavailable)).toBeVisible();
  await expect(page.getByText(a.usageUnavailable)).toHaveCount(2);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("paid-cabinet.png"), fullPage: true });

  state.deadlinePending = true;
  await page.getByRole("button", { name: a.refresh }).click();
  await expect(products.getByRole("alert")).toContainText(a.deadlinePending);
  await expect(page.getByText(a.confirmed)).toHaveCount(0);
  state.deadlinePending = false;
  state.paid = paidState({ access_revision: 2, grants: [], allowances: [], products: [
    { product_id: "proposal_ai", status: "no_paid_access", observed_at: null, effective_until: null },
    { product_id: "brief_decoder", status: "unavailable", observed_at: null, effective_until: null }
  ], effective_until: null });
  await page.getByRole("button", { name: a.refresh }).click();
  await expect(cards.filter({ hasText: "proposal_ai" }).getByText(a.no_paid_access)).toBeVisible();
  await expect(cards.filter({ hasText: "brief_decoder" }).getByText(a.unavailable)).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("paid-cabinet-empty.png"), fullPage: true });
  expect(state.reads).toBeGreaterThanOrEqual(3);
  expect(state.sourceRequests).toBe(0);
  expect(pageErrors).toEqual([]);
});

async function syntheticWidget(page: Page, state: Awaited<ReturnType<typeof syntheticPaidCabinet>>, checkout: string) {
  await page.route("https://billing.test/lbxwidget.js", (route) => {
    state.widgetScripts += 1;
    return route.fulfill({
      contentType: "application/javascript", body: `window.lbxwidget = () => ({ render(id) {
        const frame = document.createElement("iframe");
        frame.title = "Synthetic LBX";
        frame.src = "https://billing.test/widget/index.html";
        document.getElementById(id).replaceChildren(frame);
      } });`,
    });
  });
  await page.route("https://billing.test/widget/index.html", (route) => route.fulfill({
    contentType: "text/html", body: `${checkout}<script>parent.postMessage({source:"lbx-widget", type:"READY"}, "*");</script>`,
  }));
  return page.frameLocator(`iframe[title="${ru.Billing.frameTitle}"]`).frameLocator('iframe[title="Synthetic LBX"]');
}

test("embedded checkout keeps pending and the exact full package in the viewport", async ({ page }, testInfo) => {
  const state = await syntheticPaidCabinet(page, true);
  state.paid = pendingPackage();
  await page.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
  const frame = await syntheticWidget(page, state, '<button style="margin-top: 220px">Pay in embedded checkout</button>');
  await page.clock.install();
  await page.goto("/ru/account");
  await page.getByRole("article").filter({ hasText: "proposal_ai" }).getByRole("button", { name: ru.Purchase.manage }).click();
  expect(state.bootstraps).toEqual([]);
  await page.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  await expect(frame.getByRole("button", { name: "Pay in embedded checkout" })).toBeVisible();
  const summary = page.getByRole("region", { name: ru.Billing.title }).getByRole("status").filter({ hasText: a.checkingPackage });
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await expectInViewport(summary);
  await frame.getByRole("button", { name: "Pay in embedded checkout" }).click();
  await expectInViewport(summary);
  await page.screenshot({ path: testInfo.outputPath("embedded-pending.png") });
  const { reads, usageReads } = state;
  state.paid = confirmedPackage();
  await page.clock.runFor(2_000);
  const confirmed = page.getByRole("region", { name: ru.Billing.title }).getByRole("status").filter({ hasText: a.confirmed });
  await expect(confirmed).toContainText("proposal_ai");
  await expect(confirmed).toContainText("Приобретённый лимит: 100 generation");
  await expectInViewport(confirmed);
  await expect(page.getByRole("article").filter({ hasText: "brief_decoder" }).getByText(a.unavailable)).toBeVisible();
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  expect(state.reads).toBe(reads + 1);
  expect(state.usageReads).toBe(usageReads);
  expect(state.sourceRequests).toBe(0);
  await page.screenshot({ path: testInfo.outputPath("embedded-confirmed.png") });
});

test("the selected card keeps its activation status after closing the Widget and timing out", async ({ page }) => {
  const state = await syntheticPaidCabinet(page, true);
  state.paid = pendingPackage();
  await page.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
  await syntheticWidget(page, state, "");
  await page.clock.install();
  await page.goto("/ru/account");
  const card = page.getByRole("article").filter({ hasText: "proposal_ai" });
  const sibling = page.getByRole("article").filter({ hasText: "brief_decoder" });
  await card.getByRole("button", { name: ru.Purchase.manage }).click();
  expect(state.bootstraps).toEqual([]);
  await page.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  const summary = page.getByRole("region", { name: ru.Billing.title }).getByRole("status");
  await expect(summary.filter({ hasText: a.checkingPackage })).toBeVisible();
  await page.getByRole("button", { name: ru.Billing.close, exact: true }).click();
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await card.evaluate((element) => element.scrollIntoView({ block: "center", behavior: "instant" }));
  await expectInViewport(card.getByText(a.checkingPackage));
  await expect(sibling.getByText(a.unavailable)).toBeVisible();

  await page.clock.fastForward(300_001);
  await expect(summary.filter({ hasText: a.unconfirmed })).toBeVisible();
  await expectInViewport(card.getByText(a.unconfirmed));
  await expect(sibling.getByText(a.unavailable)).toBeVisible();
  state.paid = confirmedPackage();
  await page.clock.runFor(30_000);
  await expectInViewport(card.getByText(a.confirmed));
  await expectInViewport(card.getByText("Приобретённый лимит: 100 generation"));
});

test("payment popup return refreshes the exact package before the next poll", async ({ page }, testInfo) => {
  const state = await syntheticPaidCabinet(page, true);
  await page.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
  await page.context().route("https://billing.test/checkout", (route) => route.fulfill({
    contentType: "text/html", body: '<button onclick="window.close()">Return to cabinet</button>',
  }));
  const frame = await syntheticWidget(page, state, `<button onclick="window.open('https://billing.test/checkout', '_blank', 'popup,width=420,height=600')">Pay in separate window</button>`);
  const start = new Date("2026-11-23T12:00:00Z");
  await page.clock.install({ time: start });
  state.paid = pendingPackage();
  await page.goto("/ru/account");
  const cards = page.getByRole("region", { name: ru.Account.products.title }).getByRole("article");
  const proposal = cards.filter({ hasText: "proposal_ai" });
  const brief = cards.filter({ hasText: "brief_decoder" });
  await expect(proposal.getByRole("status").filter({ hasText: a.no_paid_access })).toBeVisible();
  await expect(brief.getByText(a.unavailable)).toBeVisible();
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("paid-cabinet-checking.png"), fullPage: true });
  await page.evaluate(() => {
    // Playwright keeps its pages focused even with another Chromium window open.
    document.hasFocus = () => document.documentElement.dataset.cabinetFocused !== "false";
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState !== "visible") document.documentElement.dataset.cabinetHidden = "true";
    });
  });
  await proposal.getByRole("button", { name: ru.Purchase.manage }).click();
  expect(state.bootstraps).toEqual([]);
  await page.getByRole("button", { name: ru.Billing.pay, exact: true }).click();
  const pay = frame.getByRole("button", { name: "Pay in separate window" });
  await expect(pay).toBeVisible();
  const status = page.getByRole("region", { name: ru.Billing.title }).getByRole("status");
  await expectInViewport(status.filter({ hasText: a.checkingPackage }));
  const freezeAt = new Date(await page.evaluate(() => Date.now()) + 1000);
  await page.clock.pauseAt(freezeAt);
  const [popup] = await Promise.all([
    page.waitForEvent("popup", { timeout: 5_000 }),
    pay.press("Enter"),
  ]);
  await page.evaluate(() => { document.documentElement.dataset.cabinetFocused = "false"; });
  await page.clock.runFor(250);
  expect(await page.evaluate(() => document.visibilityState)).toBe("visible");
  const { reads, usageReads } = state;
  state.paid = confirmedPackage();
  await Promise.all([popup.waitForEvent("close"), popup.getByRole("button", { name: "Return to cabinet" }).click()]);
  await page.evaluate(() => { document.documentElement.dataset.cabinetFocused = "true"; });
  await page.clock.runFor(250);
  const confirmed = status.filter({ hasText: a.confirmed });
  await expect(confirmed).toContainText("proposal_ai");
  await expect(confirmed).toContainText("Приобретённый лимит: 100 generation");
  await expectInViewport(confirmed);
  await expect(brief.getByText(a.unavailable)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.dataset.cabinetHidden)).toBeUndefined();
  expect(await page.evaluate(() => Date.now())).toBe(freezeAt.getTime() + 500);
  expect(state.reads).toBe(reads + 1);
  expect(state.usageReads).toBe(usageReads);
  await page.screenshot({ path: testInfo.outputPath("popup-confirmed.png") });
  await page.clock.runFor(2_000);
  expect(state.reads).toBe(reads + 1);
  expect(state.bootstraps).toEqual([{ purchase_intent_id: savedPurchase.purchase_intent_id }]);
  expect(state.widgetScripts).toBe(1);
  expect(state.sourceRequests).toBe(0);
  await expect(pay).toBeVisible();
});

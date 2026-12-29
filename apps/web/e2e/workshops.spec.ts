import AxeBuilder from "@axe-core/playwright";
import type { Locator, Page } from "@playwright/test";
import { expect, openHeader, test } from "./portal-test";
import { capturePortalScreenshot } from "./visual-review";
import { LANGUAGE_TAG_BY_ROUTE_LOCALE, SUPPORTED_ROUTE_LOCALES } from "../src/generated/locales";
import de from "../src/messages/de.json";
import es from "../src/messages/es.json";
import fr from "../src/messages/fr.json";
import it from "../src/messages/it.json";
import pt from "../src/messages/pt.json";
import ru from "../src/messages/ru.json";
import en from "../src/messages/en.json";
import { proposalQuota, simulatedProduct } from "../tests/fixtures/catalog";
import { purchaseUser } from "../tests/fixtures/purchase";

const workshops = {
  freelancer: ["brief_decoder", "proposal_ai", "client_update_writer", "acceptance_builder"],
  ai: ["document_summary", "prompt_optimizer"]
} as const;

async function fontsReady(page: Page) {
  await page.evaluate(async () => { await document.fonts.ready; });
}

async function expectCardPosition(card: Locator) {
  await expect.poll(() => card.evaluate((node) => {
    const margin = parseFloat(getComputedStyle(node).scrollMarginTop);
    return Math.abs(node.getBoundingClientRect().top - margin);
  })).toBeLessThanOrEqual(1);
}

for (const workshop of ["freelancer", "ai"] as const) {
  const ids = workshops[workshop];
  const path = `/workshops/${workshop}`;

  for (const locale of ["ru", "en"] as const) {
    test(`${locale}${path} supports repeated selection without navigating or filtering`, async ({ page }, testInfo) => {
      const mobile = testInfo.project.use.isMobile;
      const reduced = locale === "en";
      const messages = locale === "ru" ? ru : en;
      const reads: string[] = [];
      page.on("request", (request) => {
        const url = new URL(request.url());
        if (url.pathname.startsWith("/api/")) reads.push(url.pathname);
      });
      await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
      await page.emulateMedia({ reducedMotion: reduced ? "reduce" : "no-preference" });
      const response = await page.goto(`/${locale}${path}`);
      expect(response?.status()).toBe(200);
      const main = page.getByRole("main");
      const tasks = main.getByRole("navigation", { name: messages.Workshop.question }).getByRole("button");
      const cards = main.getByRole("article");
      const notice = page.locator(".cookie-banner");
      await expect(notice).toBeVisible();
      await expect(tasks).toHaveCount(ids.length);
      await expect(cards).toHaveCount(ids.length);
      for (const card of await cards.all()) {
        await expect(card.getByRole("figure", { name: messages.Catalog.example })).toHaveCount(1);
      }
      const [exampleId, fields] = workshop === "freelancer"
        ? ["brief_decoder", [messages.Catalog.products.briefDecoder.goalValue, messages.Catalog.products.briefDecoder.deadlineValue]]
        : ["prompt_optimizer", [messages.Catalog.products.promptOptimizer.task, messages.Catalog.products.promptOptimizer.format]];
      const example = main.locator(`article#${exampleId}`).getByRole("figure", { name: messages.Catalog.example });
      const snapshot = await example.ariaSnapshot();
      for (const field of fields) expect(snapshot).toContain(field);
      await fontsReady(page);
      const box = await notice.boundingBox();
      expect(box!.y + box!.height).toBeLessThanOrEqual((await main.boundingBox())!.y);
      await notice.getByRole("button").click();
      await expect(notice).toHaveCount(0);
      await fontsReady(page);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      if (mobile) {
        expect(await page.evaluate(() => scrollY)).toBe(0);
        await expect(cards.first()).toBeInViewport({ ratio: 1 });
        await expect(cards.first().getByRole("link")).toBeInViewport({ ratio: 1 });
      }
      const { violations } = await new AxeBuilder({ page }).analyze();
      expect(violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
      await capturePortalScreenshot(page, testInfo, workshop);

      const url = page.url();
      const history = await page.evaluate(() => window.history.length);
      const order = [...ids.keys(), ids.length - 1];
      for (const index of order) {
        const id = ids[index];
        const task = tasks.nth(index);
        const card = main.locator(`article#${id}`);
        await page.evaluate(() => window.scrollTo(0, 0));
        if (mobile) await task.tap();
        else await task.press(index % 2 ? "Space" : "Enter");
        await expect(card).toBeFocused();
        await expect(main.locator("article[data-highlighted]")).toHaveAttribute("id", id);
        await expect(card).toHaveCSS("outline-style", "solid");
        if (reduced) await expect(card).toHaveCSS("animation-name", "none");
        await expectCardPosition(card);
        const header = await page.getByRole("banner").boundingBox();
        const outlineTop = await card.evaluate((node) => {
          const style = getComputedStyle(node);
          return node.getBoundingClientRect().top - parseFloat(style.outlineWidth) - parseFloat(style.outlineOffset);
        });
        expect(outlineTop).toBeGreaterThan(header!.y + header!.height);
        await expect(card.getByRole("heading")).toBeInViewport({ ratio: 1 });
        await page.keyboard.press("Tab");
        await expect(card.getByRole("link")).toBeFocused();
        await expect(cards).toHaveCount(ids.length);
        await expect(page).toHaveURL(url);
        expect(await page.evaluate(() => window.history.length)).toBe(history);
      }
      expect(reads).toEqual([]);
    });
  }

  test(`${path} preserves the workshop and metadata across all locales`, async ({ page }) => {
    const origin = process.env.APP_PUBLIC_BASE_URL;
    await page.goto(`/ru${path}`);
    await page.locator(".cookie-banner button").click();
    for (const locale of SUPPORTED_ROUTE_LOCALES) {
      const header = await openHeader(page);
      await header.locator(".locale-switcher-summary").click();
      const destination = `/${locale}${path}`;
      await header.locator(`.locale-switcher-link[href="${destination}"]`).click();
      await expect(page).toHaveURL(new URL(destination, origin).href);
      await expect(page.locator("html")).toHaveAttribute("lang", LANGUAGE_TAG_BY_ROUTE_LOCALE[locale]);
      const { Catalog } = { de, en, es, fr, it, pt, ru }[locale];
      await expect(page).toHaveTitle(Catalog.workshops[workshop]);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(Catalog.workshops[workshop]);
      await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", page.url());
      const alternates = page.locator('link[rel="alternate"][hreflang]');
      await expect(alternates).toHaveCount(SUPPORTED_ROUTE_LOCALES.length);
      for (const alternate of SUPPORTED_ROUTE_LOCALES) {
        const tag = LANGUAGE_TAG_BY_ROUTE_LOCALE[alternate];
        await expect(page.locator(`link[rel="alternate"][hreflang="${tag}"]`))
          .toHaveAttribute("href", new URL(`/${alternate}${path}`, origin).href);
      }
    }
  });
}

async function expectWorkshopStart(page: Page, path: string) {
  await expect(page).toHaveURL(new URL(path, process.env.APP_PUBLIC_BASE_URL).href);
  await fontsReady(page);
  await expect(page.getByRole("heading", { level: 1 })).toBeInViewport({ ratio: 1 });
  await expect(page.locator("article[data-highlighted]")).toHaveCount(0);
  await expect(page.locator(".menu-toggle")).toHaveAttribute("aria-expanded", "false");
  // Check after the scroll reset and the browser's next paint.
  await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
}

async function expectFocusBelowHeader(page: Page) {
  await expect.poll(() => page.evaluate(() => {
    const focused = document.activeElement!;
    const rect = focused.getBoundingClientRect();
    const style = getComputedStyle(focused);
    const outline = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
    return rect.top - outline > document.querySelector("header")!.getBoundingClientRect().bottom &&
      rect.top < innerHeight && style.outlineStyle !== "none";
  })).toBe(true);
}

test("a visible task below the open mobile menu dismisses it before scrolling", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/ru/workshops/freelancer");
  await page.locator(".cookie-banner button").click();
  await fontsReady(page);
  const header = await openHeader(page);
  const task = page.getByRole("button", { name: ru.Workshop.tasks.acceptanceBuilder });
  await expect(task).toBeInViewport({ ratio: 1 });
  if (testInfo.project.use.isMobile) await task.tap();
  else await task.click();
  const card = page.locator("article#acceptance_builder");
  await expect(card).toBeFocused();
  await expect(header.locator(".menu-toggle")).toHaveAttribute("aria-expanded", "false");
  await expectCardPosition(card);
  await expectFocusBelowHeader(page);
  await page.keyboard.press("Tab");
  await expect(card.getByRole("link")).toBeFocused();
});

test("switching workshops during task scrolling starts at the top", async ({ page }, testInfo) => {
  const mobile = testInfo.project.use.isMobile;
  await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/ru/workshops/freelancer");
  await page.locator(".cookie-banner button").click();
  await fontsReady(page);
  await page.locator(".task-button").last().click();
  await page.waitForFunction(() => window.scrollY > 0);
  const header = await openHeader(page);
  const path = "/ru/workshops/ai";
  const link = header.locator(`.site-nav a[href="${path}"]`);
  if (mobile) await link.tap();
  else await link.click();
  await expect(page.locator("article#document_summary")).toBeVisible();
  await expectWorkshopStart(page, path);
});

test("reverse tabbing from cards keeps tasks and Open links below the sticky header", async ({ page }, testInfo) => {
  const mobile = testInfo.project.use.isMobile;
  await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/ru/workshops/freelancer");
  await page.locator(".cookie-banner button").click();
  await fontsReady(page);
  const tasks = page.locator(".task-button");
  const cards = page.getByRole("article");
  await tasks.first().press("Enter");
  await expect(cards.first()).toBeFocused();
  await expectCardPosition(cards.first());
  await page.keyboard.press("Shift+Tab");
  await expect(tasks.last()).toBeFocused();
  await expectFocusBelowHeader(page);

  const nextRow = mobile ? 1 : 2;
  await tasks.nth(nextRow).press("Enter");
  await expect(cards.nth(nextRow)).toBeFocused();
  await expectCardPosition(cards.nth(nextRow));
  await page.keyboard.press("Shift+Tab");
  await expect(cards.nth(nextRow - 1).getByRole("link")).toBeFocused();
  await expectFocusBelowHeader(page);
});

for (const source of ["/en", "/en/products"]) {
  test(`all six workshop links and filtered entry from ${source} start at the top`, async ({ page }) => {
    await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
    await page.goto(source);
    await page.locator(".cookie-banner button").click();
    await fontsReady(page);
    // A nearly visible page start can make the router retain the previous scroll position.
    await page.evaluate(() => window.scrollTo(0, 5));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(5);
    const main = page.getByRole("main");
    for (const slug of ["freelancer", "ai"] as const) {
      const path = `/en/workshops/${slug}`;
      for (const id of workshops[slug]) {
        const item = main.getByRole("listitem").filter({ has: page.locator(`article#${id}`) });
        const label = item.getByRole("link", { name: en.Catalog.workshops[slug] });
        await expect(label).toHaveAttribute("href", path);
        await label.click();
        await expectWorkshopStart(page, path);
        await page.goto(source);
      }
    }
    await page.goto(`${source}?category=prompts#products`);
    await main.getByRole("searchbox").fill("Optimizer");
    await expect(main.getByRole("article")).toHaveAttribute("id", "prompt_optimizer");
    await main.getByRole("link", { name: en.Catalog.workshops.ai }).click();
    await expectWorkshopStart(page, "/en/workshops/ai");
    await expect(main.getByRole("article")).toHaveCount(2);
  });
}

test("entering a workshop preserves the catalog scroll position on Back", async ({ page }, testInfo) => {
  const mobile = testInfo.project.use.isMobile;
  await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  const source = "/en/products?category=analysis";
  const destination = "/en/workshops/freelancer";
  const release = Promise.withResolvers<void>();
  await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
  // Hold both prefetch and navigation responses so the source page stays mounted after activation.
  await page.route((url) => url.pathname === destination, async (route) => {
    await release.promise;
    await route.continue();
  });
  const main = page.getByRole("main");

  let beforeClick: number;
  try {
    await page.goto(source);
    await page.locator(".cookie-banner button").click();
    await fontsReady(page);
    const card = main.locator("article#acceptance_builder");
    await card.evaluate((node) => node.scrollIntoView({ block: "center" }));
    const link = main.getByRole("listitem").filter({ has: page.locator("article#acceptance_builder") })
      .getByRole("link", { name: en.Catalog.workshops.freelancer });
    await link.scrollIntoViewIfNeeded();
    beforeClick = await page.evaluate(() => window.scrollY);
    expect(beforeClick).toBeGreaterThan(0);
    if (mobile) await link.tap();
    else await link.click();
    await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    await expect(page).toHaveURL(new URL(source, process.env.APP_PUBLIC_BASE_URL).href);
    expect(await page.evaluate(() => window.scrollY)).toBe(beforeClick);
  } finally {
    release.resolve();
  }

  await expectWorkshopStart(page, destination);
  await page.goBack();
  await expect(page).toHaveURL(new URL(source, process.env.APP_PUBLIC_BASE_URL).href);
  await expect(main.getByRole("article")).toHaveCount(2);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(beforeClick);
});

for (const workshop of ["freelancer", "ai"] as const) {
  test(`header and footer enter and reset the ${workshop} workshop`, async ({ page }, testInfo) => {
    const mobile = testInfo.project.use.isMobile;
    await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
    const path = `/ru/workshops/${workshop}`;
    await page.goto("/ru/welcome");
    await page.locator(".cookie-banner button").click();
    const header = await openHeader(page);
    const current = header.locator(`.site-nav a[href="${path}"]`);
    const footer = page.getByRole("contentinfo").locator(`a[href="${path}"]`);
    await expect(header.locator(".site-nav [aria-current]")).toHaveCount(0);
    await current.click();
    await expectWorkshopStart(page, path);
    await openHeader(page);
    const beforeLinks = header.locator(mobile ? ".menu-toggle" : ".brand");
    await beforeLinks.focus();
    await page.mouse.move(0, 0);
    await expect(header.locator(".site-nav [aria-current=page]")).toHaveAttribute("href", path);
    await expect(current).not.toBeFocused();
    await expect(current).toHaveCSS("color", await header.locator(".brand").evaluate((el) => getComputedStyle(el).color));
    await expect(current).toHaveCSS("text-decoration-line", "underline");
    const other = header.locator(".site-nav a:not([aria-current])").first();
    await expect(other).toHaveCSS("text-decoration-line", "none");
    await expect(other).not.toHaveCSS("color", await current.evaluate((el) => getComputedStyle(el).color));
    await beforeLinks.press("Tab");
    if (workshop === "ai") await page.keyboard.press("Tab");
    await expect(current).toBeFocused();
    await expect(current).toHaveCSS("outline-style", "solid");
    if (mobile) await page.keyboard.press("Escape");

    for (const link of [current, footer]) {
      await page.locator(".task-button").last().click();
      await expect(page.locator("article[data-highlighted]")).toBeFocused();
      if (link === current) await openHeader(page);
      if (mobile) await link.tap();
      else await link.press("Enter");
      await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
      await expectWorkshopStart(page, path);
    }
    if (mobile) {
      await page.locator(".task-button").last().tap();
      await expect(page.locator("article[data-highlighted]")).toBeFocused();
      await footer.evaluate((link) => link.scrollIntoView({ block: "center", behavior: "instant" }));
      await openHeader(page);
      await footer.tap();
      await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
      await expectWorkshopStart(page, path);
    }

    await page.goto("/ru/welcome");
    await footer.click();
    await expectWorkshopStart(page, path);
  });
}

for (const signedIn of [false, true]) {
  test(`workshop and home descriptions agree without offers (signed in: ${signedIn})`, async ({ page }) => {
    const unexpected: string[] = [];
    if (signedIn) {
      await page.addInitScript(() => localStorage.setItem("anytoolai_session_token_v1", "workshop-session"));
    }
    await page.route("**/api/**", (route) => {
      const request = route.request();
      const { pathname, searchParams } = new URL(request.url());
      if (request.method() === "GET") {
        if (signedIn && pathname === "/api/auth/session") {
          return route.fulfill({ json: { authenticated: true, user: purchaseUser } });
        }
        // Existing signed-in details read a saved purchase even when there is no offer.
        if (signedIn && pathname === "/api/purchase-intents/current" &&
          new URL(page.url()).pathname === `/ru/products/${searchParams.get("product_id")}`) {
          return route.fulfill({ json: { purchase: null } });
        }
        if (pathname === "/api/catalog/products") return route.fulfill({ json: { products: [] } });
        const id = pathname.split("/").at(-1);
        if (id === "document_summary") {
          unexpected.push(pathname);
          return route.abort();
        }
        if (pathname.startsWith("/api/catalog/free-quota/")) {
          return route.fulfill({ json: { ...proposalQuota, product_id: id } });
        }
        if (pathname.startsWith("/api/catalog/products/")) {
          return route.fulfill({ json: {
            ...simulatedProduct, product_id: pathname.split("/").pop(),
            availability: "OFFER_INCOMPLETE", availability_reason: "lbx_not_configured", offer: null
          } });
        }
      }
      unexpected.push(`${request.method()} ${pathname}`);
      return route.abort();
    });
    const main = page.getByRole("main");
    const home = page.waitForResponse("**/api/catalog/products");
    await page.goto("/ru");
    expect((await home).ok()).toBe(true);
    await page.locator(".cookie-banner button").click();
    const destinations = await main.locator("article a").evaluateAll((links) => links.map((link) => link.getAttribute("href")));
    expect(destinations).toEqual(Object.values(workshops).flat().map((id) => `/ru/products/${id}`));
    for (const [workshop, ids] of Object.entries(workshops)) {
      const path = `/ru/workshops/${workshop}`;
      await page.goto(path);
      if (signedIn) {
        const header = await openHeader(page);
        await expect(header.getByRole("link", { name: purchaseUser.email })).toBeVisible();
        if (await header.locator(".menu-toggle").isVisible()) await page.keyboard.press("Escape");
      }
      for (const selector of ["article a", ".collection a"]) {
        const links = await main.locator(selector).evaluateAll((items) => items.map((link) => link.getAttribute("href")));
        expect(links).toEqual(ids.map((id) => `/ru/products/${id}`));
      }
      for (const id of signedIn ? ids.slice(-1) : ids) {
        const href = `/ru/products/${id}`;
        const detail = id === "document_summary" ? null : page.waitForResponse(`**/api/catalog/products/${id}`);
        await main.locator(`${signedIn ? ".collection" : "article"} a[href="${href}"]`).click();
        if (detail) expect((await detail).status()).toBe(200);
        else await expect(main.getByText(ru.ProductConditions.unavailable)).toBeVisible();
        await expect(page).toHaveURL(new URL(href, process.env.APP_PUBLIC_BASE_URL).href);
        await expect(main.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(main.locator(".details-hero").getByRole("figure")).toBeVisible();
        await expect(main.getByRole("region", { name: ru.ProductGuide.next }).getByRole("figure")).toBeVisible();
        await expect(main.getByText(ru.CatalogPreview.loading)).toHaveCount(0);
        await expect(main.getByRole("link", { name: ru.Catalog.backToCatalog })).toHaveAttribute("href", "/ru/products");
        await expect(main.getByRole("button", { name: ru.Purchase.buy })).toHaveCount(0);
        if (id !== ids.at(-1)) await page.goto(path);
      }
    }
    expect(unexpected).toEqual([]);
  });
}

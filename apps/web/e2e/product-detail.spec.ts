import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { cabinetUrl, expect, openHeader, test } from "./portal-test";
import { DISPLAY_NAME_BY_ROUTE_LOCALE, LANGUAGE_TAG_BY_ROUTE_LOCALE, SUPPORTED_ROUTE_LOCALES } from "../src/generated/locales";
import de from "../src/messages/de.json";
import en from "../src/messages/en.json";
import es from "../src/messages/es.json";
import fr from "../src/messages/fr.json";
import it from "../src/messages/it.json";
import pt from "../src/messages/pt.json";
import ru from "../src/messages/ru.json";
import { configuredProduct, proposalQuota } from "../tests/fixtures/catalog";

const catalogs = { de, en, es, fr, it, pt, ru };
const details = [
  ["brief_decoder", "briefDecoder", "proposal_ai", ["brief"]],
  ["proposal_ai", "proposalAi", "client_update_writer", ["proposal"]],
  ["client_update_writer", "clientUpdateWriter", "acceptance_builder", ["update", "reply", "advance"]],
  ["acceptance_builder", "acceptanceBuilder", "brief_decoder", ["draft", "check"]],
  ["document_summary", "documentSummary", "prompt_optimizer", ["summary"]],
  ["prompt_optimizer", "promptOptimizer", "document_summary", ["prompt"]]
] as const;
const stores = {
  document_summary: "https://chromewebstore.google.com/detail/document-summary/ecjphjfehkdpkbppifhaacdeepcaglbk",
  prompt_optimizer: "https://chromewebstore.google.com/detail/promptoptimizer-%E2%80%93-ai-prom/fbageijibmjblopdbgpdcpkojhnjjbpe"
};

async function isolate(page: Page) {
  const unexpected: string[] = [];
  await page.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
  await page.route("**/*", (route) => {
    const request = route.request();
    const { origin, pathname } = new URL(request.url());
    if (request.url() === cabinetUrl) return route.fallback();
    const local = origin === process.env.APP_PUBLIC_BASE_URL;
    if (local && !pathname.startsWith("/api/")) return route.fallback();
    const id = pathname.split("/").at(-1);
    if ((local || origin === process.env.PLAYWRIGHT_API_BASE_URL) && request.method() === "GET" && details.some(([product]) => product === id) && id !== "document_summary") {
      if (pathname === "/api/catalog/products/" + id) {
        return route.fulfill({ json: { ...configuredProduct, product_id: id } });
      }
      if (pathname === "/api/catalog/free-quota/" + id) {
        const quota = id === "prompt_optimizer"
          ? { source: "prompt_tune", state: "confirmed", quota: { unit: "improvement", limit_count: 23, scope: "installation", period: "monthly" } }
          : id === "client_update_writer" ? { source: "kernel", state: "no_policy", quota: null } : proposalQuota;
        return route.fulfill({ json: { ...quota, product_id: id, provenance: "CONFIGURED_SOURCE" } });
      }
    }
    unexpected.push(request.method() + " " + pathname);
    return route.abort();
  });
  return unexpected;
}

async function checkWidth(page: Page) {
  await page.evaluate(() => document.fonts.ready);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await page.locator("main :is(button, .btn-primary, .btn-secondary):visible").evaluateAll((nodes) =>
    nodes.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.textContent)
  )).toEqual([]);
}

for (const [index, locale] of SUPPORTED_ROUTE_LOCALES.entries()) {
  const messages = catalogs[locale];
  const copy = messages.ProductGuide;
  const destination = SUPPORTED_ROUTE_LOCALES[(index + 1) % SUPPORTED_ROUTE_LOCALES.length];
  const target = catalogs[destination];

  for (const [id, key, next, modes] of details) {
    test(`${locale}/${id} presents only the chosen examples and switches locale in place`, async ({ page }, info) => {
      const mobile = info.project.use.isMobile;
      const unexpected = await isolate(page);
      const product = messages.Catalog.products[key];
      await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
      const path = "/" + locale + "/products/" + id;
      await page.goto(path);
      const main = page.getByRole("main");
      await expect(page).toHaveTitle(product.name + " — " + product.tagline);
      await expect(page.locator('meta[name="description"]')).toHaveAttribute("content", product.description);
      await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", page.url());
      await expect(page.locator('link[rel="alternate"][hreflang]')).toHaveCount(SUPPORTED_ROUTE_LOCALES.length);
      await expect(main.getByRole("heading", { level: 1 })).toHaveText(product.name);
      await expect(main.locator("section > h2, section > .section-head > h2")).toHaveText([
        copy.labels.what, copy.how, messages.ProductConditions.title, copy.next
      ]);
      const store = id === "document_summary" || id === "prompt_optimizer" ? stores[id] : null;
      const workshop = store ? "ai" : "freelancer";
      await expect(main.getByRole("link", { name: messages.Catalog.workshops[workshop] }))
        .toHaveAttribute("href", "/" + locale + "/workshops/" + workshop);
      const conditions = main.getByRole("region", { name: messages.ProductConditions.title });
      await expect(conditions.getByRole("link", { name: messages.ProductConditions.draft })).toHaveAttribute("href", "/ru/privacy");
      await expect(conditions).toContainText(messages.ProductConditions.privacy);
      if (store) {
        const action = main.getByRole("link", { name: mobile ? copy.store : copy.install, exact: true });
        await expect(action).toHaveAttribute("href", store);
        await expect(action).toHaveAttribute("rel", "noopener noreferrer");
        await expect(main.getByText(copy.chrome)).toBeVisible();
      } else {
        await expect(main.getByRole("link", { name: copy.view })).toHaveAttribute("href", "#example");
      }
      await expect(main.locator('#purchase, a[href="#purchase"], .approved-offer-detail')).toHaveCount(0);
      await expect(conditions.locator('a[href*="/account"]')).toHaveCount(0);
      const actions = main.locator(".details-hero__actions");
      if (id === "document_summary") {
        await expect(conditions).toContainText(messages.ProductConditions.unavailable);
        await expect(main.locator('a[href*="/account"]')).toHaveCount(0);
      } else {
        await expect(actions.getByRole("link", { name: messages.ProductConditions.subscribe, exact: true }))
          .toHaveAttribute("href", "/" + locale + "/account?product=" + id + "#billing");
      }
      const related = main.getByRole("region", { name: copy.next });
      await expect(related.getByRole("article")).toHaveCount(1);
      await expect(related.getByRole("link")).toHaveAttribute("href", "/" + locale + "/products/" + next);
      await expect(main.getByRole("tab")).toHaveCount(modes.length > 1 ? modes.length : 0);
      for (const mode of modes) {
        const sample = copy.examples[mode];
        if ("label" in sample) await main.getByRole("tab", { name: sample.label }).click();
        await expect(main.locator(".example-result")).toHaveText(sample.result, { useInnerText: true });
        await expect(main.locator(".example-text").first()).toHaveText(sample.input);
        await checkWidth(page);
      }
      await expect(main).not.toContainText(/ProductGuide\.|ProductConditions\.|Catalog\.products\./);
      const header = await openHeader(page);
      await header.locator(".locale-switcher-summary").click();
      await header.getByRole("link", { name: DISPLAY_NAME_BY_ROUTE_LOCALE[destination], exact: true }).click();
      await expect(page).toHaveURL("/" + destination + "/products/" + id);
      await expect(page.locator("html")).toHaveAttribute("lang", LANGUAGE_TAG_BY_ROUTE_LOCALE[destination]);
      await expect(page.locator('link[rel="canonical"]')).toHaveAttribute("href", page.url());
      await expect(main.locator(".example-result")).toHaveText(target.ProductGuide.examples[modes[0]].result);
      await expect(main.getByRole("heading", { level: 1 })).toHaveText(target.Catalog.products[key].name);
      expect(unexpected).toEqual([]);
    });
  }
}

for (const [id, , next, modes] of details) {
  test(`${id} copies each exact result and leads to just one related product`, async ({ page }, info) => {
    const unexpected = await isolate(page);
    const mobile = info.project.use.isMobile;
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
    // The test browser never reads or overwrites the system clipboard.
    await page.addInitScript(() => {
      let buffer = "";
      Object.defineProperty(navigator, "clipboard", { value: {
        async writeText(value: string) { buffer = value; },
        async readText() { return buffer; }
      } });
    });
    await page.goto("/ru/products/" + id);
    const main = page.getByRole("main");
    const example = main.locator("#example");
    const hero = main.locator(".details-hero");
    if (id !== "prompt_optimizer" && id !== "document_summary") {
      const view = hero.getByRole("link", { name: ru.ProductGuide.view });
      if (mobile) await view.tap();
      else {
        await view.focus();
        await page.keyboard.press("Enter");
      }
      await expect(example).toBeFocused();
      await expect.poll(() => example.evaluate((el) => el.getBoundingClientRect().top)).toBeGreaterThanOrEqual(64);
    }
    for (const mode of modes) {
      const sample = ru.ProductGuide.examples[mode];
      if ("label" in sample) {
        const tab = example.getByRole("tab", { name: sample.label });
        if (mobile) await tab.tap();
        else if (mode === modes[0]) await tab.focus();
        else await page.keyboard.press("ArrowRight");
        await expect(tab).toHaveAttribute("aria-selected", "true");
        await expect(tab).toBeFocused();
        await expect(example.getByRole("tabpanel")).toHaveAccessibleName(sample.label);
        await expect(example.getByRole("status")).toBeEmpty();
      }
      const copy = example.getByRole("button", { name: ru.ProductGuide.labels.copy });
      if (mobile) await copy.tap();
      else {
        if (id === "prompt_optimizer" || id === "document_summary") await copy.focus();
        else await page.keyboard.press("Tab");
        await expect(copy).toBeFocused();
        await page.keyboard.press("Enter");
      }
      await expect(example.getByRole("status")).toHaveText(ru.ProductGuide.labels.copied);
      expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(sample.result);
      if (!mobile && modes.length > 1) await page.keyboard.press("Shift+Tab");
    }
    const audit = await new AxeBuilder({ page }).analyze();
    expect(audit.violations.filter(({ impact }) => impact === "critical" || impact === "serious")).toEqual([]);
    if (id !== "document_summary") {
      const actions = hero.locator(".details-hero__actions");
      const checkout = actions.getByRole("link", { name: ru.ProductConditions.subscribe });
      await actions.getByRole("link").first().focus();
      await page.keyboard.press("Tab");
      await expect(checkout).toBeFocused();
      await expect(checkout).toBeInViewport();
    }
    await main.getByRole("region", { name: ru.ProductGuide.next }).getByRole("link").click();
    await expect(page).toHaveURL("/ru/products/" + next);
    await expect(main.locator("#example").getByRole("status")).toBeEmpty();
    expect(unexpected).toEqual([]);
  });
}

test("manual copying stays available on denial and narrow screens", async ({ page }) => {
  const unexpected = await isolate(page);
  await page.setViewportSize({ width: 320, height: 640 });
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      value: { async writeText() { throw new DOMException("denied", "NotAllowedError"); } }
    });
  });
  await page.goto("/de/products/client_update_writer");
  const sample = page.locator("#example");
  await sample.getByRole("button").click();
  await expect(sample.getByRole("status")).toHaveText(de.ProductGuide.labels.manual);
  const selected = await sample.locator(".example-result").evaluate((node) => {
    window.getSelection()?.selectAllChildren(node);
    return window.getSelection()?.toString();
  });
  expect(selected).toBe(de.ProductGuide.examples.update.result);
  await checkWidth(page);
  await page.getByRole("tab").last().click();
  await expect(sample.getByRole("status")).toBeEmpty();
  await checkWidth(page);
  expect(unexpected).toEqual([]);
});

test("a filtered catalog entry returns through history and the workshop breadcrumb", async ({ page }) => {
  await isolate(page);
  await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
  const main = page.getByRole("main");
  await page.goto("/en/products?category=documents");
  const card = main.locator("article#document_summary");
  await card.getByRole("link").click();
  await expect(page).toHaveURL("/en/products/document_summary");
  await page.goBack();
  await expect(page).toHaveURL("/en/products?category=documents");
  await expect(card).toBeInViewport();
  await page.goForward();
  await expect(page).toHaveURL("/en/products/document_summary");
  await main.getByRole("link", { name: en.Catalog.workshops.ai }).click();
  await expect(page).toHaveURL("/en/workshops/ai");
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(0);
});

for (const locale of SUPPORTED_ROUTE_LOCALES) {
  test(`${locale} uses the same article and PDF story throughout discovery`, async ({ page }) => {
    const unexpected = await isolate(page);
    await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
    const { Catalog, Workshop, Welcome } = catalogs[locale];
    const summary = Catalog.products.documentSummary;
    const main = page.getByRole("main");
    for (const path of ["", "/products", "/workshops/ai", "/products/prompt_optimizer"]) {
      await page.goto("/" + locale + path);
      const card = main.locator("article#document_summary");
      await expect(card).toContainText(summary.description);
      await expect(card).toContainText(summary.example);
      await expect(card).toContainText(summary.update);
      await expect(card).toContainText(summary.decision);
      if (path === "/workshops/ai") {
        await expect(main).toContainText(Workshop.ai.documentSummary.step);
        await expect(main).toContainText(Workshop.tasks.documentSummary);
      }
    }
    await page.goto("/" + locale + "/welcome");
    await expect(main).toContainText(Welcome.ai);
    for (const line of [summary.description, Workshop.ai.documentSummary.step, Welcome.ai]) {
      expect(line).toContain("PDF");
      expect(line).not.toMatch(/\bTXT\b|\d/);
    }
    expect(unexpected).toEqual([]);
  });
}

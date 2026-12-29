import type { Page, TestInfo } from "@playwright/test";
import { isAbortedNextPrefetch } from "../tests/helpers/request-failures";
import { cabinetUrl, expect, test } from "./portal-test";
import { capturePortalScreenshot } from "./visual-review";

async function checkRenderedFonts(page: Page, testInfo: TestInfo, locale: "ru" | "en") {
  const status = await page.evaluate(async () => {
    const probes = document.createElement("div");
    probes.id = "portal-font-probes";
    for (const [id, text] of [["latin", "Portal"], ["cyrillic", "Портал"]]) {
      for (const role of ["body", "display"]) {
        const sample = document.createElement("div");
        sample.id = role + "-" + id;
        if (role === "display") sample.className = "hero-h1";
        sample.textContent = text;
        probes.append(sample);
      }
    }
    for (const weight of ["400", "500"]) {
      const mono = document.createElement("code");
      mono.id = "mono-" + weight;
      mono.style.fontWeight = weight;
      mono.textContent = "Portal 123";
      probes.append(mono);
    }
    const cyrillic = document.createElement("p");
    cyrillic.id = "basic-cyrillic";
    cyrillic.textContent = Array.from({ length: 96 }, (_, index) =>
      String.fromCodePoint(0x0400 + index)
    ).join("");
    probes.append(cyrillic);
    document.body.append(probes);
    await document.fonts.ready;
    return Array.from(document.fonts).find((face) =>
      face.family.replaceAll('"', "") === "Cabinet Grotesk"
    )?.status;
  });

  const expectedFonts = {
    "main h1": ["Noto Sans"],
    ".home-hero__note": locale === "ru" ? ["DM Sans", "Noto Sans"] : ["DM Sans"],
    "main p": locale === "ru" ? ["DM Sans", "Noto Sans"] : ["DM Sans"],
    ".brand": ["DM Sans"],
    "#display-latin": ["Noto Sans"],
    "#display-cyrillic": ["Noto Sans"],
    "#body-latin": ["DM Sans"],
    "#body-cyrillic": ["Noto Sans"],
    "#basic-cyrillic": ["Noto Sans"],
    "#mono-400": ["DM Mono"],
    "#mono-500": ["DM Mono Medium"]
  };
  const session = await page.context().newCDPSession(page);
  try {
    await session.send("DOM.enable");
    await session.send("CSS.enable");
    const { root } = await session.send("DOM.getDocument");
    for (const [selector, expected] of Object.entries(expectedFonts)) {
      const { nodeId } = await session.send("DOM.querySelector", { nodeId: root.nodeId, selector });
      expect(nodeId, selector).toBeGreaterThan(0);
      const { fonts } = await session.send("CSS.getPlatformFontsForNode", { nodeId });
      await testInfo.attach(`rendered-font-${selector}`, {
        body: JSON.stringify({ locale, selector, status, fonts }, null, 2),
        contentType: "application/json"
      });
      const families = fonts.map(({ familyName }) =>
        familyName === "DM Sans 9pt" ? "DM Sans" : familyName
      );
      expect(new Set(families), selector).toEqual(new Set(expected));
      for (const font of fonts) {
        expect(font.isCustomFont, selector).toBe(true);
        expect(font.glyphCount, selector).toBeGreaterThan(0);
      }
      if (selector === "#basic-cyrillic") {
        expect(fonts.reduce((sum, font) => sum + font.glyphCount, 0)).toBe(96);
      }
    }
  } finally {
    await page.locator("#portal-font-probes").evaluate((element) => element.remove());
    await session.detach();
  }
  return status;
}

for (const locale of ["ru", "en"] as const) {
  for (const fallback of [false, true]) {
    const source = fallback ? "noto-fallback" : "noto-display-double";
    test(`${locale} renders local Portal fonts with ${source}`, async ({ page }, testInfo) => {
      await page.setViewportSize(testInfo.project.use.isMobile
        ? { width: 390, height: 844 } : { width: 1280, height: 600 });
      // Keep the home page independent of optional catalog providers in CI.
      await page.route("**/api/catalog/products", (route) =>
        route.fulfill({ json: { products: [], completeness: "complete" } }));
      const unexpected: string[] = [];
      const failures: string[] = [];
      page.on("pageerror", (error) => unexpected.push(error.message));
      page.on("console", (message) => {
        if (message.type() !== "error") return;
        if (fallback && message.location().url === cabinetUrl &&
            message.text() === "Failed to load resource: net::ERR_FAILED") return;
        unexpected.push(message.text());
      });
      page.on("requestfailed", (request) => {
        if (isAbortedNextPrefetch(request, page.url())) return;
        const reason = request.failure()?.errorText ?? "";
        if (fallback && request.url() === cabinetUrl && request.resourceType() === "font") {
          failures.push(reason);
        } else {
          unexpected.push(`${request.url()} ${reason}`);
        }
      });
      // Page routes take precedence over the shared context's Noto double.
      if (fallback) await page.route(cabinetUrl, (route) => route.abort("failed"));
      const fontRequest = page.waitForRequest(cabinetUrl);
      const catalog = page.waitForResponse((response) =>
        new URL(response.url()).pathname === "/api/catalog/products" && response.request().method() === "GET");
      await page.goto(`/${locale}`);
      expect((await catalog).ok()).toBe(true);
      const request = await fontRequest;
      expect(request.resourceType()).toBe("font");
      const heading = page.locator("main h1");
      await expect(heading).toBeVisible();
      await expect(page.locator('link[rel="preload"][as="font"]')).toHaveCount(0);
      await page.locator(".cookie-banner button").click();
      // The double and fallback have the same family. Prove which actually loaded.
      expect(await checkRenderedFonts(page, testInfo, locale)).toBe(fallback ? "error" : "loaded");
      expect(failures).toEqual(fallback ? ["net::ERR_FAILED"] : []);
      if (!fallback) expect((await request.response())?.ok()).toBe(true);
      await expect(heading).toBeInViewport({ ratio: 1 });
      // Glyphs can extend beyond the tight display line box. Check the actual
      // text against its neighbours, including wrapped lines.
      const layout = await heading.evaluate((el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        const text = range.getBoundingClientRect();
        return {
          gapAbove: text.top - el.previousElementSibling!.getBoundingClientRect().bottom,
          gapBelow: el.nextElementSibling!.getBoundingClientRect().top - text.bottom,
          overflow: Math.max(el.scrollWidth - el.clientWidth,
            document.documentElement.scrollWidth - document.documentElement.clientWidth)
        };
      });
      expect(layout.gapAbove).toBeGreaterThanOrEqual(0);
      expect(layout.gapBelow).toBeGreaterThanOrEqual(0);
      expect(layout.overflow).toBe(0);
      await expect(heading).toHaveCSS("overflow", "visible");
      await capturePortalScreenshot(page, testInfo, "home", source);
      expect(unexpected).toEqual([]);
    });
  }
}

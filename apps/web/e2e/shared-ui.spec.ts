import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { runnerImport } from "vite";
import { expect, test } from "./portal-test";
import { capturePortalScreenshot } from "./visual-review";

test.use({ contextOptions: { reducedMotion: "reduce" } });

for (const locale of ["ru", "en"] as const) {
  test(`${locale} shared controls and compact cards`, async ({ page }, testInfo) => {
    // Playwright's TSX transform creates test descriptors, not React elements.
    // Compile the fixture and its real component imports with Vite's JSX runtime.
    const { module: { renderSharedUi } } = await runnerImport<typeof import("./shared-ui-fixture")>(
      path.join(__dirname, "shared-ui-fixture.tsx"), { esbuild: { jsx: "automatic" } }
    );
    const html = renderSharedUi(locale);
    const mobile = testInfo.project.use.isMobile;
    await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
    // Use an existing localized shell without catalog or account side effects.
    await page.goto(`/${locale}/pricing`);
    await page.locator(".cookie-banner button").click();
    await expect(page.locator(".cookie-banner")).toHaveCount(0);
    const main = page.getByRole("main");
    await main.evaluate((root, markup) => {
      root.innerHTML = markup;
      // Project the two DOM attributes changed by the mounted password toggle.
      // This static example has no handlers and never submits a form.
      const repeat = root.querySelectorAll(".password-control")[1];
      repeat.querySelector("input")!.type = "text";
      repeat.querySelector("button")!.setAttribute("aria-pressed", "true");
    }, html);
    await page.evaluate(async () => { await document.fonts.ready; });

    const cards = main.getByRole("article");
    await expect(cards).toHaveCount(2);
    const activeTab = main.getByRole("tab", { selected: true });
    await expect(activeTab).toHaveCSS("border", "1px solid rgb(165, 174, 214)");
    const selected = cards.first();
    await expect(selected).toHaveAttribute("data-highlighted", "true");
    await expect(selected).toHaveCSS("animation-name", "none");
    await expect(selected).toHaveCSS("transition-duration", "0s");
    await expect(cards.last().locator(".product-facts")).toHaveCount(0);
    for (const card of await cards.all()) {
      await expect(card.getByRole("heading")).toHaveCSS("font-size", "18px");
      await expect(card.locator(".product-card-preview")).toHaveCSS("height", mobile ? "80px" : "84px");
      const example = card.locator(".product-example");
      await expect(example).toBeVisible();
      const accessibleCard = await card.ariaSnapshot();
      for (const text of await example.locator(":scope > *").allTextContents()) {
        expect(accessibleCard).not.toContain(text);
      }
      await expect(card.locator("a, button")).toHaveCount(1);
      await expect(card.getByRole("link")).toHaveAttribute("href", `/${locale}/products/${await card.getAttribute("id")}`);
    }

    const [first, second] = await cards.evaluateAll((elements) =>
      elements.map((el) => {
        const { x, y, right, bottom } = el.getBoundingClientRect();
        const action = el.querySelector("a")!.getBoundingClientRect();
        return { x, y, right, bottom, actionBottom: action.bottom };
      })
    );
    if (mobile) {
      expect(second.x).toBeCloseTo(first.x);
      expect(second.y - first.bottom).toBeCloseTo(16);
    } else {
      expect(second.y).toBeCloseTo(first.y);
      expect(second.x - first.right).toBeCloseTo(16);
      expect(second.actionBottom).toBeCloseTo(first.actionBottom);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
    const smallTargets = await main.locator("button, input, a").evaluateAll((elements) =>
      elements.filter((el) => {
        const { width, height } = el.getBoundingClientRect();
        return width < 40 || height < 40;
      }).map((el) => el.outerHTML)
    );
    expect(smallTargets).toEqual([]);

    await capturePortalScreenshot(page, testInfo, "discovery", "local-ofl", main.getByRole("heading", { level: 1 }));
    const categories = main.getByRole("group").getByRole("button");
    await categories.nth(1).press("Tab");
    await expect(categories.last()).toBeFocused();
    // Static markup has no React focus handler. DiscoveryControls.test.tsx
    // verifies that the mounted filter requests this exact scroll operation.
    await categories.last().evaluate((el) => el.scrollIntoView({ block: "nearest", inline: "nearest" }));
    await expect(categories.last()).toBeInViewport({ ratio: 1 });
    await selected.focus();
    await selected.evaluate((el) => el.scrollIntoView({ block: "start" }));
    await expect(selected).toBeFocused();
    await expect(selected).toHaveCSS("outline-style", "solid");
    const clearance = await selected.evaluate((el) =>
      el.getBoundingClientRect().top - document.querySelector(".top-nav")!.getBoundingClientRect().bottom
    );
    expect(clearance).toBeGreaterThanOrEqual(6);
    await page.keyboard.press("Tab");
    const action = selected.getByRole("link");
    await expect(action).toBeFocused();
    await expect(action).toBeInViewport();
    await expect(action).toHaveCSS("outline", "rgb(165, 180, 252) solid 2px");
    await capturePortalScreenshot(page, testInfo, "cards-focus", "local-ofl", selected);
    await capturePortalScreenshot(page, testInfo, "form", "local-ofl", main.getByRole("tablist"));
    if (!mobile) {
      await capturePortalScreenshot(page, testInfo, "buttons", "local-ofl", main.locator(".form-panel .btn-primary").first());
    }

    // Axe cannot resolve gradients. All three channels increase on this
    // two-stop gradient, so black text has its lowest contrast at the start.
    const gradient = await action.evaluate((el) => {
      const style = getComputedStyle(el);
      return { background: style.backgroundImage, color: style.color };
    });
    expect(gradient.color).toBe("rgb(0, 0, 0)");
    const stops = Array.from(gradient.background.matchAll(/rgb\((\d+), (\d+), (\d+)\)/g),
      (match) => match.slice(1).map(Number));
    expect(stops).toHaveLength(2);
    const [red, green, blue] = stops[0].map((channel, i) => {
      expect(channel).toBeLessThanOrEqual(stops[1][i]);
      const value = channel / 255;
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
    });
    const contrast = (0.2126 * red + 0.7152 * green + 0.0722 * blue + 0.05) / 0.05;
    expect(contrast).toBeGreaterThanOrEqual(4.5);
    const { violations, incomplete } = await new AxeBuilder({ page }).include("main")
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    await testInfo.attach("layout-and-accessibility", {
      body: JSON.stringify({ first, second, clearance, contrast, violations, incomplete }, null, 2),
      contentType: "application/json"
    });
    expect(violations).toEqual([]);
  });
}

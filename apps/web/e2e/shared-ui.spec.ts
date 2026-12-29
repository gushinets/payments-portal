import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import type { Locator } from "@playwright/test";
import { runnerImport } from "vite";
import { expect, test } from "./portal-test";
import { capturePortalScreenshot } from "./visual-review";

test.use({ contextOptions: { reducedMotion: "reduce" } });

function headerClearance(target: Locator) {
  return target.evaluate((el) =>
    el.getBoundingClientRect().top - document.querySelector(".top-nav")!.getBoundingClientRect().bottom
  );
}

function luminance(rgb: number[]) {
  const [red, green, blue] = rgb.map((channel) => {
    const value = channel / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

async function usageContrast(label: Locator) {
  // The translucent chip crosses the bright lower-left stop of the fixed page gradient.
  await label.evaluate((el) => window.scrollBy(0, el.getBoundingClientRect().top - innerHeight * 0.84));
  const background = await label.screenshot({
    scale: "css", style: ".product-usage > span { color: transparent !important; }"
  });
  const { color, pixels } = await label.evaluate(async (el, png) => {
    const image = new Image();
    image.src = `data:image/png;base64,${png}`;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    const context = canvas.getContext("2d")!;
    context.drawImage(image, 0, 0);
    const pixels = Array.from(context.getImageData(0, 0, image.width, image.height).data);
    return { color: getComputedStyle(el).color, pixels };
  }, background.toString("base64"));
  const foreground = luminance(color.match(/\d+/g)!.map(Number));
  let brightest = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    brightest = Math.max(brightest, luminance(pixels.slice(i, i + 3)));
  }
  return (foreground + 0.05) / (brightest + 0.05);
}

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
    await expect(selected.locator(".product-facts")).toHaveCount(0);
    for (const card of await cards.all()) {
      await expect(card.getByRole("heading")).toHaveCSS("font-size", "18px");
      await expect(card.locator(".product-card__preview")).toHaveCSS("height", mobile ? "80px" : "84px");
      const example = card.locator(".product-card__example");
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

    // Native reverse tabbing can leave a focused link behind the sticky header.
    const action = selected.getByRole("link");
    await main.getByRole("navigation").getByRole("button").last().press("Tab");
    await expect(action).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(cards.last().getByRole("link")).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(action).toBeFocused();
    await expect(action).toBeInViewport({ ratio: 1 });
    await expect(action).toHaveCSS("outline-style", "solid");
    const actionClearance = await headerClearance(action);
    expect.soft(actionClearance).toBeGreaterThanOrEqual(4);
    await action.blur();
    const usageRatio = await usageContrast(cards.last().locator(".product-usage > span"));
    expect.soft(usageRatio).toBeGreaterThanOrEqual(4.5);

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
    const clearance = await headerClearance(selected);
    expect(clearance).toBeGreaterThanOrEqual(6);
    await page.keyboard.press("Tab");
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
    stops[0].forEach((channel, i) => expect(channel).toBeLessThanOrEqual(stops[1][i]));
    const contrast = (luminance(stops[0]) + 0.05) / 0.05;
    expect(contrast).toBeGreaterThanOrEqual(4.5);
    const { violations, incomplete } = await new AxeBuilder({ page }).include("main")
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    await testInfo.attach("layout-and-accessibility", {
      body: JSON.stringify({ first, second, clearance, actionClearance, usageRatio, contrast, violations, incomplete }, null, 2),
      contentType: "application/json"
    });
    expect(violations).toEqual([]);
  });
}

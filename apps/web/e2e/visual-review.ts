import type { Locator, Page, TestInfo } from "@playwright/test";

export async function capturePortalScreenshot(
  page: Page,
  testInfo: TestInfo,
  name: string,
  source: "noto-display-double" | "noto-fallback" | "local-ofl" = "noto-display-double",
  target?: Locator
) {
  const locale = await page.evaluate(async () => {
    await document.fonts.ready;
    return document.documentElement.lang;
  });
  // A full-page capture paints the fixed gradient only in the first viewport.
  if (target) {
    await target.evaluate((el) => {
      const header = document.querySelector(".top-nav")!.getBoundingClientRect();
      window.scrollBy(0, el.getBoundingClientRect().top - header.bottom - 16);
    });
  } else {
    await page.evaluate(() => window.scrollTo(0, 0));
  }
  const viewport = page.viewportSize();
  const label = `${name}-${locale}-${viewport?.width}x${viewport?.height}-${source}`;
  const path = testInfo.outputPath(`${label}.png`);
  await page.screenshot({ path, animations: "disabled", caret: "hide", scale: "css", fullPage: !target });
  await testInfo.attach(label, { path, contentType: "image/png" });
  await testInfo.attach(`${label}-review-context`, {
    body: JSON.stringify({
      route: new URL(page.url()).pathname,
      locale, viewport, source,
      reference: "DEV-1068 · 19 December 2026 · DEV-1039 UI Kit, home C, workshops and guest forms",
      review: "Check the fixed indigo gradient, layered surfaces, indigo and teal accents, type, borders and keyboard focus. Compare the shared controls separately from existing page layouts. Check aligned actions and readable examples at both widths."
    }, null, 2),
    contentType: "application/json"
  });
}

import path from "node:path";
import { test as base } from "@playwright/test";

export { expect } from "@playwright/test";

export const cabinetUrl =
  "https://cdn.fontshare.com/wf/54BYDK52GK4J6SPDN2E656FIZHUETKL3/ACYE4XDNEUAHIOQEOGPYPDVAVDI5P67Q/TZVUWRP4UW5PEJWBLXHG5VVGPODI2WLC.woff2";

// Cover every page in the context, including popups. This verifies the request
// path offline. Only a separate live run can establish Cabinet availability.
export const test = base.extend({
  context: async ({ context }, provideContext) => {
    await context.route(cabinetUrl, (route) =>
      route.fulfill({
        path: path.join(__dirname, "../src/app/fonts/NotoSans-400-800-latin.woff2"),
        contentType: "font/woff2",
        headers: { "Access-Control-Allow-Origin": "*" }
      })
    );
    await provideContext(context);
  }
});

export async function openHeader(page: import("@playwright/test").Page) {
  const banner = page.getByRole("banner");
  const toggle = banner.locator(".menu-toggle");
  if (await toggle.isVisible() && await toggle.getAttribute("aria-expanded") === "false") {
    await toggle.click();
    await base.expect(toggle).toHaveAttribute("aria-expanded", "true");
  }
  return banner;
}

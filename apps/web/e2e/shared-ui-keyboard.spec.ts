import path from "node:path";
import { build } from "vite";
import { expect, test } from "./portal-test";
import { capturePortalScreenshot } from "./visual-review";

// Static markup cannot exercise native focus changes during a React update.
let controls: string;
test.beforeAll(async () => {
  const result = await build({
    configFile: false,
    logLevel: "error",
    esbuild: { jsx: "automatic" },
    build: {
      write: false,
      rollupOptions: { input: path.join(__dirname, "shared-ui-keyboard.tsx"), output: { format: "iife" } }
    }
  });
  if (!("output" in result)) throw new Error("Expected one keyboard fixture bundle");
  controls = result.output[0].code;
});

test.beforeEach(async ({ page }, testInfo) => {
  await page.setViewportSize(testInfo.project.use.isMobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  await page.goto("/ru/pricing");
  await page.locator(".cookie-banner button").click();
  await page.addScriptTag({ content: controls });
});

test("forced colors distinguish category and tab selection after focus moves into the panel", async ({ page }, testInfo) => {
  await page.emulateMedia({ forcedColors: "active" });
  const main = page.getByRole("main");
  const categories = main.getByRole("group", { name: "Категории" });
  await categories.getByRole("button", { name: "Все" }).press("Tab");
  await page.keyboard.press("Space");
  const selected = categories.getByRole("button", { pressed: true });
  await expect(selected).toHaveAccessibleName("Документы");
  await expect(selected).toHaveCSS("outline-style", "solid");
  await page.keyboard.press("Tab");
  await page.keyboard.press("ArrowRight");
  const tab = main.getByRole("tab", { selected: true });
  await expect(tab).toHaveAccessibleName("Регистрация");
  await expect(tab).toHaveCSS("outline-style", "solid");
  await page.keyboard.press("Tab");
  await expect(main.getByLabel("Имя")).toBeFocused();
  await capturePortalScreenshot(page, testInfo, "forced-colors-selection", "local-ofl", categories);
  for (const active of [selected, tab]) {
    await expect(active).toHaveCSS("outline-style", "none");
    await expect.soft(active).toHaveCSS("border-bottom-width", "4px");
  }
  await expect(categories.getByRole("button", { pressed: false })).toHaveCSS("border-bottom-width", "1px");
  await expect(main.getByRole("tab", { selected: false })).toHaveCSS("border-bottom-width", "1px");
});

test("a failed submission can be retried with Enter without stealing focus from a field", async ({ page }) => {
  const main = page.getByRole("main");
  const submit = main.getByRole("button", { name: "Отправить" });
  const email = main.getByLabel("Email");
  let response = Promise.withResolvers<void>();
  let attempts = 0;
  await page.route("**/test-submit", async (route) => {
    attempts += 1;
    await response.promise;
    await route.fulfill({ status: 503 });
  });

  await email.press("Tab");
  await expect(submit).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(submit).toBeDisabled();
  await page.keyboard.press("Enter");
  response.resolve();
  await expect(main.getByRole("alert")).toBeVisible();
  await expect(submit).toBeFocused();
  await expect(submit).toHaveCSS("outline-style", "solid");
  expect(attempts).toBe(1);

  response = Promise.withResolvers<void>();
  await page.keyboard.press("Enter");
  await expect(submit).toBeDisabled();
  await email.press("Enter");
  response.resolve();
  await expect(submit).toBeEnabled();
  await expect(email).toBeFocused();
  expect(attempts).toBe(2);
});

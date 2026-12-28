import { expect, openHeader, test } from "./portal-test";
import AxeBuilder from "@axe-core/playwright";
import ru from "../src/messages/ru.json";
import de from "../src/messages/de.json";
import fr from "../src/messages/fr.json";
import pt from "../src/messages/pt.json";

const key = "anytoolai_session_token_v1";
const email = "verified-portal-account-long-address@example.com";
const widths = [390, 519, 520, 521, 540, 560, 640, 768, 859, 860, 861, 1099, 1100, 1101];
for (const [locale, messages] of [["ru", ru], ["de", de], ["fr", fr], ["pt", pt]] as const) {
  test(`${locale} signed-in and signed-out header bounds at every breakpoint`, async ({ page }, testInfo) => {
    await page.route("**/api/auth/session", (route) => route.fulfill({ json: { authenticated: true, user: { tenant_id: "anytoolai", region: "ru", user_id: "11111111-1111-4111-8111-111111111111", email, email_verified: true } } }));
    await page.addInitScript((storageKey) => localStorage.setItem(storageKey, "header-token"), key);
    await page.goto(`/${locale}/account`);
    await openHeader(page);
    await expect(page.getByRole("banner").getByText(email, { exact: true })).toBeVisible();
    await page.getByRole("button", { name: messages.CookieBanner.acceptAction, exact: true }).click();
    await page.evaluate(async () => { await document.fonts.ready; });
    for (const authenticated of [true, false]) {
      if (!authenticated) {
        await page.evaluate((storageKey) => { localStorage.removeItem(storageKey); window.dispatchEvent(new Event("anytoolai_session_changed")); }, key);
        await expect((await openHeader(page)).getByRole("button", { name: messages.Auth.header.signIn, exact: true })).toBeVisible();
      }
      for (const width of widths) {
        await page.setViewportSize({ width, height: 900 });
        const banner = await openHeader(page);
        await expect(banner.locator(".menu-toggle")).toBeVisible({ visible: width <= 1100 });
        await expect(banner.locator(".nav-account")).toBeVisible();
        await expect(banner.locator(".locale-switcher")).toBeVisible();
        const bounds = await page.getByRole("banner").evaluate((header) => {
          const rect = (selector: string) => {
            const element = header.querySelector(selector)!; const box = element.getBoundingClientRect();
            return { left: box.left, right: box.right, top: box.top, bottom: box.bottom };
          };
          return { logo: rect(".brand"), actions: rect(".site-header__actions"), links: rect(".site-nav"), controls: [...header.querySelectorAll(".site-header__actions > *, .site-nav > *")].map((element) => { const box = element.getBoundingClientRect(); return { left: box.left, right: box.right, top: box.top, bottom: box.bottom }; }), overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth };
        });
        const overlaps = (a: typeof bounds.logo, b: typeof bounds.logo) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        expect(overlaps(bounds.logo, bounds.actions), `${locale}/${authenticated}/${width}: logo/actions`).toBe(false);
        expect(overlaps(bounds.logo, bounds.links), `${locale}/${authenticated}/${width}: logo/links`).toBe(false);
        expect(overlaps(bounds.actions, bounds.links), `${locale}/${authenticated}/${width}: actions/links`).toBe(false);
        for (const box of [bounds.logo, ...bounds.controls]) { expect(box.left).toBeGreaterThanOrEqual(0); expect(box.right).toBeLessThanOrEqual(width); }
        expect(bounds.overflow).toBeLessThanOrEqual(0);
        if (width <= 1100) {
          expect(bounds.actions.top).toBeGreaterThanOrEqual(bounds.links.bottom);
          const links = await banner.locator(".site-nav a").evaluateAll((items) =>
            items.map((item) => ({
              top: item.getBoundingClientRect().top, bottom: item.getBoundingClientRect().bottom,
              clipped: item.scrollWidth > item.clientWidth || item.scrollHeight > item.clientHeight
            }))
          );
          expect(links).toHaveLength(3);
          expect(links.every((link, i) => !link.clipped && (!i || link.top >= links[i - 1].bottom))).toBe(true);
        }
        if ([520, 521, 540, 861].includes(width)) await page.getByRole("banner").screenshot({ path: testInfo.outputPath(`${locale}-${authenticated ? "authenticated" : "signed-out"}-${width}.png`) });
      }
      if (authenticated) {
        await page.setViewportSize({ width: 521, height: 900 });
        await page.keyboard.press("Tab");
        await page.getByRole("banner").locator(".brand").focus();
        await expect(page.getByRole("banner").locator(".brand")).toBeFocused();
        expect(await page.getByRole("banner").locator(".brand").evaluate((element) => getComputedStyle(element).outlineStyle)).not.toBe("none");
        await page.keyboard.press("Tab");
        expect(await page.getByRole("banner").evaluate((header) => header.contains(document.activeElement))).toBe(true);
        await openHeader(page);
        const accessibility = await new AxeBuilder({ page }).include("header").analyze();
        expect(accessibility.violations.filter(({ impact }) => impact === "serious" || impact === "critical")).toEqual([]);
      }
    }
  });
}

test("landscape menu releases the focused search field when tabbing out", async ({ page }) => {
  await page.setViewportSize({ width: 844, height: 390 });
  await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
  await page.goto("/ru/products");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction }).click();
  const banner = await openHeader(page);
  await banner.locator("summary").press("Enter");
  await expect(banner.locator("details")).toHaveAttribute("open", "");
  await banner.getByRole("button", { name: ru.Auth.header.signIn }).press("Tab");
  const search = page.getByRole("searchbox");
  await expect(search).toBeFocused();
  await expect(banner.locator(".menu-toggle")).toHaveAttribute("aria-expanded", "false");
  await expect.poll(() => search.evaluate((field) => {
    const box = field.getBoundingClientRect();
    return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === field;
  })).toBe(true);
});

test("selecting the current language returns keyboard focus to the visible trigger", async ({ page }, testInfo) => {
  const mobile = testInfo.project.use.isMobile;
  await page.setViewportSize(mobile ? { width: 390, height: 844 } : { width: 1280, height: 600 });
  await page.goto("/ru/pricing?source=header");
  const consent = page.getByRole("button", { name: ru.CookieBanner.acceptAction });
  await consent.click();
  await expect(consent).toBeHidden();

  const banner = await openHeader(page);
  const switcher = banner.locator(".locale-switcher");
  const summary = switcher.locator("summary");
  const toggle = banner.getByRole("button", { name: ru.Navigation.openMenu });
  await summary.press("Enter");
  await page.keyboard.press("Tab");
  await expect(switcher.getByRole("link", { name: "Русский", exact: true })).toBeFocused();
  await page.keyboard.press("Enter");

  await expect(switcher).not.toHaveAttribute("open", "");
  await expect(mobile ? toggle : summary).toBeFocused();
  await expect(page).toHaveURL(/\/ru\/pricing\?source=header$/);

  await openHeader(page);
  await summary.press("Enter");
  await switcher.getByRole("link", { name: "English", exact: true }).press("Enter");
  await expect(page).toHaveURL(/\/en\/pricing\?source=header$/);
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
});

test("the mobile disclosure preserves dialog and keyboard focus through resize and Escape", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/ru/pricing");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction }).click();
  const banner = page.getByRole("banner");
  const toggle = banner.getByRole("button", { name: ru.Navigation.openMenu });
  await toggle.focus();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("main").getByRole("link").first()).toBeFocused();
  await toggle.press("Enter");
  const expanded = banner.getByRole("button", { name: ru.Navigation.closeMenu });
  await expect(expanded).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Tab");
  await expect(banner.getByRole("link", { name: ru.Catalog.workshops.freelancer })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(banner.getByRole("link", { name: ru.Catalog.workshops.ai })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(banner.getByRole("link", { name: ru.Navigation.blog })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await expect(banner.getByRole("link", { name: ru.Navigation.blog })).toHaveCount(0);
  await toggle.click();
  const login = banner.getByRole("button", { name: ru.Auth.header.signIn });
  await banner.locator("summary").click();
  await expect(banner.locator("details")).toHaveAttribute("open", "");
  await login.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Email").fill("resize@example.com");
  await page.setViewportSize({ width: 1101, height: 844 });
  await expect(dialog.getByLabel("Email")).toHaveValue("resize@example.com");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.keyboard.press("Escape");
  await expect(login).toBeFocused();
  await banner.getByRole("link", { name: "AnytoolAI" }).click();
  await expect(page).toHaveURL(/\/ru$/);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});

test("closing a desktop login after narrowing returns focus to the visible menu button", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 600 });
  await page.goto("/ru/pricing");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction }).click();
  const banner = page.getByRole("banner");
  await banner.getByRole("button", { name: ru.Auth.header.signIn }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(banner.getByRole("button", { name: ru.Navigation.openMenu })).toBeFocused();
});

test("desktop language list closes on Escape and when tabbing to search", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.route("**/api/catalog/products", (route) => route.fulfill({ json: { products: [] } }));
  await page.goto("/ru/products");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction }).click();
  const languages = page.locator("header details");
  const summary = languages.locator("summary");
  await summary.press("Enter");
  await page.keyboard.press("Tab");
  await expect(languages.getByRole("link").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(languages).not.toHaveAttribute("open", "");
  await expect(summary).toBeFocused();

  await summary.press("Enter");
  await languages.getByRole("link").last().press("Tab");
  await expect(page.getByRole("button", { name: ru.Auth.header.signIn })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("searchbox")).toBeFocused();
  await expect(languages).not.toHaveAttribute("open", "");
});

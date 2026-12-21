import { cabinetUrl, expect, test } from "./portal-test";

for (const locale of ["ru", "en"] as const) {
  test(`${locale} renders local Portal fonts with a Noto Sans display double`, async ({ page }, testInfo) => {
    const displayResponse = page.waitForResponse(cabinetUrl);
    await page.goto(`/${locale}`);
    await expect(page.locator("main h1")).toBeVisible();
    expect((await displayResponse).ok()).toBe(true);
    await expect(page.locator('link[rel="preload"][as="font"]')).toHaveCount(0);

    const displayStatus = await page.evaluate(async () => {
      const probes = document.createElement("div");
      probes.id = "portal-font-probes";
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
      // The test double and the fallback share a family. Check that the
      // browser actually accepted the supplied face before inspecting glyphs.
      return Array.from(document.fonts).find((face) =>
        face.family.replaceAll('"', "") === "Cabinet Grotesk"
      )?.status;
    });
    expect(displayStatus).toBe("loaded");

    const session = await page.context().newCDPSession(page);
    await session.send("DOM.enable");
    await session.send("CSS.enable");

    try {
      const { root } = await session.send("DOM.getDocument");
      const expectedFonts = {
        "main h1": ["Noto Sans"],
        "main h1 em": ["Noto Sans"],
        "main p": locale === "ru" ? ["DM Sans", "Noto Sans"] : ["DM Sans"],
        ".logo": ["DM Sans"],
        "#basic-cyrillic": ["Noto Sans"],
        "#mono-400": ["DM Mono"],
        "#mono-500": ["DM Mono Medium"]
      };
      for (const [selector, expected] of Object.entries(expectedFonts)) {
        const { nodeId } = await session.send("DOM.querySelector", {
          nodeId: root.nodeId,
          selector
        });
        expect(nodeId, selector).toBeGreaterThan(0);
        const { fonts } = await session.send("CSS.getPlatformFontsForNode", { nodeId });
        await testInfo.attach(`rendered-font-${selector}`, {
          body: JSON.stringify({ locale, selector, fonts }, null, 2),
          contentType: "application/json"
        });

        // Computed font-family alone would miss per-glyph system fallbacks.
        // Chromium sometimes reports the internal optical size of DM Sans.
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
  });
}

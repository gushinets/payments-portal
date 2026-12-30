import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import legalManifest from "@/generated/legal-manifest.json";
import {
  DISPLAY_NAME_BY_ROUTE_LOCALE,
  SUPPORTED_ROUTE_LOCALES
} from "@/generated/locales";
import enMessages from "@/messages/en.json";
import ruMessages from "@/messages/ru.json";
import {
  isLocaleSwitchingBlockedPathname,
  LocaleSwitcher
} from "@/shared/ui/LocaleSwitcher";
import { renderWithIntl } from "../setup/render-with-intl";

const sessionStorageKey = "anytoolai_session_token_v1";

describe("LocaleSwitcher", () => {
  it("preserves the stable pathname, query and session across seven locale destinations", async () => {
    const user = userEvent.setup();
    globalThis.__NEXT_INTL_PATHNAME__ = "/products";
    globalThis.__NEXT_SEARCH_PARAMS__ = "source=campaign&filter=active&category=prompts";
    window.localStorage.setItem(sessionStorageKey, "session-token");

    const { container } = renderWithIntl(<LocaleSwitcher locale="de" />, {
      locale: "ru",
      messages: { Navigation: ruMessages.Navigation }
    });
    const summary = container.querySelector("summary");
    expect(summary).not.toBeNull();
    await user.click(summary!);

    const navigation = screen.getByRole("navigation", {
      name: "Выбор языка"
    });
    const destinations = within(navigation).getAllByRole("link");
    expect(destinations).toHaveLength(SUPPORTED_ROUTE_LOCALES.length);

    for (const [index, locale] of (["ru", "en", "de", "fr", "es", "it", "pt"] as const).entries()) {
      expect(destinations[index]).toHaveTextContent(
        DISPLAY_NAME_BY_ROUTE_LOCALE[locale]
      );
      expect(destinations[index]).toHaveAttribute(
        "href",
        `/${locale}/products?source=campaign&filter=active&category=prompts`
      );
    }

    const frenchDestination = within(navigation).getByRole("link", {
      name: DISPLAY_NAME_BY_ROUTE_LOCALE.fr
    });
    frenchDestination.addEventListener("click", (event) =>
      event.preventDefault()
    );
    await user.click(frenchDestination);

    expect(window.localStorage.getItem(sessionStorageKey)).toBe(
      "session-token"
    );
  });

  it.each(["freelancer", "ai"])("keeps the %s workshop across all languages", async (workshop) => {
    globalThis.__NEXT_INTL_PATHNAME__ = `/workshops/${workshop}`;
    renderWithIntl(<LocaleSwitcher locale="en" />, { locale: "en", messages: enMessages });
    await userEvent.setup().click(screen.getByLabelText(enMessages.Navigation.localeSwitcher.summaryAriaLabel
      .replace("{language}", DISPLAY_NAME_BY_ROUTE_LOCALE.en)));
    for (const locale of SUPPORTED_ROUTE_LOCALES) {
      expect(screen.getByRole("link", { name: DISPLAY_NAME_BY_ROUTE_LOCALE[locale] }))
        .toHaveAttribute("href", `/${locale}/workshops/${workshop}`);
    }
  });

  it("localizes presentation without replacing generated language names", async () => {
    const user = userEvent.setup();
    const { container } = renderWithIntl(<LocaleSwitcher locale="de" />, {
      locale: "en",
      messages: { Navigation: enMessages.Navigation }
    });

    const summary = container.querySelector("summary");
    expect(summary).toHaveAccessibleName(
      `Choose language. Current language: ${DISPLAY_NAME_BY_ROUTE_LOCALE.de}`
    );
    await user.click(summary!);
    expect(
      screen.getByRole("navigation", { name: "Choose language" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: DISPLAY_NAME_BY_ROUTE_LOCALE.fr })
    ).toBeInTheDocument();
  });

  it("hides the language menu while the email token and checkout product are held in memory", () => {
    globalThis.__NEXT_INTL_PATHNAME__ = "/verify-email";
    const { container } = renderWithIntl(<LocaleSwitcher locale="ru" />, {
      locale: "ru",
      messages: { Navigation: ruMessages.Navigation }
    });

    expect(container).toBeEmptyDOMElement();
  });

  it("blocks switching on reset confirmation and every generated legal pathname", () => {
    expect(isLocaleSwitchingBlockedPathname("/reset-password")).toBe(true);

    for (const document of legalManifest.documents) {
      expect(
        isLocaleSwitchingBlockedPathname(
          document.urlPath.replace(`/${legalManifest.region}`, "")
        )
      ).toBe(true);
    }

    expect(isLocaleSwitchingBlockedPathname("/forgot-password")).toBe(false);
  });
});

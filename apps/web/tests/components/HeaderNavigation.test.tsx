import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SUPPORTED_ROUTE_LOCALES } from "@/generated/locales";
import deMessages from "@/messages/de.json";
import enMessages from "@/messages/en.json";
import esMessages from "@/messages/es.json";
import frMessages from "@/messages/fr.json";
import itMessages from "@/messages/it.json";
import ptMessages from "@/messages/pt.json";
import ruMessages from "@/messages/ru.json";
import { HeaderNavigation } from "@/shared/ui/HeaderNavigation";
import { renderWithIntl } from "../setup/render-with-intl";

const messageCatalogs = {
  de: deMessages,
  en: enMessages,
  es: esMessages,
  fr: frMessages,
  it: itMessages,
  pt: ptMessages,
  ru: ruMessages
};

describe("HeaderNavigation", () => {
  it.each(SUPPORTED_ROUTE_LOCALES)("links only to the fixed blog and discloses actions in %s", (locale) => {
    const { Navigation } = messageCatalogs[locale];
    renderWithIntl(<HeaderNavigation logo="AnytoolAI"><button>Account</button></HeaderNavigation>, {
      locale, messages: { Navigation }
    });
    expect(screen.getAllByRole("link")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "AnytoolAI" })).toHaveAttribute("href", `/${locale}`);
    expect(screen.getByRole("link", { name: Navigation.blog })).toHaveAttribute("href", "https://anytoolai.ru/ru/blog");
    const button = screen.getByRole("button", { name: Navigation.openMenu });
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    expect(button).toHaveAccessibleName(Navigation.closeMenu);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const account = screen.getByRole("button", { name: "Account" });
    expect(document.getElementById(button.getAttribute("aria-controls")!)).toContainElement(account);
    account.focus();
    fireEvent.keyDown(account, { key: "Escape" });
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute("aria-expanded", "false");
  });

  it("closes on link navigation without unmounting its controls", () => {
    renderWithIntl(<HeaderNavigation logo="Home"><button>Account</button></HeaderNavigation>, {
      locale: "en", messages: enMessages
    });
    const account = screen.getByRole("button", { name: "Account" });
    const toggle = screen.getByRole("button", { name: enMessages.Navigation.openMenu });
    fireEvent.click(toggle);
    const home = screen.getByRole("link", { name: "Home" });
    home.addEventListener("click", (event) => event.preventDefault(), { once: true });
    fireEvent.click(home);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(account).toBeInTheDocument();
  });
});

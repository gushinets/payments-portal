import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { getMessages } from "next-intl/server";
import { afterEach, expect, it, vi } from "vitest";

import { Workshop } from "@/features/catalog/Workshop";
import en from "@/messages/en.json";
import ru from "@/messages/ru.json";
import { renderWithIntl } from "../setup/render-with-intl";

// Vitest uses the browser provider. In the app the server provider supplies the route locale.
vi.mock("next-intl", async (original) => {
  const intl = await original<typeof import("next-intl")>();
  return {
    ...intl,
    NextIntlClientProvider: (props: ComponentProps<typeof intl.NextIntlClientProvider>) =>
      <intl.NextIntlClientProvider locale={globalThis.__NEXT_INTL_LOCALE__} {...props} />
  };
});
vi.mock("next-intl/server", () => ({ getMessages: vi.fn() }));
vi.mock("@/i18n/current-locale", () => ({}));
vi.mock("@/i18n/metadata", () => ({}));

afterEach(() => vi.unstubAllGlobals());

const workshops = {
  freelancer: [
    ["brief_decoder", "briefDecoder", "Разобрать бриф"],
    ["proposal_ai", "proposalAi", "Написать предложение"],
    ["client_update_writer", "clientUpdateWriter", "Написать клиенту"],
    ["acceptance_builder", "acceptanceBuilder", "Сдать работу"]
  ],
  ai: [
    ["document_summary", "documentSummary", "Сжать документ"],
    ["prompt_optimizer", "promptOptimizer", "Улучшить промпт"]
  ]
} as const;

async function mount(workshop: keyof typeof workshops, locale: "ru" | "en") {
  const messages = locale === "ru" ? ru : en;
  vi.mocked(getMessages).mockResolvedValue(messages);
  renderWithIntl(await Workshop({ workshop }), { locale, messages });
  return messages;
}

for (const workshop of ["freelancer", "ai"] as const) {
  it.each(["ru", "en"] as const)("renders the ordered " + workshop + " tasks, examples and workflow in %s", async (locale) => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const { Catalog, Discovery, Footer, Welcome, Workshop: copy } = await mount(workshop, locale);
    const collection = workshop === "ai" ? copy.ai : Welcome;
    const expected = workshops[workshop];
    const nav = screen.getByRole("navigation", { name: copy.question });
    const steps = screen.getByRole("region", { name: collection.collection });
    const cards = screen.getAllByRole("article");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(Catalog.workshops[workshop]);
    expect(screen.getByText(copy[workshop].lead)).toBeVisible();
    expect(screen.getByRole("heading", { name: Footer.catalog })).toBeVisible();
    expect(within(steps).getByText(collection.collectionLead)).toBeVisible();
    expect(within(nav).getAllByRole("button").map((button) => button.textContent)).toEqual(
      expected.map(([, key, label]) => locale === "ru" ? label : copy.tasks[key])
    );
    expect(cards.map((card) => card.id)).toEqual(expected.map(([id]) => id));
    const links = within(steps).getAllByRole("link");
    expect(links).toHaveLength(cards.length);
    expected.forEach(([id, key], index) => {
      const product = Catalog.products[key];
      const path = `/${locale}/products/${id}`;
      const card = within(cards[index]);
      expect(card.getByRole("heading")).toHaveTextContent(product.name);
      expect(card.getByText(product.tagline, { selector: ".product-card__subtitle" })).toBeVisible();
      expect(card.getByText(product.description)).toBeVisible();
      expect(card.getByRole("figure", { name: Catalog.example })).toHaveTextContent(product.example);
      expect(card.getByText(product.example, { selector: ".product-card__preview *" })).toBeVisible();
      expect(card.getByRole("link")).toHaveAccessibleName(Discovery.openTool.replace("{title}", product.name));
      expect(card.getByRole("link")).toHaveAttribute("href", path);
      expect(links[index]).toHaveTextContent(product.name);
      expect(links[index]).toHaveAttribute("href", path);
      const description = key === "documentSummary" || key === "promptOptimizer" ? copy.ai[key] : Welcome[key];
      expect(within(steps).getByText(description.step)).toBeVisible();
    });
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    expect(document.querySelector(".catalog-item__workshop, .product-facts, [data-highlighted]")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
}

it.each([true, false])("focuses and scrolls on every activation with reduced motion %s", async (reduced) => {
  vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: reduced })));
  const user = userEvent.setup();
  await mount("ai", "en");
  const [first, second] = screen.getAllByRole("button");
  const cards = screen.getAllByRole("article");
  const select = vi.spyOn(cards[0], "focus");
  const scroll = vi.spyOn(cards[0], "scrollIntoView");
  scroll.mockClear();
  for (const n of [1, 2]) {
    await user.click(first);
    expect(cards[0]).toHaveFocus();
    expect(select).toHaveBeenCalledWith({ preventScroll: true });
    await waitFor(() => expect(scroll).toHaveBeenCalledTimes(n));
    expect(scroll).toHaveBeenCalledWith({ behavior: reduced ? "auto" : "smooth", block: "start" });
  }
  expect(cards[0]).toHaveAttribute("data-highlighted");
  await user.click(second);
  expect(cards[1]).toHaveFocus();
  expect(cards[1]).toHaveAttribute("data-highlighted");
  expect(cards[0]).not.toHaveAttribute("data-highlighted");
  await user.tab();
  expect(within(cards[1]).getByRole("link")).toHaveFocus();
  expect(screen.getAllByRole("article")).toHaveLength(2);
  act(() => screen.getByRole("heading", { level: 1 }).focus());
  expect(cards[1]).not.toHaveAttribute("data-highlighted");
});

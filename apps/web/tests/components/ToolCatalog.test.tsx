import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ToolCatalog } from "@/features/catalog/ToolCatalog";
import en from "@/messages/en.json";
import ru from "@/messages/ru.json";
import { simulatedProduct } from "../fixtures/catalog";
import { renderWithIntl } from "../setup/render-with-intl";

const ids = ["brief_decoder", "proposal_ai", "client_update_writer", "acceptance_builder", "document_summary", "prompt_optimizer"];
const fetchMock = vi.fn<typeof fetch>();
const cards = () => screen.queryAllByRole("article").map((card) => card.id);
const search = (value: string) => fireEvent.change(screen.getByRole("searchbox"), { target: { value } });
const mount = () => renderWithIntl(<ToolCatalog />, { locale: "en", messages: en });

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

it.each([0, 1, 5, 6, 7])("retains six ordered cards with %i commercial products", async (size) => {
  const products = [...ids, "extra"].slice(0, size).map((product_id) => ({ ...simulatedProduct, product_id }));
  fetchMock.mockResolvedValueOnce(Response.json({ products, completeness: "complete" }));
  globalThis.__NEXT_SEARCH_PARAMS__ = "category=unknown";
  mount();
  expect(screen.getByText(en.CatalogPreview.loading)).toBeVisible();
  expect(cards()).toEqual(ids);
  await waitFor(() => expect(screen.queryByText(en.CatalogPreview.loading)).toBeNull());
  expect(cards()).toEqual(ids);
  const cardItems = screen.getAllByRole("listitem").filter((item) => within(item).queryByRole("article"));
  expect(cardItems).toHaveLength(6);
  expect(screen.queryByText(/RUB/)).toBeNull();
  expect(screen.queryByRole("progressbar")).toBeNull();
  expect(screen.getByRole("button", { name: /^All ?6$/ })).toHaveAttribute("aria-pressed", "true");
  for (const [index, card] of screen.getAllByRole("article").entries()) {
    const workshop = index < 4 ? "freelancer" : "ai";
    const label = within(card.closest("li")!).getByRole("link", { name: en.Catalog.workshops[workshop] });
    expect(label).toHaveAttribute("href", `/en/workshops/${workshop}`);
    expect(card).not.toContainElement(label);
    const title = within(card).getByRole("heading").textContent;
    expect(within(card).getByRole("link", { name: `Open ${title}` })).toHaveAttribute("href", `/en/products/${card.id}`);
  }
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it("exposes a localized result example for every card", async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ products: [], completeness: "complete" }));
  mount();
  await waitFor(() => expect(screen.queryByText(en.CatalogPreview.loading)).toBeNull());

  for (const { name, example } of Object.values(en.Catalog.products)) {
    const card = within(screen.getByRole("article", { name }));
    const sample = card.getByRole("figure", { name: en.Catalog.example });
    expect(sample).toHaveTextContent(example);
  }

  const { briefDecoder, acceptanceBuilder, promptOptimizer } = en.Catalog.products;
  for (const [name, result] of [
    [briefDecoder.name, [briefDecoder.goal, briefDecoder.goalValue, briefDecoder.deadline, briefDecoder.deadlineValue]],
    [acceptanceBuilder.name, [acceptanceBuilder.scope, acceptanceBuilder.scopeValue, acceptanceBuilder.requirements, acceptanceBuilder.requirementsValue]],
    [promptOptimizer.name, [promptOptimizer.task, promptOptimizer.format]]
  ] as const) {
    const card = within(screen.getByRole("article", { name }));
    const sample = card.getByRole("figure", { name: en.Catalog.example });
    for (const text of result) expect(sample).toHaveTextContent(text);
  }
});

it("shows the drafted reply as the compact Client Update Writer example", async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ products: [], completeness: "complete" }));
  mount();
  await waitFor(() => expect(screen.queryByText(en.CatalogPreview.loading)).toBeNull());

  const copy = en.Catalog.products.clientUpdateWriter;
  const card = screen.getByRole("article", { name: copy.name });
  const visualSample = within(card.querySelector<HTMLElement>(".product-card__preview")!);
  expect(visualSample.getByText(copy.example)).toBeVisible();
  expect(visualSample.queryByText(copy.incoming)).toBeNull();
});

it.each([[], [simulatedProduct]].map((products) => ({ products })))("keeps search and partial data independent", async ({ products }) => {
  fetchMock.mockResolvedValueOnce(Response.json({ products, completeness: "partial" }));
  globalThis.__NEXT_SEARCH_PARAMS__ = "category=client_texts";
  mount();
  expect(await screen.findByText(en.CatalogPreview.partial)).toHaveAttribute("role", "status");
  expect(cards()).toEqual(ids.slice(1, 3));
  search("  pRoPosaL ");
  expect(cards()).toEqual(["proposal_ai"]);
  expect(screen.getByRole("link", { name: en.Catalog.workshops.freelancer }))
    .toHaveAttribute("href", "/en/workshops/freelancer");
  search("Decoder");
  expect(cards()).toEqual([]);
  expect(screen.getByText(en.Discovery.empty)).toBeVisible();
  expect(screen.getByText(en.CatalogPreview.partial)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: en.Discovery.clear }));
  expect(cards()).toEqual(ids.slice(1, 3));
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it("updates the same search status when results disappear and return", async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ products: [], completeness: "complete" }));
  mount();
  await waitFor(() => expect(screen.queryByText(en.CatalogPreview.loading)).toBeNull());
  const status = screen.getByRole("status");
  const input = screen.getByRole("searchbox");
  input.focus();

  search("Proposal");
  expect(status).toHaveTextContent("Tools found — 1");
  search("no matching tool");
  expect(screen.getByRole("status")).toBe(status);
  expect(status).toHaveTextContent("Tools found — 0");
  expect(screen.getByRole("heading", { name: en.Discovery.empty })).toBeVisible();
  expect(input).toHaveFocus();

  fireEvent.click(screen.getByRole("button", { name: en.Discovery.clear }));
  expect(screen.getByRole("status")).toBe(status);
  expect(status).toHaveTextContent("Tools found — 6");
  expect(screen.queryByRole("heading", { name: en.Discovery.empty })).toBeNull();
  expect(input).toHaveFocus();
});

it("matches localized subtitles and descriptions, preserving the URL and query", async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ products: [] }));
  window.history.replaceState(null, "", "/ru?source=mail#products");
  renderWithIntl(<ToolCatalog />, { locale: "ru", messages: ru });
  await waitFor(() => expect(screen.queryByText(ru.CatalogPreview.loading)).toBeNull());
  search("Decoder Разбор");
  expect(cards()).toEqual(["brief_decoder"]);
  search("РАЗБОР БРИФА");
  expect(cards()).toEqual(["brief_decoder"]);
  search("недостающие данные");
  expect(cards()).toEqual(["brief_decoder"]);
  fireEvent.click(screen.getByRole("button", { name: /Разбор и проверка/ }));
  expect(location.search + location.hash).toBe("?source=mail&category=analysis#products");
  fireEvent.click(screen.getByRole("button", { name: /^Все ?6$/ }));
  expect(location.search + location.hash).toBe("?source=mail#products");
  expect(screen.getByRole("searchbox")).toHaveValue("недостающие данные");
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it("retries only on request and keeps filtering through an outage", async () => {
  fetchMock.mockRejectedValueOnce(new TypeError()).mockResolvedValueOnce(Response.json({ products: [] }));
  mount();
  const retry = await screen.findByRole("button", { name: en.CatalogPreview.retry });
  expect(cards()).toEqual(ids);
  search("prompt optimizer");
  expect(cards()).toEqual(["prompt_optimizer"]);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  fireEvent.click(retry);
  await waitFor(() => expect(screen.queryByText(en.CatalogPreview.loading)).toBeNull());
  expect(screen.queryByText(en.CatalogPreview.failed)).toBeNull();
  expect(cards()).toEqual(["prompt_optimizer"]);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ProductExamples } from "@/features/catalog/ProductExamples";
import { findTool, tools } from "@/features/catalog/presentation";
import ru from "@/messages/ru.json";

const { examples, labels } = ru.ProductGuide;
const writeText = vi.fn<(text: string) => Promise<void>>();

function panel(productId: string) {
  const tool = findTool(productId)!;
  return <ProductExamples key={tool.id} labels={labels} examples={tool.examples.map((id) => ({
    id, label: labels.what, ...examples[id]
  }))} />;
}

function copy() {
  fireEvent.click(screen.getByRole("button", { name: labels.copy }));
}

beforeEach(() => {
  vi.stubGlobal("isSecureContext", true);
  writeText.mockReset().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
});

afterEach(() => vi.unstubAllGlobals());

it("keeps all nine examples on the six products and each next card in its workshop", () => {
  expect(tools.flatMap((tool) => [...tool.examples])).toEqual(Object.keys(examples));
  for (const tool of tools) {
    expect(findTool(tool.next)?.workshop).toBe(tool.workshop);
    expect(tool.next).not.toBe(tool.id);
  }
});

for (const tool of tools) {
  it(`copies only the visible ${tool.id} result, preserving lists and paragraph breaks`, async () => {
    const { container } = render(panel(tool.id));
    expect(screen.queryAllByRole("tab")).toHaveLength(tool.examples.length === 1 ? 0 : tool.examples.length);
    for (const id of tool.examples) {
      const sample = examples[id];
      if ("label" in sample) fireEvent.click(screen.getByRole("tab", { name: sample.label }));
      expect(screen.getByRole("status")).toBeEmptyDOMElement();
      expect(container.querySelector(".example-result")?.textContent).toBe(sample.result);
      if ("note" in sample) expect(screen.getByText(sample.note)).toBeVisible();
      copy();
      expect(await screen.findByText(labels.copied)).toBeVisible();
      expect(writeText).toHaveBeenLastCalledWith(sample.result);
    }
    expect(writeText).toHaveBeenCalledTimes(tool.examples.length);
  });
}

it("connects the keyboard-selected tab to the only active panel", async () => {
  const user = userEvent.setup({ writeToClipboard: false });
  render(panel("client_update_writer"));
  await user.tab();
  for (const [key, index] of [["ArrowLeft", 2], ["Home", 0], ["ArrowRight", 1], ["End", 2]] as const) {
    await user.keyboard(`{${key}}`);
    const tab = screen.getAllByRole("tab")[index];
    expect(tab).toHaveFocus();
    expect(tab).toHaveAttribute("aria-selected", "true");
    const active = screen.getByRole("tabpanel");
    expect(active.id).toBe(tab.getAttribute("aria-controls"));
    expect(active).toHaveAttribute("aria-labelledby", tab.id);
    expect(within(active).getByRole("button", { name: labels.copy })).toBeVisible();
  }
});

it("waits for success and ignores a late write even after returning to the same tab", async () => {
  const pending = Promise.withResolvers<void>();
  writeText.mockReturnValueOnce(pending.promise);
  const { rerender } = render(panel("acceptance_builder"));
  copy();
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
  expect(screen.getByRole("button")).toBeDisabled();
  fireEvent.click(screen.getByRole("tab", { name: examples.check.label }));
  fireEvent.click(screen.getByRole("tab", { name: examples.draft.label }));
  await act(async () => pending.resolve());
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
  copy();
  expect(await screen.findByText(labels.copied)).toBeVisible();
  rerender(panel("prompt_optimizer"));
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
});

it.each(["denied", "absent", "insecure"])("leaves the result selectable when clipboard access is %s", async (reason) => {
  if (reason === "denied") writeText.mockRejectedValueOnce(new Error("denied"));
  if (reason === "absent") vi.stubGlobal("navigator", {});
  if (reason === "insecure") vi.stubGlobal("isSecureContext", false);
  const { container } = render(panel("prompt_optimizer"));
  copy();
  expect(await screen.findByText(labels.manual)).toBeVisible();
  expect(screen.queryByText(labels.copied)).toBeNull();
  expect(container.querySelector(".example-result")?.textContent).toBe(examples.prompt.result);
  expect(writeText).toHaveBeenCalledTimes(reason === "denied" ? 1 : 0);
});

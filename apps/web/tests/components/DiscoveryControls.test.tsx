import { FileSearch, Send } from "lucide-react";
import { useState } from "react";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Link } from "@/i18n/navigation";
import { CategoryFilter, ProductCard, ProductGrid, SearchField, TaskNavigation } from "@/shared/ui";
import { renderWithIntl } from "../setup/render-with-intl";

const tasks = [
  { id: "brief", label: "Разобрать бриф", accent: "--product-brief-decoder", icon: <FileSearch /> },
  { id: "proposal", label: "Подготовить предложение", accent: "--product-proposal-ai", icon: <Send /> }
] as const;

function Workshop() {
  const [target, setTarget] = useState("");
  return (
    <>
      <TaskNavigation
        label="Выберите задачу"
        tasks={tasks}
        onSelect={(id) => {
          setTarget(id);
          document.getElementById(id)?.focus();
        }}
      />
      <ProductGrid>
        {tasks.map(({ id, label, icon, accent }) => (
          <ProductCard
            key={id}
            id={id}
            title={label}
            icon={icon}
            accent={accent}
            description={id === "brief" ? "Анализ." : "Составьте подробное предложение по проекту для клиента."}
            previewLabel="Пример результата"
            preview="Описание задачи"
            highlighted={target === id}
            price={id === "brief" ? 0 : undefined}
            usage={id === "brief" ? 0 : undefined}
            usageFraction={id === "brief" ? 0 : undefined}
            action={<Link href={`/products/${id}`}>Открыть {label}</Link>}
          />
        ))}
      </ProductGrid>
    </>
  );
}

describe("ProductCard and TaskNavigation", () => {
  it("lets the parent transfer keyboard focus and move the highlight to a stable target", async () => {
    const user = userEvent.setup();
    renderWithIntl(<Workshop />, { locale: "ru", messages: {} });
    const nav = screen.getByRole("navigation", { name: "Выберите задачу" });
    const [first, second] = within(nav).getAllByRole("button");
    const brief = screen.getByRole("article", { name: tasks[0].label });
    const proposal = screen.getByRole("article", { name: tasks[1].label });
    await user.tab();
    expect(first).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(brief).toHaveFocus();
    expect(brief).toHaveAttribute("data-highlighted", "true");
    await user.tab({ shift: true });
    expect(second).toHaveFocus();
    await user.keyboard(" ");
    expect(proposal).toHaveFocus();
    expect(proposal).toHaveAttribute("data-highlighted", "true");
    expect(brief).not.toHaveAttribute("data-highlighted");
    await user.tab();
    expect(within(proposal).getByRole("link")).toHaveFocus();
  });

  it("renders one localized action, keeps zero values and omits missing facts", () => {
    renderWithIntl(<Workshop />, { locale: "pt", messages: {} });
    for (const { label, id } of tasks) {
      const card = screen.getByRole("article", { name: label });
      expect(card).toHaveAttribute("id", id);
      expect(card).toHaveAttribute("tabindex", "-1");
      expect(within(card).getByText("Описание задачи").closest("[inert]")).toBeInTheDocument();
      expect(card.querySelectorAll("a, button")).toHaveLength(1);
      const link = within(card).getByRole("link", { name: `Открыть ${label}` });
      expect(link).toHaveAttribute("href", `/pt/products/${id}`);
      expect(link).toHaveClass("ui-button", "btn-primary");
      expect(link.querySelector('svg[aria-hidden="true"]')).toBeInTheDocument();
    }
    const [brief, proposal] = screen.getAllByRole("article");
    expect(within(brief).getAllByText("0")).toHaveLength(2);
    expect(brief.querySelector("progress")).toHaveAttribute("value", "0");
    expect(proposal.querySelector(".product-facts")).toBeNull();
  });
});

describe("controlled discovery", () => {
  it("clears from the keyboard and returns focus to the search input", async () => {
    const user = userEvent.setup();
    function Search() {
      const [value, setValue] = useState("");
      return <SearchField value={value} onChange={setValue} label="Поиск" placeholder="Найти" clearLabel="Очистить" />;
    }
    renderWithIntl(<Search />, { locale: "ru", messages: {} });
    const input = screen.getByRole("searchbox", { name: "Поиск" });
    await user.type(input, "бриф");
    expect(input).toHaveValue("бриф");
    await user.tab();
    expect(screen.getByRole("button", { name: "Очистить" })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(input).toHaveValue("");
    expect(input).toHaveFocus();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("preserves focus and zero counts when the caller updates the active category", async () => {
    const user = userEvent.setup();
    function Filter() {
      const [value, setValue] = useState("all");
      return (
        <CategoryFilter
          label="Категории"
          value={value}
          onChange={setValue}
          categories={[{ id: "all", label: "Все" }, { id: "docs", label: "Документы", count: 0 }]}
        />
      );
    }
    renderWithIntl(<Filter />, { locale: "ru", messages: {} });
    const group = within(screen.getByRole("group", { name: "Категории" }));
    const all = group.getByRole("button", { name: "Все", pressed: true });
    const docs = group.getByRole("button", { name: /^Документы ?0$/, pressed: false });
    const reveal = vi.spyOn(docs, "scrollIntoView");
    await user.tab();
    await user.tab();
    expect(reveal).toHaveBeenCalledWith({ block: "nearest", inline: "nearest" });
    await user.keyboard(" ");
    expect(docs).toHaveFocus();
    expect(docs).toHaveAttribute("aria-pressed", "true");
    expect(all).toHaveAttribute("aria-pressed", "false");
  });
});

"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";
import { ProductGrid, TaskNavigation } from "@/shared/ui";
import { workshopHeadingId } from "@/shared/ui/navigation-links";
import { type WorkshopId, workshopTools } from "./presentation";
import { ToolCard, useLocalizedTools } from "./ToolCard";

export function WorkshopTools({ workshop, title, lead, heading }: {
  workshop: WorkshopId;
  title: string;
  lead: string;
  heading: string;
}) {
  const t = useTranslations("Workshop");
  const tools = useLocalizedTools(workshopTools(workshop));
  const [selected, setSelected] = useState<string | null>(null);

  function selectTask(id: string) {
    const card = document.getElementById(id);
    if (!card) return;
    setSelected(id);
    card.focus({ preventScroll: true });
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    // Focusing the card can collapse the mobile menu and move the grid.
    requestAnimationFrame(() => {
      if (document.activeElement === card) {
        card.scrollIntoView({ block: "start", behavior: reduced ? "auto" : "smooth" });
      }
    });
  }

  return (
    <>
      <section className="container showcase-intro">
        <h1 className="display" id={workshopHeadingId} tabIndex={-1} onFocus={() => setSelected(null)}>
          {title}
        </h1>
        <p className="showcase-intro__lead">{lead}</p>
        <TaskNavigation label={t("question")} onSelect={selectTask}
          tasks={tools.map(({ id, key, accent, Icon }) => ({
            id, label: t(`tasks.${key}`), accent, icon: <Icon />
          }))}
        />
      </section>
      <section className="container showcase-catalog" aria-labelledby="catalog-heading">
        <div className="showcase-catalog__head">
          <h2 id="catalog-heading">{heading}</h2>
        </div>
        <ProductGrid>
          {tools.map((tool) => (
            <ToolCard key={tool.id} tool={tool} highlighted={selected === tool.id} />
          ))}
        </ProductGrid>
      </section>
    </>
  );
}

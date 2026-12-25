"use client";

import { useSearchParams } from "next/navigation";
import { useTranslations } from "next-intl";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Link } from "@/i18n/navigation";
import { useIntlLocale } from "@/i18n/use-formatting-locale";
import { getCatalogProducts, type CatalogList } from "@/shared/api/catalog";
import { DiscoveryIcon, CategoryFilter, ProductCard, ProductGrid, SearchField } from "@/shared/ui";
import { ToolExample } from "./ToolExample";
import { BriefcaseIcon } from "./ToolIcons";
import { categories, tools } from "./presentation";

const Source = { Loading: "loading", Failed: "failed" } as const;
type SourceState = CatalogList["completeness"] | typeof Source[keyof typeof Source];

function CatalogStatus() {
  const t = useTranslations("CatalogPreview");
  const [state, setState] = useState<SourceState>(Source.Loading);
  // Share only this mount's request across Strict Mode effect replays.
  const request = useRef<Promise<CatalogList> | null>(null);
  useEffect(() => {
    if (state !== Source.Loading) return;
    let active = true;
    request.current ??= getCatalogProducts();
    request.current.then(
      ({ completeness }) => { if (active) setState(completeness); },
      () => { if (active) setState(Source.Failed); }
    );
    return () => { active = false; };
  }, [state]);

  if (state === "complete") return null;
  return (
    <div className="notice" role="status">
      {t(state)}
      {state === Source.Failed && (
        <button className="btn-secondary" type="button" onClick={() => {
          request.current = null;
          setState(Source.Loading);
        }}>{t("retry")}</button>
      )}
    </div>
  );
}

function changeCategory(id: string) {
  const url = new URL(window.location.href);
  if (id === "all") url.searchParams.delete("category");
  else url.searchParams.set("category", id);
  window.history.replaceState(null, "", url);
}

export function ToolCatalog() {
  const t = useTranslations("Discovery");
  const catalog = useTranslations("Catalog");
  const locale = useIntlLocale();
  const params = useSearchParams();
  const category = categories.find((id) => id === params.get("category")) ?? "all";
  const filters = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    // Reveal a restored category without moving focus or scrolling the whole page.
    const strip = filters.current;
    const active = strip?.querySelector('[aria-pressed="true"]');
    if (!strip || !active) return;
    const reveal = () => {
      const bounds = strip.getBoundingClientRect();
      const chip = active.getBoundingClientRect();
      if (chip.left < bounds.left) strip.scrollLeft += chip.left - bounds.left;
      else if (chip.right > bounds.right) strip.scrollLeft += chip.right - bounds.right;
    };
    reveal();
    window.addEventListener("resize", reveal);
    return () => window.removeEventListener("resize", reveal);
  }, [category]);
  const [query, setQuery] = useState("");
  const search = query.trim().toLocaleLowerCase(locale);
  const options = categories.map((id) => ({
    id, label: t(`categories.${id}`),
    count: tools.filter((tool) => id === "all" || tool.category === id).length
  }));
  const results = tools.map((tool) => ({
    ...tool,
    title: catalog(`products.${tool.key}.name`),
    subtitle: catalog(`products.${tool.key}.tagline`),
    description: catalog(`products.${tool.key}.description`)
  })).filter((tool) =>
    (category === "all" || tool.category === category) &&
    [tool.title, tool.subtitle, tool.description].join(" ").toLocaleLowerCase(locale).includes(search)
  );

  return (
    <section id="products" className="container showcase-catalog catalog" aria-labelledby="catalog-heading">
      <div className="showcase-catalog__head">
        <h2 id="catalog-heading">{t("title")}</h2>
        <SearchField label={t("search")} placeholder={t("search")} clearLabel={t("clear")}
          value={query} onChange={setQuery} />
      </div>
      <div className="showcase-catalog__filters" ref={filters}>
        <CategoryFilter label={t("task")} categories={options} value={category} onChange={changeCategory} />
      </div>
      <p role="status" className="visually-hidden">{t("count", { count: results.length })}</p>
      <ProductGrid>
        {results.map(({ id, key, workshop, Icon, title, subtitle, description, accent }) => (
          <ProductCard key={id} id={id} title={title} subtitle={subtitle} description={description}
            workshop={<>
              {workshop === "freelancer" ? <BriefcaseIcon /> : <DiscoveryIcon name="spark" />}
              {catalog(`workshops.${workshop}`)}
            </>}
            accent={accent} icon={<Icon />} previewLabel={catalog("example")}
            accessiblePreview
            preview={<ToolExample tool={key} />}
            action={<Link href={`/products/${id}`} aria-label={t("openTool", { title })}>{t("open")}</Link>}
          />
        ))}
      </ProductGrid>
      {!results.length && (
        <div className="state">
          <span className="state__icon"><DiscoveryIcon name="search" /></span>
          <h3 className="state__title">{t("empty")}</h3>
          <p className="state__text">{t("emptyHint")}</p>
        </div>
      )}
      <CatalogStatus />
    </section>
  );
}

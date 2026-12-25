import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { CatalogPreview } from "@/features/catalog";
import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";

export async function generateMetadata(): Promise<Metadata> {
  return createLocalizedMetadata(await getCurrentRouteLocale(), "/products");
}

export default async function ProductsPage() {
  const t = await getTranslations("Catalog");

  return (
    <div className="discovery-page">
      <section className="container showcase-intro">
        <h1 className="display">{t("page.title")}</h1>
        <p className="showcase-intro__lead">{t("page.description")}</p>
      </section>
      <CatalogPreview />
    </div>
  );
}

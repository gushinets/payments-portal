import type { Metadata } from "next";
import { DiscoveryIcon } from "@/shared/ui";
import { getTranslations } from "next-intl/server";
import { CatalogPreview } from "@/features/catalog";
import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";

export async function generateMetadata(): Promise<Metadata> {
  return createLocalizedMetadata(await getCurrentRouteLocale(), "/");
}

export default async function HomePage() {
  const t = await getTranslations("Home");

  return (
    <div className="discovery-page home-main--catalog">
      <section className="container home-intro">
        <p className="home-hero__eyebrow">{t("eyebrow")}</p>
        <h1 className="display home-intro__title">{t("hero.heading")}</h1>
        <p className="home-hero__lead">{t("hero.description")}</p>
        <p className="home-hero__note"><DiscoveryIcon name="check" /><span>{t("hero.note")}</span></p>
      </section>
      <CatalogPreview />
    </div>
  );
}

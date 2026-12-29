import { NextIntlClientProvider } from "next-intl";
import { getMessages, getTranslations } from "next-intl/server";
import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";
import { workshopPaths } from "@/shared/ui/navigation-links";
import { type WorkshopId, workshopTools } from "./presentation";
import { ToolCollection } from "./ToolCollection";
import { WorkshopTools } from "./WorkshopTools";

export async function createWorkshopMetadata(workshop: WorkshopId) {
  const locale = await getCurrentRouteLocale();
  const t = await getTranslations({ locale, namespace: "Catalog.workshops" });
  return { ...await createLocalizedMetadata(locale, workshopPaths[workshop]), title: t(workshop) };
}

export async function Workshop({ workshop }: { workshop: WorkshopId }) {
  const { Catalog, Discovery, Workshop: copy, Footer } = await getMessages();
  const tools = workshopTools(workshop);
  const products = Object.fromEntries(tools.map(({ key }) => [key, Catalog.products[key]]));
  const tasks = Object.fromEntries(tools.map(({ key }) => [key, copy.tasks[key]]));
  return (
    <div className="discovery-page">
      <NextIntlClientProvider messages={{
        Catalog: { products, example: Catalog.example },
        Discovery: { open: Discovery.open, openTool: Discovery.openTool },
        Workshop: { question: copy.question, tasks }
      }}>
        <WorkshopTools workshop={workshop} title={Catalog.workshops[workshop]}
          lead={copy[workshop].lead} heading={Footer.catalog} />
      </NextIntlClientProvider>
      <ToolCollection workshop={workshop} />
    </div>
  );
}

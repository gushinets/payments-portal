import { useTranslations } from "next-intl";
import type { ReactNode } from "react";
import { Link } from "@/i18n/navigation";
import { ProductCard } from "@/shared/ui";
import type { tools } from "./presentation";
import { ToolExample } from "./ToolExample";

export function useLocalizedTools(items: ReadonlyArray<typeof tools[number]>) {
  const catalog = useTranslations("Catalog");
  return items.map((tool) => ({
    ...tool,
    title: catalog(`products.${tool.key}.name`),
    subtitle: catalog(`products.${tool.key}.tagline`),
    description: catalog(`products.${tool.key}.description`)
  }));
}

export function ToolCard({ tool, workshop, highlighted }: {
  tool: ReturnType<typeof useLocalizedTools>[number];
  workshop?: ReactNode;
  highlighted?: boolean;
}) {
  const t = useTranslations("Discovery");
  const catalog = useTranslations("Catalog");
  const { id, key, title, subtitle, description, accent, Icon } = tool;
  return (
    <ProductCard id={id} title={title} subtitle={subtitle} description={description}
      workshop={workshop} highlighted={highlighted}
      accent={accent} icon={<Icon />} previewLabel={catalog("example")}
      accessiblePreview
      preview={<ToolExample tool={key} />}
      action={<Link href={`/products/${id}`} aria-label={t("openTool", { title })}>{t("open")}</Link>}
    />
  );
}

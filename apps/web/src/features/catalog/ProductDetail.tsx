import { ArrowDown, ArrowLeft, ExternalLink } from "lucide-react";
import { NextIntlClientProvider } from "next-intl";
import { getMessages, getTranslations } from "next-intl/server";

import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";
import { Link } from "@/i18n/navigation";
import { accentStyle, ProductGrid } from "@/shared/ui";
import { WorkshopLink } from "@/shared/ui/WorkshopLink";
import { ToolCard, useLocalizedTools } from "./ToolCard";
import { ToolExample } from "./ToolExample";
import { findTool, type tools, workshopTools } from "./presentation";
import { ProductDetailContent } from "./ProductDetailContent";
import { ProductExamples } from "./ProductExamples";

type Tool = typeof tools[number];

export async function createProductMetadata(productId: string) {
  const locale = await getCurrentRouteLocale();
  const metadata = await createLocalizedMetadata(locale, `/products/${encodeURIComponent(productId)}`);
  const tool = findTool(productId);
  if (!tool) return metadata;
  const t = await getTranslations({ locale, namespace: "Catalog.products" });
  return {
    ...metadata,
    title: `${t(`${tool.key}.name`)} — ${t(`${tool.key}.tagline`)}`,
    description: t(`${tool.key}.description`)
  };
}

function NextStep({ tool, title }: { tool: Tool; title: string }) {
  const [next] = useLocalizedTools(workshopTools(tool.workshop).filter(({ id }) => id === tool.next));
  return (
    <section className="product-next" aria-labelledby="next-heading">
      <div className="section-head"><h2 id="next-heading">{title}</h2></div>
      <ProductGrid><ToolCard tool={next} /></ProductGrid>
    </section>
  );
}

export async function ProductDetail({ productId, redirectUnavailablePurchase }: {
  productId: string;
  redirectUnavailablePurchase?: boolean;
}) {
  const t = await getTranslations("Catalog");
  const preview = await getTranslations("CatalogPreview");
  const copy = await getTranslations("ProductGuide");
  const { ProductConditions, CatalogPreview } = await getMessages();
  const tool = findTool(productId);
  const store = tool && "store" in tool ? tool.store : null;
  const guide = tool && {
    heading: <>
      <nav className="breadcrumbs" aria-label={t("backToCatalog")}>
        <ol>
          <li><Link href="/products">{t("backToCatalog")}</Link></li>
          <li><WorkshopLink workshop={tool.workshop}>{t(`workshops.${tool.workshop}`)}</WorkshopLink></li>
        </ol>
      </nav>
      <div className="details-hero__title">
        <span className="product-icon product-icon--lg" aria-hidden="true"><tool.Icon /></span>
        <div>
          <h1>{t(`products.${tool.key}.name`)}</h1>
          <p className="muted">{t(`products.${tool.key}.tagline`)}</p>
        </div>
      </div>
      <p className="details-hero__lead">{t(`products.${tool.key}.description`)}</p>
    </>,
    primary: store ? (
      <a className="ui-button btn-primary" href={store} target="_blank" rel="noopener noreferrer">
        <span className="store-desktop">{copy("install")}</span>
        <span className="store-mobile">{copy("store")}</span>
        <ExternalLink size={18} aria-hidden="true" />
      </a>
    ) : (
      <a className="ui-button btn-primary" href="#example">{copy("view")}<ArrowDown size={18} aria-hidden="true" /></a>
    ),
    hint: store && <p className="store-hint">{copy("chrome")}</p>,
    preview: <ToolExample tool={tool.key} standalone />,
    instructions: (
      <section className="product-how" aria-labelledby="how-heading">
        <h2 id="how-heading">{copy("how")}</h2>
        <ol>{copy(`steps.${tool.key}`).split("\n").map((step) => <li key={step}>{step}</li>)}</ol>
      </section>
    )
  };

  return (
    <article className={tool ? "page-section product-detail known-tool" : "page-section compact product-detail"}
      style={tool ? accentStyle(tool.accent) : undefined}>
      <NextIntlClientProvider messages={{ ProductConditions, CatalogPreview }}>
        <ProductDetailContent key={productId} productId={productId} guide={guide}
          redirectUnavailablePurchase={redirectUnavailablePurchase}>
          {tool ? (
            <ProductExamples key={tool.id} labels={{
              what: copy("labels.what"), prepared: copy("labels.prepared"),
              input: copy("labels.input"), output: copy("labels.output"),
              copy: copy("labels.copy"), copied: copy("labels.copied"), manual: copy("labels.manual")
            }} examples={tool.examples.map((id) => ({
              id,
              label: tool.examples.length > 1 ? copy(`examples.${id}.label`) : copy("labels.what"),
              input: copy(`examples.${id}.input`),
              result: copy(`examples.${id}.result`),
              note: copy.has(`examples.${id}.note`) ? copy(`examples.${id}.note`) : undefined
            }))} />
          ) : <>
            <div className="product-path">
              <Link className="nav-link product-back-link" href="/products">
                <ArrowLeft size={15} aria-hidden="true" />{t("backToCatalog")}
              </Link>
            </div>
            <p className="product-eyebrow">{t("page.title")}</p>
            <h1 className="section-title product-detail-title">{preview("productTitle")}</h1>
            <p className="catalog-product-id">{productId}</p>
            <p className="hero-copy">{preview("fallback")}</p>
          </>}
        </ProductDetailContent>
      </NextIntlClientProvider>
      {tool && <NextStep tool={tool} title={copy("next")} />}
    </article>
  );
}

import { ArrowLeft } from "lucide-react";
import { NextIntlClientProvider } from "next-intl";
import { getMessages, getTranslations } from "next-intl/server";

import { Link } from "@/i18n/navigation";
import { accentStyle } from "@/shared/ui";
import { ToolExample } from "./ToolExample";
import { findTool } from "./presentation";
import { ProductDetailContent } from "./ProductDetailContent";

export async function ProductDetail({ productId, redirectUnavailablePurchase }: {
  productId: string;
  redirectUnavailablePurchase?: boolean;
}) {
  const t = await getTranslations("Catalog");
  const preview = await getTranslations("CatalogPreview");
  const messages = await getMessages();
  const tool = findTool(productId);
  return (
    <article className={tool ? "page-section product-detail known-tool" : "page-section compact product-detail"}>
      {tool ? (
        <section className="details-hero" style={accentStyle(tool.accent)}>
          <div className="details-hero__text">
            <nav className="breadcrumbs" aria-label={t("backToCatalog")}>
              <ol>
                <li><Link href="/products">{t("backToCatalog")}</Link></li>
                <li>{t(`workshops.${tool.workshop}`)}</li>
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
          </div>
          <ToolExample tool={tool.key} standalone />
        </section>
      ) : (
        <div className="product-path">
          <Link className="nav-link product-back-link" href="/products">
            <ArrowLeft size={15} aria-hidden="true" />{t("backToCatalog")}
          </Link>
        </div>
      )}
      <NextIntlClientProvider messages={{ Billing: messages.Billing, Purchase: messages.Purchase, CatalogPreview: messages.CatalogPreview }}>
        <ProductDetailContent key={productId} productId={productId} redirectUnavailablePurchase={redirectUnavailablePurchase}>
          {!tool && <>
            <p className="product-eyebrow">{t("page.title")}</p>
            <h1 className="section-title product-detail-title">{preview("productTitle")}</h1>
            <p className="catalog-product-id">{productId}</p>
            <p className="hero-copy">{preview("fallback")}</p>
          </>}
        </ProductDetailContent>
      </NextIntlClientProvider>
      {tool?.commercial !== false && <section className="product-readiness" aria-labelledby="product-readiness-title">
        <h2 id="product-readiness-title">{t("detail.readiness.title")}</h2>
        <dl className="product-readiness-grid">
          <div><dt>{t("detail.readiness.access.label")}</dt><dd>{t("detail.readiness.access.description")}</dd></div>
          <div><dt>{t("detail.readiness.usage.label")}</dt><dd>{t("detail.readiness.usage.description")}</dd></div>
        </dl>
      </section>}
    </article>
  );
}

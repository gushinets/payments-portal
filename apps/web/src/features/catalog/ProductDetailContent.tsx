"use client";

import { useEffect, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { useProductContinuation } from "@/features/billing";
import { Link, useRouter } from "@/i18n/navigation";
import { OfferDetail, useCatalogPreview } from "@/shared/catalog/CatalogPreviewClient";
import { checkoutHref } from "@/shared/config/checkout";
import { ProductConditions } from "./ProductConditions";
import { findTool } from "./presentation";

function UnavailablePurchaseRedirect({ productId }: { productId: string }) {
  const router = useRouter();
  useEffect(() => {
    router.replace(checkoutHref({ kind: "product", productId, notice: true }));
  }, [router, productId]);
  return null;
}

type DetailProps = {
  productId: string;
  redirectUnavailablePurchase?: boolean;
  children: ReactNode;
  guide?: {
    heading: ReactNode;
    primary: ReactNode;
    hint: ReactNode;
    preview: ReactNode;
    instructions: ReactNode;
  };
};

function Overview({ guide, children, conditions, purchaseControl }: Pick<DetailProps, "guide" | "children"> & {
  conditions: ReactNode;
  purchaseControl?: ReactNode;
}) {
  if (!guide) return <>{children}{conditions}{purchaseControl}</>;
  return <>
    <section className="details-hero">
      <div className="details-hero__text">
        {guide.heading}
        <div className="details-hero__actions">{guide.primary}{purchaseControl}</div>
        {guide.hint}
      </div>
      {guide.preview}
    </section>
    {children}
    <div className="details-grid">
      {guide.instructions}
      {conditions}
    </div>
  </>;
}

export function ProductDetailContent(props: DetailProps) {
  const tool = findTool(props.productId);
  return tool?.commercial === false
    ? <Overview {...props} conditions={<ProductConditions tool={tool} />} />
    : <CommercialDetail key={props.productId} {...props} />;
}

function CommercialDetail({ productId, redirectUnavailablePurchase, guide, children }: DetailProps) {
  const t = useTranslations("ProductConditions");
  const preview = useTranslations("CatalogPreview");
  const tool = findTool(productId);
  const catalog = useCatalogPreview(productId);
  const { state, retry } = useProductContinuation(productId);
  const product = catalog.visible.kind === "detail" && catalog.visible.available ? catalog.visible.product : null;
  const offer = product?.offer;
  const action = state.kind === "purchase"
    ? <Link className="ui-button btn-primary" href={checkoutHref(state)}>{t("continue")}</Link>
    : state.kind === "product" && offer
      ? <Link className="ui-button btn-primary" href={checkoutHref({ kind: "product", productId })}>
          {t(offer.one_time ? "buyPackage" : "subscribe")}
        </Link>
      : null;
  const offerStatus = tool && catalog.visible.kind === "detail"
    ? !product && <div role="status">
        {catalog.visible.product.kernel_provenance === "SIMULATED" && <span className="badge badge-demo">{preview("simulated")}</span>}
        <p>{preview("purchaseUnavailable")}</p>
      </div>
    : <OfferDetail productId={productId} {...catalog}
        notFoundFallback={redirectUnavailablePurchase ? <UnavailablePurchaseRedirect productId={productId} />
          : tool ? <p role="status">{preview("purchaseUnavailable")}</p> : undefined} />;
  const purchaseControl = <>
    {action}
    {state.kind === "loading" && <p role="status">{t("checking")}</p>}
    {state.kind === "failed" && <div role="status">
      <p>{t("unknown")}</p>
      <button type="button" className="btn-secondary" onClick={retry}>{t("retryPurchase")}</button>
    </div>}
  </>;
  return <Overview guide={guide} purchaseControl={purchaseControl} conditions={tool
    ? <ProductConditions tool={tool} product={product}>{offerStatus}</ProductConditions>
    : offerStatus}>
    {children}
  </Overview>;
}

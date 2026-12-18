"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import type { CatalogProductResponse, SessionUserResponse } from "@/generated/api-contracts/types.gen";
import { ProductBilling } from "@/features/billing";
import { Link } from "@/i18n/navigation";
import { useIntlLocale } from "@/i18n/use-formatting-locale";
import { getCatalogProduct, getCatalogProducts, type CatalogList } from "@/shared/api/catalog";
import { ApiError, apiErrorCode } from "@/shared/api/transport";
import { formatCatalogMoney } from "./format-money";

const PreviewKind = {
  Loading: "loading",
  List: "list",
  Detail: "detail",
  NotFound: "notFound",
  Failed: "failed"
} as const;

type ReadyPreview =
  | { kind: typeof PreviewKind.List; catalog: CatalogList }
  | { kind: typeof PreviewKind.Detail; product: CatalogProductResponse };

type PreviewState =
  | ReadyPreview
  | { kind: typeof PreviewKind.Loading | typeof PreviewKind.NotFound | typeof PreviewKind.Failed };

function OfferPreview({ product }: { product: CatalogProductResponse }) {
  const t = useTranslations("CatalogPreview");
  const intlLocale = useIntlLocale();
  const offer = product.offer;

  if (!offer) {
    const stateKey = {
      DETAILS_REQUIRED: "detailsRequired",
      UNMAPPED: "unmapped",
      OFFER_UNSUPPORTED: "unsupported",
      OFFER_INCOMPLETE: "incomplete",
      CURRENT_OFFER: "incomplete"
    } as const;
    return (
      <div className="approved-offer">
        {product.kernel_provenance === "SIMULATED" && <p className="badge badge-demo">{t("simulated")}</p>}
        <p className="card-copy">{t(stateKey[product.availability])}</p>
      </div>
    );
  }

  return (
    <div className="approved-offer">
      {product.kernel_provenance === "SIMULATED" && <p className="badge badge-demo">{t("simulated")}</p>}
      <p className="badge badge-demo">{t("unverified")}</p>
      <p className="card-copy">{t("previewNote")}</p>
      <dl className="approved-offer-terms">
        {offer.one_time ? <>
          <div>
            <dt>{t("oneTimePrice")}</dt>
            <dd>{formatCatalogMoney(offer.one_time.amount, offer.money.currency, intlLocale)}</dd>
          </div>
          <div>
            <dt>{t("quantity")}</dt>
            <dd>{offer.one_time.quantity.toLocaleString(intlLocale)} {offer.one_time.unit}</dd>
          </div>
          <div><dt>{t("terms")}</dt><dd>{t("oneTimeTerms")}</dd></div>
        </> : <>
        <div>
          <dt>{t("recurring")}</dt>
          <dd>{formatCatalogMoney(offer.money.recurring_amount, offer.money.currency, intlLocale)}</dd>
        </div>
        <div>
          <dt>{t("connection")}</dt>
          <dd>{formatCatalogMoney(offer.money.connection_amount, offer.money.currency, intlLocale)}</dd>
        </div>
        <div>
          <dt>{t("period")}</dt>
          <dd>
            <span>{t(`periodUnits.${offer.period.unit}`, { count: offer.period.length })}</span>
            <br />
            <span>{t(`periodAnchors.${offer.period.anchor}`)}</span>
          </dd>
        </div>
        <div>
          <dt>{t("quantity")}</dt>
          <dd>{offer.commercial_quantity}</dd>
        </div>
        <div>
          <dt>{t("terms")}</dt>
          <dd>{t(offer.prepaid ? "prepaid" : "paymentUnspecified")}</dd>
        </div>
        </>}
      </dl>
    </div>
  );
}

export function CatalogPreviewClient({
  productId,
  headingLevel = 2,
  accountStatuses,
  billingUser,
  onOfferAvailability,
  notFoundFallback
}: {
  productId?: string;
  headingLevel?: 2 | 3;
  billingUser?: SessionUserResponse;
  onOfferAvailability?: (available: boolean) => void;
  notFoundFallback?: ReactNode;
  accountStatuses?: {
    [slot in "access" | "usage"]: { label: string; description: string };
  };
}) {
  const t = useTranslations("CatalogPreview");
  const [state, setState] = useState<PreviewState>({ kind: PreviewKind.Loading });
  const [attempt, setAttempt] = useState(0);
  // Associate state with its requested ID so navigation never shows old terms.
  const [loadedId, setLoadedId] = useState(productId);

  useEffect(() => {
    let current = true;
    onOfferAvailability?.(false);
    const request = productId === undefined
      ? getCatalogProducts().then<ReadyPreview>((catalog) => ({ kind: PreviewKind.List, catalog }))
      : getCatalogProduct(productId).then<ReadyPreview>((product) => ({ kind: PreviewKind.Detail, product }));
    request.then(
      (result) => {
        if (current) {
          setLoadedId(productId);
          setState(result);
          if (result.kind === PreviewKind.Detail) {
            onOfferAvailability?.(result.product.availability === "CURRENT_OFFER");
          }
        }
      },
      (error: unknown) => {
        if (current) {
          setLoadedId(productId);
          setState({ kind: productId !== undefined && error instanceof ApiError &&
            error.status === 404 && apiErrorCode(error) === "catalog_product_not_found"
            ? PreviewKind.NotFound : PreviewKind.Failed });
        }
      }
    );
    return () => { current = false; };
  }, [productId, attempt, onOfferAvailability]);

  const ProductHeading = headingLevel === 2 ? "h2" : "h3";
  const visible: PreviewState = loadedId === productId ? state : { kind: PreviewKind.Loading };
  switch (visible.kind) {
    case PreviewKind.Loading:
      return <p role="status">{t("loading")}</p>;
    case PreviewKind.NotFound:
      return notFoundFallback ?? <p role="status">{t("notFound")}</p>;
    case PreviewKind.Failed:
      return (
        <div role="status">
          <p>{t("failed")}</p>
          <button className="btn-secondary" type="button" onClick={() => {
            setState({ kind: PreviewKind.Loading });
            setAttempt((value) => value + 1);
          }}>{t("retry")}</button>
        </div>
      );
    case PreviewKind.List:
    case PreviewKind.Detail: {
      const products = visible.kind === PreviewKind.List ? visible.catalog.products : [visible.product];
      const partial = visible.kind === PreviewKind.List && visible.catalog.completeness === "partial";
      if (!products.length && !partial) return <p role="status">{t("empty")}</p>;
      return (
        <>
          {partial && <p className="notice" role="status">{t("partial")}</p>}
          {products.length > 0 && (
            <div className={visible.kind === PreviewKind.List ? "tools-grid" : "approved-offer-detail"}>
              {products.map((product) => (
                <article className="tool-card" key={product.product_id}>
                  <ProductHeading>{product.offer?.one_time?.product_name ?? t("productTitle")}</ProductHeading>
                  <p className="catalog-product-id">{product.product_id}</p>
                  <OfferPreview product={product} />
                  {accountStatuses && (
                    <dl className="account-product-statuses">
                      {(["access", "usage"] as const).map((slot) => (
                        <div className="account-product-status" key={slot}>
                          <dt>{accountStatuses[slot].label}</dt>
                          <dd>{accountStatuses[slot].description}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {billingUser && <ProductBilling productId={product.product_id} offerAvailable={product.availability === "CURRENT_OFFER"} user={billingUser} headingLevel={4} />}
                  {productId === undefined && (
                    <div className="tool-card-bottom">
                      <Link className="tool-detail-action" href={`/products/${encodeURIComponent(product.product_id)}`}>
                        {t("details")}
                      </Link>
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}
        </>
      );
    }
  }
}

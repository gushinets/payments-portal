"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import type { CatalogProductResponse } from "@/generated/api-contracts/types.gen";
import { useIntlLocale } from "@/i18n/use-formatting-locale";
import { getCatalogProduct } from "@/shared/api/catalog";
import { ApiError, apiErrorCode } from "@/shared/api/transport";
import { saleAvailable } from "@/shared/catalog/sale";
import { findProduct } from "@/shared/config/products";
import { formatCatalogMoney } from "@/shared/formatting/money";

const PreviewKind = {
  Loading: "loading",
  Detail: "detail",
  NotFound: "notFound",
  Failed: "failed"
} as const;

type PreviewState =
  | { kind: typeof PreviewKind.Detail; product: CatalogProductResponse; available: boolean }
  | { kind: typeof PreviewKind.Loading | typeof PreviewKind.NotFound | typeof PreviewKind.Failed };

function OfferPreview({ product, available }: { product: CatalogProductResponse; available: boolean }) {
  const t = useTranslations("CatalogPreview");
  const intlLocale = useIntlLocale();
  const offer = product.offer;

  if (!available || !offer) {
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
        <p className="card-copy">{t("purchaseUnavailable")}</p>
        {product.availability !== "CURRENT_OFFER" && <p className="card-copy">{t(stateKey[product.availability])}</p>}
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
            <dt>{t("packageQuantity")}</dt>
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
        {offer.periodic && <div>
          <dt>{t("allowance")}</dt>
          <dd>{t("allowanceValue", {
            quantity: offer.periodic.quantity.toLocaleString(intlLocale), unit: offer.periodic.unit
          })}</dd>
        </div>}
        <div>
          <dt>{t("terms")}</dt>
          <dd>{t(offer.prepaid ? "prepaid" : "paymentUnspecified")}</dd>
        </div>
        </>}
      </dl>
    </div>
  );
}

export function useCatalogPreview(productId: string, onOfferAvailability?: (available: boolean) => void) {
  const [state, setState] = useState<PreviewState>({ kind: PreviewKind.Loading });
  const [attempt, setAttempt] = useState(0);
  // Associate state with its requested ID so navigation never shows old terms.
  const [loadedId, setLoadedId] = useState(productId);

  useEffect(() => {
    let current = true;
    onOfferAvailability?.(false);
    getCatalogProduct(productId).then(
      (product) => {
        if (!current) return;
        setLoadedId(productId);
        const available = saleAvailable(productId, product);
        setState({ kind: PreviewKind.Detail, product, available });
        onOfferAvailability?.(available);
      },
      (error: unknown) => {
        if (current) {
          setLoadedId(productId);
          setState({ kind: error instanceof ApiError &&
            error.status === 404 && apiErrorCode(error) === "catalog_product_not_found"
            ? PreviewKind.NotFound : PreviewKind.Failed });
        }
      }
    );
    return () => { current = false; };
  }, [productId, attempt, onOfferAvailability]);

  const visible: PreviewState = loadedId === productId ? state : { kind: PreviewKind.Loading };
  function retry() {
    setState({ kind: PreviewKind.Loading });
    setAttempt((value) => value + 1);
  }
  return { visible, retry };
}

type PreviewProps = {
  productId: string;
  onRecheck?: () => void;
  notFoundFallback?: ReactNode;
};

export function CatalogPreviewClient({ onOfferAvailability, ...props }: PreviewProps & {
  onOfferAvailability?: (available: boolean) => void;
}) {
  const catalog = useCatalogPreview(props.productId, onOfferAvailability);
  return <OfferDetail {...props} {...catalog} />;
}

export function OfferDetail({
  productId, onRecheck, notFoundFallback, visible, retry
}: PreviewProps & ReturnType<typeof useCatalogPreview>) {
  const t = useTranslations("CatalogPreview");
  const recheck = onRecheck && <button type="button" className="btn-secondary" onClick={onRecheck}>
    {t("checkAvailability")}
  </button>;
  switch (visible.kind) {
    case PreviewKind.Loading:
      return <p role="status">{t("loading")}</p>;
    case PreviewKind.NotFound:
      if (notFoundFallback !== undefined) return notFoundFallback;
      return <><p role="status">{t("notFound")}</p><p>{t("purchaseUnavailable")}</p>{recheck}</>;
    case PreviewKind.Failed:
      return (
        <div role="status">
          <p>{t("purchaseUnavailable")}</p>
          <p>{t("failed")}</p>
          <button className="btn-secondary" type="button" onClick={retry}>{t("retry")}</button>
        </div>
      );
    case PreviewKind.Detail: {
      const tool = findProduct(productId);
      if (tool?.commercial === false) return null;
      const { product, available } = visible;
      if (tool && !product.offer) {
        return <><OfferPreview product={product} available={available} />{recheck}</>;
      }
      return (
        <div className="approved-offer-detail">
          <article className="tool-card">
            <h2>{(available && product.offer?.one_time?.product_name) || t("productTitle")}</h2>
            <p className="catalog-product-id">{productId}</p>
            <OfferPreview product={product} available={available} />
          </article>
          {!available && recheck}
        </div>
      );
    }
  }
}

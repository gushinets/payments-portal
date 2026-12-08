"use client";

import { useTranslations } from "next-intl";
import type { PurchaseReviewResponse } from "@/generated/api-contracts/types.gen";
import { useIntlLocale } from "@/i18n/use-formatting-locale";
import { formatCatalogMoney } from "@/shared/formatting/money";

export function PurchaseTerms({ review }: { review: PurchaseReviewResponse }) {
  const t = useTranslations("Purchase");
  const catalog = useTranslations("CatalogPreview");
  const locale = useIntlLocale();
  const terms = review.terms;
  const technical = review.technical_terms;
  const oneTimeAmount = terms.one_time_amount;
  const oneTime = oneTimeAmount != null;
  return <dl className="approved-offer-terms">
    {oneTime ? <>
      {terms.product_name && <div><dt>{catalog("productTitle")}</dt><dd>{terms.product_name}</dd></div>}
      <div><dt>{catalog("oneTimePrice")}</dt><dd>{formatCatalogMoney(oneTimeAmount, terms.currency, locale)}</dd></div>
      <div><dt>{catalog("terms")}</dt><dd>{catalog("oneTimeTerms")}</dd></div>
    </> : <>
      <div><dt>{catalog("recurring")}</dt><dd>{formatCatalogMoney(terms.recurring_amount, terms.currency, locale)}</dd></div>
      <div><dt>{catalog("connection")}</dt><dd>{formatCatalogMoney(terms.connection_amount, terms.currency, locale)}</dd></div>
      <div><dt>{catalog("period")}</dt><dd>{catalog(`periodUnits.${terms.period_unit}`, { count: terms.period_length })}<br />{catalog(`periodAnchors.${terms.period_anchor}`)}</dd></div>
      <div><dt>{catalog("quantity")}</dt><dd>{terms.commercial_quantity}</dd></div>
      <div><dt>{catalog("terms")}</dt><dd>{catalog(terms.prepaid ? "prepaid" : "paymentUnspecified")}<br />{t(terms.full_funding_required ? "fullFunding" : "fundingUnspecified")}</dd></div>
    </>}
    <div>
      <dt>{t(oneTime ? "packageQuantity" : "technicalLimit")}</dt>
      <dd>{technical ? <>
        <span>{technical.offer.quantity.toLocaleString(locale)} {technical.offer.unit}</span><br />
        <span>{technical.offer.metric_key}</span>
        {technical.provenance === "SIMULATED" && <><br /><span>{t("simulatedTerms")}</span></>}
      </> : t("technicalUnknown")}</dd>
    </div>
  </dl>;
}

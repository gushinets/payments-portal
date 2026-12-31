"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import type { CatalogOffer, CatalogProductResponse, PublicFreeQuotaResponse } from "@/generated/api-contracts/types.gen";
import { LANGUAGE_TAG_BY_ROUTE_LOCALE, SUPPORTED_ROUTE_LOCALES } from "@/generated/locales";
import { useIntlLocale } from "@/i18n/use-formatting-locale";
import { getCatalogFreeQuota } from "@/shared/api/catalog";
import { CANONICAL_LEGAL_PATH_BY_SLUG } from "@/shared/config/legal-links";
import { formatCatalogMoney } from "@/shared/formatting/money";
import type { tools } from "./presentation";

type Tool = typeof tools[number];

function FreeTerms({ productId }: { productId: string }) {
  const t = useTranslations("ProductConditions");
  const preview = useTranslations("CatalogPreview");
  const [result, setResult] = useState<PublicFreeQuotaResponse | "loading" | "failed">("loading");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    getCatalogFreeQuota(productId).then(
      (value) => { if (active) setResult(value.product_id === productId ? value : "failed"); },
      () => { if (active) setResult("failed"); }
    );
    return () => { active = false; };
  }, [productId, attempt]);

  if (result === "loading") return <p role="status">{t("loading")}</p>;
  if (result !== "failed" && result.state === "no_policy") return null;
  if (result === "failed" || result.state !== "confirmed" || !result.quota) {
    return <div role="status">
      <p>{t(result === "failed" ? "failed" : "unavailable")}</p>
      <button type="button" className="btn-secondary" onClick={() => {
        setResult("loading");
        setAttempt((value) => value + 1);
      }}>{t("retry")}</button>
    </div>;
  }
  const { quota } = result;
  return <div>
    {result.provenance === "SIMULATED" && <span className="badge badge-demo">{preview("simulated")}</span>}
    <p>{t(quota.unit, { count: quota.limit_count })}{" "}
      {quota.unit === "scenario_run" && <>{t(quota.dimension)}{" "}</>}
      {t(quota.period)}</p>
  </div>;
}

function PaidTerms({ offer }: { offer: CatalogOffer }) {
  const t = useTranslations("CatalogPreview");
  const locale = useIntlLocale();
  const allowance = offer.one_time ?? offer.periodic;
  if (!allowance) return null;
  const price = formatCatalogMoney(offer.one_time?.amount ?? offer.money.recurring_amount, offer.money.currency, locale);
  return <p>
    {t(offer.one_time ? "packageQuantity" : "allowance")} — {t("allowanceValue", {
      quantity: allowance.quantity.toLocaleString(locale), unit: allowance.unit
    })}.{" "}
    {t(offer.one_time ? "oneTimePrice" : "recurring")} — {price}.{" "}
    {offer.one_time ? t("oneTimeTerms") : <>
      {t("period")} — {t(`periodUnits.${offer.period.unit}`, { count: offer.period.length })}
      {" "}({t(`periodAnchors.${offer.period.anchor}`)}).{" "}
      {t("connection")} — {formatCatalogMoney(offer.money.connection_amount, offer.money.currency, locale)}.
    </>}
  </p>;
}

export function ProductConditions({ tool, product, children }: {
  tool: Tool;
  product?: CatalogProductResponse | null;
  children?: ReactNode;
}) {
  const t = useTranslations("ProductConditions");
  const locale = useIntlLocale();
  const preview = useTranslations("CatalogPreview");
  const language = new Intl.DisplayNames(locale, { type: "language" });
  return <section className="product-conditions" aria-labelledby="conditions-heading">
    <h2 id="conditions-heading">{t("title")}</h2>
    <p>{t(`usage.${tool.key}`)}</p>
    {tool.workshop === "freelancer" && <p>{t("languages", {
      list: new Intl.ListFormat(locale).format(SUPPORTED_ROUTE_LOCALES.map((route) => {
        const tag = LANGUAGE_TAG_BY_ROUTE_LOCALE[route];
        return language.of(tag) ?? tag;
      }))
    })}</p>}
    {/* TODO: Connect Document Summary's confirmed quota API and remove the placeholder. */}
    {tool.commercial ? <FreeTerms key={tool.id} productId={tool.id} /> : <p>{t("unavailable")}</p>}
    {product?.offer && <div>
      {product.kernel_provenance === "SIMULATED" && <span className="badge badge-demo">{preview("simulated")}</span>}
      <PaidTerms offer={product.offer} />
    </div>}
    <p>{t("privacy")}{" "}
      <a href={CANONICAL_LEGAL_PATH_BY_SLUG.privacy} hrefLang="ru">{t("draft")}</a>
    </p>
    {children}
  </section>;
}

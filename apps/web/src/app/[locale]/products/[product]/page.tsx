import type { Metadata } from "next";

import { ProductDetail } from "@/features/catalog";
import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";

type ProductPageProps = Readonly<{
  params: Promise<{ locale: string; product: string }>;
  searchParams: Promise<{ from?: string | string[] }>;
}>;

export async function generateMetadata({
  params
}: ProductPageProps): Promise<Metadata> {
  const [{ product: productSlug }, routeLocale] = await Promise.all([
    params,
    getCurrentRouteLocale()
  ]);
  return createLocalizedMetadata(
    routeLocale,
    `/products/${encodeURIComponent(productSlug)}`
  );
}

export default async function ProductDetailPage({
  params,
  searchParams
}: ProductPageProps) {
  const [{ product: productSlug }, query] = await Promise.all([params, searchParams]);
  return <ProductDetail productId={productSlug} redirectUnavailablePurchase={query.from === "paid-start-denied"} />;
}

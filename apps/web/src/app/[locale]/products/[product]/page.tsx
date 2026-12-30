import type { Metadata } from "next";

import { createProductMetadata, ProductDetail } from "@/features/catalog";

type ProductPageProps = Readonly<{
  params: Promise<{ locale: string; product: string }>;
  searchParams: Promise<{ from?: string | string[] }>;
}>;

export async function generateMetadata({
  params
}: ProductPageProps): Promise<Metadata> {
  return createProductMetadata((await params).product);
}

export default async function ProductDetailPage({
  params,
  searchParams
}: ProductPageProps) {
  const [{ product: productSlug }, query] = await Promise.all([params, searchParams]);
  return <ProductDetail productId={productSlug} redirectUnavailablePurchase={query.from === "paid-start-denied"} />;
}

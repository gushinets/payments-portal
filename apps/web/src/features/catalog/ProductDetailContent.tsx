"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ProductBilling } from "@/features/billing";
import { useRouter } from "@/i18n/navigation";
import { CatalogPreviewClient } from "./CatalogPreviewClient";

function UnavailablePurchaseRedirect() {
  const router = useRouter();
  useEffect(() => {
    router.replace({ pathname: "/account", query: { purchaseUnavailable: "1" } });
  }, [router]);
  return null;
}

export function ProductDetailContent({ productId, redirectUnavailablePurchase, children }: {
  productId: string;
  redirectUnavailablePurchase?: boolean;
  children: ReactNode;
}) {
  const [offerAvailable, setOfferAvailable] = useState(false);
  return <div className="product-hero">
    <div className="product-hero-content">
      {children}
      <ProductBilling productId={productId} offerAvailable={offerAvailable} />
    </div>
    <CatalogPreviewClient
      productId={productId}
      onOfferAvailability={setOfferAvailable}
      notFoundFallback={redirectUnavailablePurchase ? <UnavailablePurchaseRedirect /> : undefined}
    />
  </div>;
}

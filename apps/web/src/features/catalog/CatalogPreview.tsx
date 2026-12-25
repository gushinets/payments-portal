import { Suspense } from "react";
import { NextIntlClientProvider } from "next-intl";
import { getMessages } from "next-intl/server";

import { ToolCatalog } from "./ToolCatalog";

export async function CatalogPreview() {
  const { Catalog, CatalogPreview, Discovery } = await getMessages();
  const { loading, partial, failed, retry } = CatalogPreview;
  return (
    <NextIntlClientProvider messages={{
      Discovery,
      Catalog: { products: Catalog.products, workshops: Catalog.workshops, example: Catalog.example },
      CatalogPreview: { loading, partial, failed, retry }
    }}>
      <Suspense fallback={<p role="status">{loading}</p>}>
        <ToolCatalog />
      </Suspense>
    </NextIntlClientProvider>
  );
}

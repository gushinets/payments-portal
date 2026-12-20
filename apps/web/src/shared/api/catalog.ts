"use client";

import type {
  CatalogCompleteness,
  CatalogProductResponse,
  CatalogProductsResponse
} from "@/generated/api-contracts/types.gen";
import { getJson } from "./transport";
import { billingRequestTimeoutMs } from "./billing-policy";

export type CatalogList = CatalogProductsResponse & { completeness: CatalogCompleteness };

export async function getCatalogProducts(): Promise<CatalogList> {
  const response = await getJson<CatalogProductsResponse>(
    "/api/catalog/products", undefined, "CatalogProductsResponse", undefined, billingRequestTimeoutMs
  );
  return { ...response, completeness: response.completeness === undefined ? "complete" : response.completeness };
}

export function getCatalogProduct(productId: string): Promise<CatalogProductResponse> {
  return getJson<CatalogProductResponse>(
    `/api/catalog/products/${encodeURIComponent(productId)}`,
    undefined,
    "CatalogProductResponse",
    undefined,
    billingRequestTimeoutMs
  );
}

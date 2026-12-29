import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FreeQuotaErrorCode, PublicFreeQuotaResponse } from "@/generated/api-contracts/types.gen";
import { getCatalogFreeQuota, getCatalogProduct, getCatalogProducts } from "@/shared/api/catalog";
import { getSession } from "@/shared/api/auth";
import { ApiContractError, ApiError, resolveApiBase } from "@/shared/api/transport";
import { configuredProduct, simulatedProduct } from "../fixtures/catalog";

const reportApiContractError = vi.hoisted(() => vi.fn());
vi.mock("@/shared/observability/sentry", () => ({ reportApiContractError }));

const fetchMock = vi.fn<typeof fetch>();

describe("anonymous catalog through the shared transport", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    reportApiContractError.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("omits Authorization on list/detail and encodes opaque product IDs", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({ products: [simulatedProduct] }))
      .mockResolvedValueOnce(Response.json(simulatedProduct));
    await expect(getCatalogProducts()).resolves.toEqual({ completeness: "complete", products: [simulatedProduct] });
    await expect(getCatalogProduct("opaque/id ?#")).resolves.toEqual(simulatedProduct);
    expect(fetchMock.mock.calls[1][0]).toEqual(expect.stringContaining("/products/opaque%2Fid%20%3F%23"));
    for (const [, options] of fetchMock.mock.calls) {
      expect(new Headers(options?.headers).has("Authorization")).toBe(false);
    }
  });

  it("preserves the complete legacy commercial projection alongside the new allowance", async () => {
    fetchMock.mockResolvedValueOnce(Response.json(configuredProduct));
    const detail = await getCatalogProduct(configuredProduct.product_id);
    expect(detail.offer).toMatchObject(simulatedProduct.offer!);
    expect(detail.offer?.periodic).toEqual({ quantity: 7, unit: "generation" });
    expect(detail.offer).not.toHaveProperty("one_time");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("reads one policy through Portal without credentials and preserves source semantics", async () => {
    const policies: PublicFreeQuotaResponse[] = [
      {
        product_id: "acceptance_builder", source: "kernel", state: "confirmed", provenance: "SIMULATED",
        quota: {
          quota_policy_id: "guest.v2", unit: "scenario_run", limit_count: 17, period: "calendar_month", dimension: "product"
        }
      },
      {
        product_id: "client_update_writer", source: "kernel", state: "no_policy", provenance: "CONFIGURED_SOURCE",
        quota: null
      },
      {
        product_id: "prompt_optimizer", source: "prompt_tune", state: "legacy", provenance: "CONFIGURED_SOURCE",
        quota: null
      },
      {
        product_id: "prompt_optimizer", source: "prompt_tune", state: "confirmed", provenance: "CONFIGURED_SOURCE",
        quota: { limit_count: 7, unit: "improvement", period: "monthly", scope: "installation" }
      }
    ];
    for (const policy of policies) {
      fetchMock.mockResolvedValueOnce(Response.json(policy));
      await expect(getCatalogFreeQuota(policy.product_id)).resolves.toEqual(policy);
      expect(fetchMock).toHaveBeenLastCalledWith(
        `${resolveApiBase()}/api/catalog/free-quota/${policy.product_id}`,
        expect.objectContaining({ credentials: "omit", headers: {}, signal: expect.any(AbortSignal) })
      );
    }
    expect(fetchMock).toHaveBeenCalledTimes(policies.length);
  });

  it.each<[number, FreeQuotaErrorCode]>([
    [404, "free_quota_unsupported"],
    [404, "free_quota_source_not_found"],
    [502, "free_quota_invalid"],
    [503, "free_quota_not_configured"],
    [503, "free_quota_unavailable"]
  ])("retains free quota error %s %s without automatic fallback", async (status, code) => {
    fetchMock.mockResolvedValueOnce(Response.json({ detail: { code } }, { status }));
    await expect(getCatalogFreeQuota("opaque/id ?#")).rejects.toMatchObject({ status, detail: { code } });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe(`${resolveApiBase()}/api/catalog/free-quota/opaque%2Fid%20%3F%23`);
    expect(reportApiContractError).not.toHaveBeenCalled();
  });

  it("uses shared invalid JSON reporting for free quota", async () => {
    fetchMock.mockResolvedValueOnce(new Response("invalid", { status: 200 }));
    await expect(getCatalogFreeQuota("brief_decoder")).rejects.toBeInstanceOf(ApiContractError);
    expect(reportApiContractError).toHaveBeenCalledWith(expect.any(ApiContractError), {
      route: "/api/catalog/free-quota/brief_decoder", contract: "PublicFreeQuotaResponse"
    });
  });

  it("preserves explicit partial completeness", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({ completeness: "partial", products: [] }));
    await expect(getCatalogProducts()).resolves.toEqual({ completeness: "partial", products: [] });
  });

  it("preserves authenticated GET headers", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({ authenticated: true, user: {} }));
    await getSession("existing-session-token");
    expect(fetchMock.mock.calls[0][1]?.headers).toEqual({ Authorization: "Bearer existing-session-token" });
  });

  it("retains malformed successful JSON reporting and its stable error", async () => {
    fetchMock.mockResolvedValueOnce(new Response("not JSON", { status: 200 }));
    await expect(getCatalogProducts()).rejects.toBeInstanceOf(ApiContractError);
    expect(reportApiContractError).toHaveBeenCalledWith(expect.any(ApiContractError), {
      route: "/api/catalog/products", contract: "CatalogProductsResponse"
    });
  });

  it("preserves unknown-product and database failure facts", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({ detail: { code: "catalog_product_not_found" } }, { status: 404 }))
      .mockResolvedValueOnce(Response.json({ detail: { code: "internal_server_error" } }, { status: 500 }));
    await expect(getCatalogProduct("unknown")).rejects.toMatchObject({ status: 404 });
    await expect(getCatalogProducts()).rejects.toBeInstanceOf(ApiError);
    expect(reportApiContractError).not.toHaveBeenCalled();
  });
});

import { AccountBilling } from "@/features/billing";
import type { AccountPurchasesResponse, PurchaseIntentResponse } from "@/generated/api-contracts/types.gen";
import { emptyPaidState } from "./paid-access";
import { purchaseUser } from "./purchase";

export function ProductCheckout({ verified = true }: { verified?: boolean }) {
  return <AccountBilling userId={purchaseUser.user_id} emailVerified={verified}
    target={{ kind: "product", productId: "proposal_ai" }} />;
}

// The checkout tests exercise the real selected-product flow with the corresponding account inventory.
export function withAccountReads(request: typeof fetch, inventory: () => PurchaseIntentResponse[] = () => []): typeof fetch {
  return async (input, init) => {
    if (!init?.method || init.method === "GET") {
      switch (new URL(String(input)).pathname) {
        case "/api/purchase-intents": {
          const purchases = inventory().map(({ purchase_intent_id, product_id, state, one_time_payment_ready }) => ({
            purchase_intent_id, product_id, state, one_time_payment_ready, created_at: "2026-10-27T12:00:00Z"
          }));
          return Response.json({ purchases, next_cursor: null } satisfies AccountPurchasesResponse);
        }
        case "/api/paid-access": return Response.json(emptyPaidState());
        case "/api/paid-usage": return Response.json({ access_revision: 0, items: [] });
      }
    }
    return request(input, init);
  };
}

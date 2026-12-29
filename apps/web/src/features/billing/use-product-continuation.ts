"use client";

import { useCallback, useEffect, useState } from "react";
import { getSession } from "@/shared/api/auth";
import { currentPurchase } from "@/shared/api/purchases";
import { ApiError } from "@/shared/api/transport";
import { subscribeToSessionChanges, useSessionOperation } from "@/shared/session/use-session-operation";
import { newRequestId } from "./errors";

type Continuation =
  | { kind: "loading" | "failed" | "product" }
  | { kind: "purchase"; purchaseId: string };

async function readDestination(token: string | null, productId: string, isCurrent: () => boolean): Promise<Continuation> {
  if (!token) return { kind: "product" };
  const session = await getSession(token).catch((error: unknown) => {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  });
  if (!isCurrent() || !session?.authenticated || !session.user.email_verified) return { kind: "product" };

  const { purchase } = await currentPurchase(token, productId, newRequestId());
  if (purchase === null) return { kind: "product" };
  if (!purchase.scope_held || purchase.product_id !== productId || purchase.accepted.product_id !== productId) {
    return { kind: "failed" };
  }
  return { kind: "purchase", purchaseId: purchase.purchase_intent_id };
}

// Public pages only need a destination. Never return personal terms or a user.
export function useProductContinuation(productId: string) {
  const [state, setState] = useState<Continuation>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const { begin, cancel } = useSessionOperation();
  const retry = useCallback(() => {
    setState({ kind: "loading" });
    setAttempt((value) => value + 1);
  }, []);

  useEffect(() => {
    const unsubscribe = subscribeToSessionChanges(retry);
    const { token, isCurrent } = begin();
    readDestination(token, productId, isCurrent).then(
      (destination) => { if (isCurrent()) setState(destination); },
      () => { if (isCurrent()) setState({ kind: "failed" }); }
    );
    return () => { cancel(); unsubscribe(); };
  }, [attempt, begin, cancel, productId, retry]);

  return { state, retry };
}

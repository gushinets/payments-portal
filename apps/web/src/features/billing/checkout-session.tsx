"use client";

import { createContext, useContext, useEffect, useRef, type ReactNode, type RefObject } from "react";
import type { PurchaseIntentResponse, PurchaseReviewResponse } from "@/generated/api-contracts/types.gen";
import { subscribeToSessionChanges, useSessionOperation } from "@/shared/session/use-session-operation";
import { SetLocaleSwitchBlocked } from "@/shared/ui/locale-switching";

export const ReviewSubmission = { Draft: "draft", Submitted: "submitted", Uncertain: "uncertain" } as const;
type ReviewSubmission = typeof ReviewSubmission[keyof typeof ReviewSubmission];
export type CheckoutReview = {
  kind: "review";
  review: PurchaseReviewResponse;
  key: string;
  selected: string[];
  submission: ReviewSubmission;
};

export type PendingConfirmation = {
  frozen: CheckoutReview | null;
  request: Promise<PurchaseIntentResponse>;
  id: string;
  isCurrentSession: () => boolean;
};

export const CheckoutSession = createContext<{
  pendingByProduct: RefObject<Map<string, PendingConfirmation>>;
  begin: ReturnType<typeof useSessionOperation>["begin"];
} | null>(null);

// The locale layout survives page navigation. Only the submission and its
// session guard live here. The cabinet still owns all UI and payment actions.
export function CheckoutSessionProvider({ children }: { children: ReactNode }) {
  const pendingByProduct = useRef(new Map<string, PendingConfirmation>());
  const { begin } = useSessionOperation();
  const setLocaleSwitchBlocked = useContext(SetLocaleSwitchBlocked);
  useEffect(() => subscribeToSessionChanges(() => {
    pendingByProduct.current.clear();
    setLocaleSwitchBlocked?.(false);
  }), [setLocaleSwitchBlocked]);
  return <CheckoutSession value={{ pendingByProduct, begin }}>{children}</CheckoutSession>;
}

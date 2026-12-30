"use client";

import { createContext, useContext, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";

// Only the product is shared with the header. The token stays in the verification screen.
export const VerificationProduct = createContext<RefObject<string | undefined> | null>(null);

export function VerificationProductProvider({ children }: { children: ReactNode }) {
  const product = useRef<string | undefined>(undefined);
  return <VerificationProduct value={product}>{children}</VerificationProduct>;
}

export function useVerificationProductHint(productId: string | undefined) {
  const productRef = useContext(VerificationProduct);
  useLayoutEffect(() => {
    if (!productRef || !productId) return;
    productRef.current = productId;
    return () => { productRef.current = undefined; };
  }, [productRef, productId]);
}

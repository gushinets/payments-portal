"use client";

import { createContext, useState, type ReactNode } from "react";

// The header only needs to know whether changing routes would discard an operation.
export const LocaleSwitchBlocked = createContext(false);
export const SetLocaleSwitchBlocked = createContext<((blocked: boolean) => void) | null>(null);

export function LocaleSwitchProvider({ children }: { children: ReactNode }) {
  const [blocked, setBlocked] = useState(false);
  return (
    <SetLocaleSwitchBlocked value={setBlocked}>
      <LocaleSwitchBlocked value={blocked}>{children}</LocaleSwitchBlocked>
    </SetLocaleSwitchBlocked>
  );
}

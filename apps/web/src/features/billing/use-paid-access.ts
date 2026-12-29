"use client";

import { useEffect, useEffectEvent, useRef } from "react";
import type { PaidAccessResponse } from "@/generated/api-contracts/types.gen";
import { readPaidAccess } from "@/shared/api/paid-access";
import type { OnBillingSessionRefused } from "./errors";
import { paidReadRefreshMs, usePaidRead } from "./use-paid-read";

export const paidAccessRefreshMs = paidReadRefreshMs;
const widgetFocusSampleMs = 250;
const expiry = (data: PaidAccessResponse, started: number) => data.effective_until
  ? started + Date.parse(data.effective_until) - Date.parse(data.read_at) : null;

type PackageRefresh = {
  openedAt: number;
  fastUntil: number | undefined;
  onReturn: () => void;
};

export function usePaidAccess(
  enabled: boolean,
  onSessionRefused: OnBillingSessionRefused,
  paymentWidgetOpen: boolean,
  observeAccess?: (data: PaidAccessResponse) => void,
  packageRefresh?: PackageRefresh,
) {
  const away = useRef(false);
  const opening = packageRefresh?.openedAt;
  useEffect(() => { away.current = document.visibilityState === "hidden"; }, [opening]);

  function returnOptions(background: boolean) {
    const afterAbsence = away.current;
    if (afterAbsence) {
      away.current = false;
      packageRefresh?.onReturn();
    }
    return { afterCurrent: true, background: background || !!packageRefresh, coalesce: !!packageRefresh, afterAbsence };
  }
  const paid = usePaidRead(enabled, readPaidAccess, onSessionRefused, expiry, observeAccess, packageRefresh?.fastUntil, {
    preserveReady: !!packageRefresh,
    onReturn: () => returnOptions(false),
    onHidden: () => { away.current = true; },
  });
  const { refresh } = paid;
  const refreshOnFocus = useEffectEvent(() => {
    if (document.visibilityState !== "hidden") void refresh(returnOptions(true));
  });
  useEffect(() => {
    if (!enabled) return;
    let hadFocus = document.hasFocus();
    const onFocus = () => {
      hadFocus = true;
      refreshOnFocus();
    };
    const onBlur = () => {
      if (!document.hasFocus()) {
        hadFocus = false;
        away.current = true;
      }
    };
    window.addEventListener("focus", onFocus);
    window.addEventListener("blur", onBlur);
    // A payment popup can return focus to the cross-origin Widget frame
    // without dispatching focus in the cabinet's window.
    const sample = paymentWidgetOpen ? window.setInterval(() => {
      const focused = document.hasFocus();
      if (!focused && hadFocus) away.current = true;
      if (focused && !hadFocus) onFocus();
      hadFocus = focused;
    }, widgetFocusSampleMs) : undefined;
    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("blur", onBlur);
      window.clearInterval(sample);
    };
  }, [enabled, opening, paymentWidgetOpen]);
  return paid;
}

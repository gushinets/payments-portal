"use client";

import { useCallback, useEffect, useState } from "react";

const waitMs = 5 * 60_000;
const returnWaitMs = 30_000;

export enum FirstPackageStatus {
  Waiting = "waiting",
  Unconfirmed = "unconfirmed",
  Confirmed = "confirmed",
}

type PackageWait = {
  purchaseId: string;
  productId: string;
  openedAt: number;
  deadline: number;
  returned: boolean;
  status: FirstPackageStatus;
};

export function useFirstPackageWait() {
  const [wait, setWait] = useState<PackageWait>();
  const start = useCallback((purchaseId: string, productId: string) => {
    const now = Date.now();
    const openedAt = performance.now();
    setWait((current) => current?.purchaseId === purchaseId
      && current.status === FirstPackageStatus.Waiting && current.deadline > now
      ? current
      : { purchaseId, productId, openedAt, deadline: now + waitMs, returned: false, status: FirstPackageStatus.Waiting });
  }, []);

  const onReturn = useCallback(() => {
    const now = Date.now();
    setWait((current) => {
      if (!current || current.returned || current.status === FirstPackageStatus.Confirmed) return current;
      return { ...current, returned: true, deadline: Math.max(current.deadline, now + returnWaitMs), status: FirstPackageStatus.Waiting };
    });
  }, []);

  const confirm = useCallback((openedAt: number) => {
    setWait((current) => current?.openedAt === openedAt && current.status !== FirstPackageStatus.Confirmed
      ? { ...current, status: FirstPackageStatus.Confirmed } : current);
  }, []);
  const clear = useCallback(() => setWait(undefined), []);

  const deadline = wait?.status === FirstPackageStatus.Waiting ? wait.deadline : undefined;
  useEffect(() => {
    if (deadline === undefined) return;
    const timeout = window.setTimeout(() => {
      setWait((current) => current?.status === FirstPackageStatus.Waiting && current.deadline === deadline
        ? { ...current, status: FirstPackageStatus.Unconfirmed } : current);
    }, Math.max(0, deadline - Date.now()));
    return () => window.clearTimeout(timeout);
  }, [deadline]);

  return { wait, start, onReturn, confirm, clear };
}

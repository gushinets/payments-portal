"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { AccountPurchaseResponse, PaidAccessResponse, PurchaseIntentResponse } from "@/generated/api-contracts/types.gen";
import { accountPurchases } from "@/shared/api/purchases";
import { subscribeToSessionChanges, useSessionOperation } from "@/shared/session/use-session-operation";
import { newRequestId, reportBillingSessionRefusal, safeRequestId, type OnBillingSessionRefused } from "./errors";
import { purchaseReleased } from "./use-purchase-status-poll";

type ReadState = { status: "loading" | "ready" } | { status: "error"; requestId: string; after?: string; refresh?: boolean };
type PurchaseSummary = Pick<AccountPurchaseResponse, "purchase_intent_id" | "product_id" | "state" | "one_time_payment_ready">;
type CabinetPurchase = PurchaseSummary & Partial<Pick<PurchaseIntentResponse, "reason">> & { checking?: true };
type ReadWindow = { startedAt: number; finishedAt: number; accessRevision?: number };
type ObservedStatus = PurchaseSummary & Pick<PurchaseIntentResponse, "scope_held" | "reason"> & { read: ReadWindow };
type Inventory = {
  entries: { purchase: PurchaseSummary; read: ReadWindow }[];
  completeRead?: ReadWindow;
};

function readFollows(next: ReadWindow, previous: ReadWindow): boolean {
  return next.startedAt > previous.finishedAt;
}

export function useAccountPurchases(enabled: boolean, onSessionRefused: OnBillingSessionRefused) {
  const [listed, setListed] = useState<Inventory>({ entries: [] });
  const [observed, setObserved] = useState(() => new Map<string, ObservedStatus>());
  const [cursor, setCursor] = useState<string | null>(null);
  const [state, setState] = useState<ReadState>({ status: enabled ? "loading" : "ready" });
  const [access, setAccess] = useState<{ revision: number; receivedAt: number; initialProducts?: Set<string> }>();
  const latestAccess = useRef(access);
  const observeAccess = useCallback((data: PaidAccessResponse) => {
    const previous = latestAccess.current;
    if (previous?.revision === data.access_revision) return;
    const initialProducts = previous ? undefined : new Set([
      ...data.grants.map((grant) => grant.product_id),
      ...data.products.filter(({ status }) => status !== "unavailable").map(({ product_id }) => product_id),
    ]);
    latestAccess.current = { revision: data.access_revision, receivedAt: performance.now(), initialProducts };
    setAccess(latestAccess.current);
  }, []);
  const busy = useRef(false);
  const loadedPages = useRef(1);
  const { begin, cancel } = useSessionOperation();
  const fetchPage = useCallback((after?: string, refresh = false) => {
    if ((busy.current && !refresh) || !enabled) return;
    busy.current = true;
    const operation = begin();
    const requestId = newRequestId();
    const readStartedAt = performance.now();
    setState({ status: "loading" });
    async function request() {
      if (!operation.token) throw new Error("session_required");
      let cursor = after;
      const entries: Inventory["entries"] = [];
      const pages = refresh ? loadedPages.current : 1;
      for (let page = 0; page < pages; page++) {
        const accessRevision = latestAccess.current?.revision;
        const startedAt = performance.now();
        const result = await accountPurchases(operation.token, requestId, cursor);
        const read = { startedAt, finishedAt: performance.now(), accessRevision };
        entries.push(...result.purchases.map((purchase) => ({ purchase, read })));
        cursor = result.next_cursor ?? undefined;
        if (!cursor || !operation.isCurrent()) return { entries, cursor, pages: page + 1 };
      }
      return { entries, cursor, pages };
    }
    void request().then((result) => {
      if (operation.isCurrent()) {
        const read = { startedAt: readStartedAt, finishedAt: performance.now() };
        setListed((previous) => {
          const entries = after ? [...previous.entries] : [];
          const existing = new Set(entries.map(({ purchase }) => purchase.purchase_intent_id));
          for (const entry of result.entries) {
            if (!existing.has(entry.purchase.purchase_intent_id)) {
              existing.add(entry.purchase.purchase_intent_id);
              entries.push(entry);
            }
          }
          return { entries, completeRead: !after && !result.cursor ? read : undefined };
        });
        loadedPages.current = after ? loadedPages.current + 1 : result.pages;
        setCursor(result.cursor ?? null);
        setState({ status: "ready" });
      }
    }, (error: unknown) => {
      if (!operation.isCurrent()) return;
      const id = safeRequestId(error) || requestId;
      setState({ status: "error", requestId: id, after, refresh });
      reportBillingSessionRefusal(error, id, onSessionRefused);
    }).finally(() => {
      if (operation.isLatest()) busy.current = false;
    });
  }, [begin, enabled, onSessionRefused]);

  useEffect(() => {
    if (enabled) void fetchPage();
    const unsubscribe = subscribeToSessionChanges(() => {
      cancel();
      busy.current = false;
      setListed({ entries: [] });
      setObserved(new Map());
      latestAccess.current = undefined;
      setAccess(undefined);
      setCursor(null);
      setState({ status: "error", requestId: "" });
    });
    return () => { cancel(); busy.current = false; unsubscribe(); };
  }, [cancel, enabled, fetchPage]);

  function load(after?: string) {
    if (busy.current || !enabled) return;
    void fetchPage(after);
  }

  const applyStatus = useCallback(({ purchase_intent_id, product_id, state, reason, scope_held, one_time_payment_ready }: PurchaseIntentResponse, readStartedAt: number) => {
    const access = latestAccess.current;
    const read = { startedAt: readStartedAt, finishedAt: performance.now(),
      accessRevision: access && readStartedAt > access.receivedAt ? access.revision : undefined };
    setObserved((previous) => {
      const current = previous.get(purchase_intent_id);
      const next = { purchase_intent_id, product_id, state, reason: reason ?? null, scope_held, one_time_payment_ready, read };
      // A released intent cannot regain its hold. Keep proof of release even across in-flight reads.
      if (current && (
        (!current.scope_held && (purchaseReleased(current) || !purchaseReleased(next))) ||
        (scope_held && readFollows(current.read, read))
      )) return previous;
      return new Map(previous).set(purchase_intent_id, next);
    });
  }, []);

  function needsPaymentCheck(purchase: PurchaseSummary, read: ReadWindow): boolean {
    // A new account revision can follow both a grant and a refund between reads.
    return purchase.one_time_payment_ready === true && access !== undefined && read.accessRevision !== access.revision &&
      (access.initialProducts === undefined || access.initialProducts.has(purchase.product_id));
  }

  const needsList = listed.entries.some(({ purchase, read }) => needsPaymentCheck(purchase, read));
  useEffect(() => {
    if (needsList) fetchPage(undefined, true);
  }, [needsList, access, fetchPage]);

  function withPaymentCheck(purchase: CabinetPurchase, read: ReadWindow): CabinetPurchase {
    return needsPaymentCheck(purchase, read) ? { ...purchase, checking: true } : purchase;
  }

  // Overlapping reads can sample the database in either order. The selected
  // purchase gets a fresh point read before either conflicting status is used.
  const items = listed.entries.flatMap<CabinetPurchase>(({ purchase, read }) => {
    const status = observed.get(purchase.purchase_intent_id);
    if (!status) return [withPaymentCheck(purchase, read)];
    if (!status.scope_held) return [];
    if (readFollows(read, status.read)) return [withPaymentCheck(purchase, read)];
    if (purchase.state === status.state && purchase.one_time_payment_ready === status.one_time_payment_ready) {
      return [withPaymentCheck(status, access && read.accessRevision === access.revision ? read : status.read)];
    }
    if (readFollows(status.read, read)) return [withPaymentCheck(status, status.read)];
    return [{ ...status, checking: true }];
  });

  // A confirmed or newly discovered hold can postdate the inventory. Only
  // a newer complete list can prove its absence.
  const listedIds = new Set(items.map((item) => item.purchase_intent_id));
  for (const [id, status] of observed) {
    if (!status.scope_held || listedIds.has(id)) continue;
    if (!listed.completeRead || readFollows(status.read, listed.completeRead)) {
      items.push(withPaymentCheck(status, status.read));
    } else if (!readFollows(listed.completeRead, status.read)) {
      items.push({ ...status, checking: true });
    }
  }

  function findPurchase(purchaseId: string): CabinetPurchase | undefined {
    return items.find((purchase) => purchase.purchase_intent_id === purchaseId);
  }

  function paymentSelectionLost(purchaseId: string, productId: string, openedAt: number): boolean {
    if (observed.get(purchaseId)?.scope_held === false) return true;
    const current = findPurchase(purchaseId);
    if (current && !current.checking && current.state !== "linked") return true;
    if (listed.completeRead && listed.completeRead.startedAt > openedAt && !current) return true;
    return listed.entries.some(({ purchase, read }) => read.startedAt > openedAt
      && purchase.product_id === productId && purchase.purchase_intent_id !== purchaseId);
  }

  function findReleasedPurchase(purchaseId: string): PurchaseSummary | undefined {
    const status = observed.get(purchaseId);
    return status && purchaseReleased(status) ? status : undefined;
  }

  const refresh = () => fetchPage(undefined, true);
  const retry = () => { if (state.status === "error") fetchPage(state.after, state.refresh); };
  return { items, cursor, observeAccess, refresh, retry, status: state.status, requestId: state.status === "error" ? state.requestId : "", load, applyStatus, findPurchase, findReleasedPurchase, paymentSelectionLost };
}

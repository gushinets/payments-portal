"use client";

import { useCallback, useContext, useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type RefObject } from "react";
import type { PurchaseIntentResponse, PurchaseReviewResponse } from "@/generated/api-contracts/types.gen";
import { advancePurchase, confirmPurchase, currentPurchase, purchaseStatus, reviewPurchase } from "@/shared/api/purchases";
import { ApiError, apiErrorCode } from "@/shared/api/transport";
import { saleAvailable } from "@/shared/catalog/sale";
import { subscribeToSessionChanges, useSessionOperation } from "@/shared/session/use-session-operation";
import { SetLocaleSwitchBlocked } from "@/shared/ui/locale-switching";
import {
  advanceOutcomeUncertain, billingErrorKey, commandOutcomeUncertain, confirmationRefused, newRequestId, purchaseReadRefusal, safeRequestId,
  reportBillingSessionRefusal, type OnBillingSessionRefused, type BillingErrorKey, type PurchaseReadRefusal
} from "./errors";
import type { useAccountPurchases } from "./use-account-purchases";
import { purchaseCanPay, purchaseNeedsStatus, purchaseReleased, usePurchaseStatusPoll } from "./use-purchase-status-poll";

type PurchaseState =
  | { kind: "loading" | "unavailable" | "none" | "refused" }
  | { kind: "review"; review: PurchaseReviewResponse; key: string; selected: string[]; submission: ReviewSubmission }
  | { kind: "purchase"; purchase: PurchaseIntentResponse };
export const ReviewSubmission = { Draft: "draft", Submitted: "submitted", Uncertain: "uncertain" } as const;
type ReviewSubmission = typeof ReviewSubmission[keyof typeof ReviewSubmission];
const PurchaseWork = { Idle: "idle", Working: "working", Advancing: "advancing" } as const;
type PurchaseWork = typeof PurchaseWork[keyof typeof PurchaseWork];
type Failure = { message: `errors.${BillingErrorKey}` | PurchaseReadRefusal["message"]; requestId: string; readRefused?: true };

function advanceOutcomeUnknown(purchase: PurchaseIntentResponse | null): boolean {
  // Preparing also covers an original CREATE that may still be in flight.
  return !purchase || (purchase.scope_held && !purchaseCanPay(purchase) && purchaseNeedsStatus(purchase));
}

function hasMixedHoldStatus(purchase: PurchaseIntentResponse): boolean {
  // A status read can see the old purchase state after the hold was removed.
  return !purchase.scope_held && !purchaseReleased(purchase);
}

type PendingConfirmation = {
  frozen: Extract<PurchaseState, { kind: "review" }>;
  request: Promise<PurchaseIntentResponse>;
  settled?: boolean;
  id: string;
  isCurrentSession: () => boolean;
};

type CheckoutOptions = {
  productId: string;
  purchaseId?: string;
  emailVerified: boolean;
  account: {
    purchases: ReturnType<typeof useAccountPurchases>;
    onRefused: OnBillingSessionRefused;
    paymentButton: RefObject<HTMLButtonElement | null>;
    releasedLink: RefObject<HTMLAnchorElement | null>;
  };
};

export function useCheckout({ productId, purchaseId, emailVerified, account }: CheckoutOptions) {
  const [offerAvailable, setCatalogReady] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([productId, purchaseId, emailVerified, attempt]);
  const [selection, setSelection] = useState(key);
  const [state, setState] = useState<PurchaseState>({ kind: "loading" });
  const [failure, setFailure] = useState<Failure | null>(null);
  const [work, setWork] = useState<PurchaseWork>(PurchaseWork.Idle);
  // Scoped to this cabinet, never persisted or shared with another session.
  const pendingByProduct = useRef(new Map<string, PendingConfirmation>());
  const setLocaleSwitchBlocked = useContext(SetLocaleSwitchBlocked);
  useEffect(() => () => setLocaleSwitchBlocked?.(false), [setLocaleSwitchBlocked]);

  function settleConfirmation(product: string, offscreenRequestId?: string) {
    const pending = pendingByProduct.current;
    const entry = pending.get(product);
    if (!entry || (offscreenRequestId && entry.id !== offscreenRequestId)) return;
    // Back still needs the original result to read its exact ID or show the refusal.
    if (offscreenRequestId) entry.settled = true;
    else pending.delete(product);
    setLocaleSwitchBlocked?.([...pending.values()].some((item) => !item.settled));
  }

  const busy = useRef(false);
  const workFinishedAt = useRef(0);
  const reviewPanel = useRef<HTMLDivElement>(null);
  const confirmButton = useRef<HTMLButtonElement>(null);
  const refreshButton = useRef<HTMLButtonElement>(null);
  const resumeButton = useRef<HTMLButtonElement>(null);
  const focusAfterStatus = useRef(false);
  const { begin, cancel } = useSessionOperation();
  // Never render the previous selection's terms, failure or action for a new address.
  if (selection !== key) {
    setSelection(key);
    setWork(PurchaseWork.Idle);
    setState({ kind: "loading" });
    setFailure(null);
    setCatalogReady(false);
    setBlocked(false);
  }
  useLayoutEffect(() => {
    busy.current = false;
    focusAfterStatus.current = false;
    return cancel;
  }, [cancel, key]);
  const purchase = state.kind === "purchase" ? state.purchase : null;
  const linked = purchase?.scope_held && purchase.state === "linked";
  const needsRecovery = purchase?.state === "manual_review";
  const recoveryPending = needsRecovery && purchaseNeedsStatus(purchase);
  const oneTime = purchase?.accepted.terms.one_time_amount != null;
  const summary = purchase && account.purchases.findPurchase(purchase.purchase_intent_id);
  const checking = !!(purchase?.scope_held && (
    account.purchases.findReleasedPurchase(purchase.purchase_intent_id) || !summary || summary.checking || summary.product_id !== purchase.product_id ||
    summary.state !== purchase.state || summary.one_time_payment_ready !== purchase.one_time_payment_ready
  ));
  const payable = purchase?.scope_held && purchaseCanPay(purchase) && !checking && !blocked && !failure?.readRefused;
  const released = purchase !== null && purchaseReleased(purchase);
  const pendingAdvanceFailure = purchase && failure?.message === "errors.financialPending" ? failure : null;
  const uncertainConfirmation = state.kind === "review" && state.submission === ReviewSubmission.Uncertain;
  const working = work !== PurchaseWork.Idle;
  const advancing = work === PurchaseWork.Advancing;
  const readRefused = failure?.readRefused;
  const canPoll = emailVerified && work !== PurchaseWork.Working && !readRefused;
  const saleVersion = useRef(0);
  const refused = state.kind === "refused";
  useLayoutEffect(() => {
    if (!offerAvailable) saleVersion.current += 1;
  }, [offerAvailable]);

  // A refreshed preview can never restore edited consents or an in-flight draft.
  if (!offerAvailable && state.kind === "review" && state.submission === ReviewSubmission.Draft) {
    setState({ kind: "none" });
  }

  const finishWork = useCallback(() => {
    workFinishedAt.current = performance.now();
    busy.current = false;
    setWork(PurchaseWork.Idle);
  }, []);

  useLayoutEffect(() => {
    // Confirmation unmounts its button before preparation finishes. The
    // aria-disabled continuation can hold focus while run() guards re-entry.
    if (!focusAfterStatus.current || checking || (working && !advancing)) return;
    focusAfterStatus.current = false;
    const focused = document.activeElement;
    const disabledConfirmationFocused = readRefused && focused === confirmButton.current;
    if (focused !== document.body && !disabledConfirmationFocused && !((payable || released) && focused === refreshButton.current)) return;
    if (state.kind === "review" && !readRefused) reviewPanel.current?.focus();
    else if (refused) refreshButton.current?.focus();
    else if (payable) account.paymentButton.current?.focus();
    else if (released) account.releasedLink.current?.focus();
    else if (readRefused) refreshButton.current?.focus();
    else if (state.kind === "purchase") (resumeButton.current ?? refreshButton.current)?.focus();
  }, [account, checking, working, advancing, refused, payable, readRefused, released, recoveryPending, state.kind]);

  function showPurchase(saved: PurchaseIntentResponse, startedAt: number, expected = purchase?.purchase_intent_id ?? purchaseId) {
    const expectedProduct = purchase?.product_id ?? productId;
    const matches = (!expected || saved.purchase_intent_id === expected) &&
      (!expectedProduct || saved.product_id === expectedProduct) &&
      saved.accepted.product_id === saved.product_id;
    if (matches) account.purchases.applyStatus(saved, startedAt);
    if (!matches || hasMixedHoldStatus(saved)) {
      focusAfterStatus.current ||= document.activeElement === resumeButton.current;
      setBlocked(true);
      if (!purchase && state.kind !== "review") setState({ kind: "unavailable" });
      setFailure({ message: "selectionUnavailable", requestId: "" });
      return false;
    }
    setBlocked(false);
    const focused = document.activeElement;
    const resumeFocused = focused === resumeButton.current;
    focusAfterStatus.current ||= reviewPanel.current?.contains(focused) ||
      (purchaseReleased(saved) && (resumeFocused || focused === refreshButton.current)) ||
      (resumeFocused && saved.state === "manual_review" && purchaseNeedsStatus(saved)) ||
      (saved.scope_held && purchaseCanPay(saved) && (resumeFocused || focused === refreshButton.current));
    if (productId || saved.scope_held) settleConfirmation(saved.product_id);
    setState({ kind: "purchase", purchase: saved });
    return true;
  }

  function showReadRefusal(refusal: PurchaseReadRefusal) {
    const focused = document.activeElement;
    focusAfterStatus.current = focused === resumeButton.current || focused === confirmButton.current;
    if (refusal.httpStatus !== 404) account.onRefused(refusal);
    setFailure(refusal);
  }

  const poll = usePurchaseStatusPoll(
    purchase?.scope_held ? purchase : undefined,
    canPoll && !advancing && uncertainConfirmation ? productId : undefined,
    (saved, readStartedAt) => {
      if (readStartedAt < workFinishedAt.current) return;
      if (hasMixedHoldStatus(saved)) {
        if (purchase) {
          focusAfterStatus.current ||= document.activeElement === resumeButton.current;
          setBlocked(true);
        }
        return;
      }
      const released = purchaseReleased(saved);
      const prepared = saved.scope_held && (saved.state === "linked" || purchaseCanPay(saved));
      if (busy.current) {
        if (!advancing || !(prepared || released)) return;
        // A saved binding or release supersedes the pending advance's UI update.
        cancel();
        finishWork();
      }
      if (!showPurchase(saved, readStartedAt)) return;
      if (uncertainConfirmation || !advanceOutcomeUnknown(saved)) setFailure(null);
    },
    (refusal) => {
      if (refusal.httpStatus !== 404) return account.onRefused(refusal);
      if (busy.current) {
        if (!advancing) return;
        cancel();
        finishWork();
      }
      showReadRefusal(refusal);
    },
    {
      enabled: canPoll && (uncertainConfirmation || checking || advancing || (!!purchase && purchaseNeedsStatus(purchase))),
      initialDelayMs: checking ? 0 : advancing ? 5_000 : undefined,
      acceptLateSessionRefusal: true
    }
  );

  function reportRefusal(error: unknown, id: string, operation: ReturnType<typeof begin>) {
    if (!operation.isCurrentSession()) return;
    reportBillingSessionRefusal(error, safeRequestId(error) || id, (refusal) => {
      if (operation.isCurrent() || refusal.httpStatus === 401) account.onRefused(refusal);
    });
  }

  async function readSelection(token: string, id: string, current: () => boolean) {
    const target = purchase?.purchase_intent_id ?? purchaseId;
    const startedAt = performance.now();
    const saved = target
      ? await purchaseStatus(token, target, id)
      : (await currentPurchase(token, productId, id)).purchase;
    if (!current()) return;
    if (saved) {
      if (showPurchase(saved, startedAt) && !advanceOutcomeUnknown(saved)) setFailure(null);
      return;
    }
    // An empty current read cannot settle a confirmation, even after leaving the product.
    if (state.kind === "review") return;
    setCatalogReady(false);
    const pending = pendingByProduct.current.get(productId);
    if (!pending?.isCurrentSession()) {
      setState({ kind: "none" });
      return;
    }
    let accepted: PurchaseIntentResponse;
    try {
      // Join the original POST. Only the retry button may send it again.
      accepted = await pending.request;
    } catch (error) {
      if (!current()) return;
      const uncertain = pending.frozen.submission === ReviewSubmission.Uncertain || commandOutcomeUncertain(error);
      if (!uncertain && confirmationRefused(error)) {
        settleConfirmation(productId);
        setState({ kind: "refused" });
      } else {
        setState({ ...pending.frozen, submission: uncertain ? ReviewSubmission.Uncertain : ReviewSubmission.Submitted });
      }
      setFailure({ message: uncertain ? "errors.financialPending" : `errors.${billingErrorKey(error)}`, requestId: safeRequestId(error) || pending.id });
      return;
    }
    if (!current()) return;
    // The POST completed off-screen. Its status may already have changed.
    const readStartedAt = performance.now();
    const status = await purchaseStatus(token, accepted.purchase_intent_id, id);
    if (current()) showPurchase(status, readStartedAt, accepted.purchase_intent_id);
  }

  const readInitial = useEffectEvent(readSelection);
  const rejectInitial = useEffectEvent((error: unknown, requestId: string, operation: ReturnType<typeof begin>) => {
    if (!operation.isCurrent()) return reportRefusal(error, requestId, operation);
    setState({ kind: "unavailable" });
    const refusal = purchaseReadRefusal(error, requestId);
    if (refusal) showReadRefusal(refusal);
    else setFailure({ message: "selectionUnavailable", requestId: safeRequestId(error) || requestId });
  });

  useEffect(() => {
    const hasTarget = emailVerified && (productId || purchaseId);
    const unsubscribe = subscribeToSessionChanges(() => {
      pendingByProduct.current.clear();
      setLocaleSwitchBlocked?.(false);
      if (!hasTarget) return;
      cancel();
      finishWork();
      setState({ kind: "unavailable" });
      setFailure({ message: "errors.session", requestId: "" });
    });
    if (!hasTarget) return unsubscribe;
    const operation = begin();
    const requestId = newRequestId();
    async function load() {
      if (!operation.token) throw new ApiError(401, { code: "billing_session_required" });
      await readInitial(operation.token, requestId, operation.isCurrent);
    }
    load().catch((error: unknown) => rejectInitial(error, requestId, operation));
    return () => { cancel(); unsubscribe(); };
  }, [attempt, begin, cancel, finishWork, productId, purchaseId, emailVerified, setLocaleSwitchBlocked]);

  async function run(work: (token: string, requestId: string, current: () => boolean, isCurrentSession: () => boolean) => Promise<void>, visibleFailure: Failure | null = null) {
    // Pending purchase actions can stay focusable while this guard blocks repeat activation.
    if (busy.current || !emailVerified) return;
    busy.current = true;
    poll.clearPause();
    setWork(PurchaseWork.Working);
    setFailure(visibleFailure);
    const operation = begin();
    const requestId = newRequestId();
    try {
      if (!operation.token) throw new ApiError(401, { code: "billing_session_required" });
      await work(operation.token, requestId, operation.isCurrent, operation.isCurrentSession);
    } catch (error) {
      reportRefusal(error, requestId, operation);
      if (operation.isCurrent()) setFailure({ message: `errors.${billingErrorKey(error)}`, requestId: safeRequestId(error) || requestId, readRefused });
    } finally {
      if (operation.isLatest()) {
        finishWork();
        if (!operation.isCurrent()) {
          setState({ kind: "unavailable" });
          setFailure({ message: "errors.session", requestId });
        }
      }
    }
  }

  function refresh() {
    return run(async (token, id, current) => {
      try {
        await readSelection(token, id, current);
      } catch (error) {
        const refusal = purchaseReadRefusal(error, id);
        if (current() && purchase) setBlocked(true);
        if (!refusal && !pendingAdvanceFailure) throw error;
        if (!current()) throw error;
        if (refusal) showReadRefusal(refusal);
      }
    }, pendingAdvanceFailure);
  }

  function review() {
    const version = saleVersion.current;
    return run(async (token, id, current) => {
      const startedAt = performance.now();
      const result = await currentPurchase(token, productId, id).catch((error: unknown) => {
        if (current()) {
          setCatalogReady(false);
          setState({ kind: "unavailable" });
        }
        throw error;
      });
      if (!current()) return;
      if (result.purchase) { showPurchase(result.purchase, startedAt); return; }
      if (version !== saleVersion.current) return;
      let terms: PurchaseReviewResponse;
      try {
        terms = await reviewPurchase(token, productId, id);
      } catch (error) {
        if (!current() || version !== saleVersion.current) return;
        setCatalogReady(false);
        setState({ kind: "refused" });
        throw error;
      }
      if (!current() || version !== saleVersion.current) return;
      if (!saleAvailable(productId, terms)) {
        setCatalogReady(false);
        setState({ kind: "refused" });
        return;
      }
      focusAfterStatus.current = true;
      setState({ kind: "review", review: terms, key: newRequestId(), selected: [], submission: ReviewSubmission.Draft });
    });
  }

  async function inspectCommandOutcome(token: string, id: string, current: () => boolean, commandError: unknown, purchaseId?: string) {
    const startedAt = performance.now();
    let saved: PurchaseIntentResponse | null = null;
    try {
      saved = purchaseId
        ? await purchaseStatus(token, purchaseId, id)
        : (await currentPurchase(token, productId, id)).purchase;
    } catch (error) {
      const refusal = purchaseReadRefusal(error, id);
      if (refusal) {
        if (!current()) throw error;
        showReadRefusal(refusal);
        return;
      }
    }
    if (!current()) return;
    if (saved && hasMixedHoldStatus(saved)) saved = null;
    if (saved && !showPurchase(saved, startedAt, purchaseId)) return;
    // A saved intent proves confirmation. Advance also needs evidence of preparation.
    const pending = purchaseId ? advanceOutcomeUnknown(saved) : !saved;
    setFailure(pending ? { message: "errors.financialPending", requestId: safeRequestId(commandError) || id } : null);
  }

  async function prepare(token: string, purchase: PurchaseIntentResponse, id: string, current: () => boolean) {
    const startedAt = performance.now();
    setWork(PurchaseWork.Advancing);
    let result: PurchaseIntentResponse;
    try {
      result = await advancePurchase(token, purchase.purchase_intent_id, id);
    } catch (error) {
      if (!advanceOutcomeUncertain(error)) throw error;
      if (current()) await inspectCommandOutcome(token, id, current, error, purchase.purchase_intent_id);
      return;
    }
    if (!current() || !showPurchase(result, startedAt, purchase.purchase_intent_id)) return;
    if (!advanceOutcomeUnknown(result)) setFailure(null);
  }

  function confirm() {
    if (state.kind !== "review" || !state.review.documents.length || state.selected.length !== state.review.documents.length) return;
    const frozen = state;
    return run(async (token, id, current, isCurrentSession) => {
      const startedAt = performance.now();
      if (frozen.submission === ReviewSubmission.Draft) setState({ ...frozen, submission: ReviewSubmission.Submitted });
      let result: PurchaseIntentResponse;
      try {
        const request = confirmPurchase(token, {
          product_id: productId, revision_id: frozen.review.revision_id,
          expected_fingerprint: frozen.review.expected_fingerprint,
          expected_technical_terms_digest: frozen.review.expected_technical_terms_digest,
          documents: frozen.review.documents.map(({ document_version_id, acceptance_text_hash }) => ({ document_version_id, acceptance_text_hash }))
        }, frozen.key, id);
        pendingByProduct.current.set(productId, { frozen, request, id, isCurrentSession });
        setLocaleSwitchBlocked?.(true);
        result = await request;
      } catch (error) {
        if (!current() && isCurrentSession() && confirmationRefused(error) && frozen.submission !== ReviewSubmission.Uncertain) {
          settleConfirmation(productId, id);
        }
        if (current() && confirmationRefused(error)) {
          if (frozen.submission === ReviewSubmission.Uncertain) {
            // A refusal of this retry cannot settle an earlier lost response.
            await inspectCommandOutcome(token, id, current, error);
            return;
          }
          settleConfirmation(productId);
          focusAfterStatus.current = true;
          setCatalogReady(false);
          setState({ kind: "refused" });
        } else if (current() && ["purchase_scope_occupied", "purchase_idempotency_conflict"].includes(apiErrorCode(error) ?? "")) {
          try {
            const readStartedAt = performance.now();
            const existing = await currentPurchase(token, productId, id);
            if (current() && existing.purchase) {
              showPurchase(existing.purchase, readStartedAt);
              return;
            }
          } catch (readError) {
            const refusal = purchaseReadRefusal(readError, id);
            if (refusal) {
              if (!current()) throw readError;
              showReadRefusal(refusal);
              return;
            }
            // Preserve the original conflict and request ID on a temporary failure.
          }
        } else if (current() && commandOutcomeUncertain(error)) {
          // Freeze the original key and consent until the accepted intent is found.
          setState({ ...frozen, submission: ReviewSubmission.Uncertain });
          await inspectCommandOutcome(token, id, current, error);
          return;
        }
        throw error;
      }
      if (!current()) {
        if (isCurrentSession() && result.product_id === productId && result.accepted.product_id === productId && !hasMixedHoldStatus(result)) {
          settleConfirmation(productId, id);
        }
        return;
      }
      if (!showPurchase(result, startedAt)) return;
      if (result.state === "created" || result.state === "preparing" || result.state === "awaiting_external_result") await prepare(token, result, id, current);
    });
  }

  function recheckPayment() {
    // Only a status check can overlap an eligible payment. Its older result
    // cannot settle a tariff refusal received after that check began.
    busy.current = false;
    setBlocked(true);
    void refresh();
  }

  return {
    state, setState, failure, working, readRefused, blocked, checking,
    purchase, linked, needsRecovery, recoveryPending, oneTime, payable, released, refused, poll,
    offerAvailable, setCatalogReady, review, refresh, confirm, recheckPayment,
    restart: () => setAttempt((count) => count + 1),
    resume: () => purchase && run((token, id, current) => prepare(token, purchase, id, current), pendingAdvanceFailure),
    reviewPanel, confirmButton, refreshButton, resumeButton
  };
}

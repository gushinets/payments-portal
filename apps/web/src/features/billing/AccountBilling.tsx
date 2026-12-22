"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { Link } from "@/i18n/navigation";
import { advancePurchase, purchaseStatus } from "@/shared/api/purchases";
import { subscribeToSessionChanges, useSessionOperation } from "@/shared/session/use-session-operation";
import { advanceOutcomeUncertain, billingErrorKey, billingSessionRefusal, newRequestId, purchaseReadRefusal, reportBillingSessionRefusal, safeRequestId, type BillingErrorKey, type PurchaseReadRefusal } from "./errors";
import { claimPaymentOpening } from "./payment-opening";
import { useAccountPurchases } from "./use-account-purchases";
import { WidgetStatus, useBillingWidget } from "./use-billing-widget";
import { purchaseCanPay, purchaseNeedsStatus, purchaseReleased, usePurchaseStatusPoll } from "./use-purchase-status-poll";
import { WidgetView } from "./WidgetView";
import { usePaidAccess } from "./use-paid-access";
import { FirstPackageSummary, PaidProductAccess } from "./PaidProductAccess";
import { PaidProductUsage } from "./PaidProductUsage";
import { usePaidUsage } from "./use-paid-usage";
import { PaidReadStatus } from "./use-paid-read";
import { FirstPackageStatus, useFirstPackageWait } from "./use-first-package-wait";

type SelectionState =
  | { status: "loading" }
  | { status: "ready"; openPayment?: () => boolean }
  | { status: "error"; requestId: string; message?: PurchaseReadRefusal["message"]; sessionRefused?: boolean };

type AccountBillingProps = { userId: string; emailVerified: boolean; initialPurchaseId?: string };

export function AccountBilling(props: AccountBillingProps) {
  return <Cabinet key={`${props.userId}:${props.emailVerified}:${props.initialPurchaseId ?? ""}`} {...props} />;
}

function Cabinet({ userId, emailVerified, initialPurchaseId }: AccountBillingProps) {
  const t = useTranslations("Account.products");
  const b = useTranslations("Billing");
  const p = useTranslations("Purchase");
  const a = useTranslations("Account.products.paid");
  const { begin, cancel } = useSessionOperation();
  const visit = useRef(Symbol());
  const billingSection = useRef<HTMLElement>(null);
  const paymentNotice = useRef<HTMLDivElement>(null);
  const packageSummary = useRef<HTMLDivElement>(null);
  const automaticPaymentId = useRef<string | undefined>(undefined);
  const focusBeforeStatusChange = useRef<Element | null>(null);
  const retrySessionButton = useRef<HTMLButtonElement>(null);
  const paymentButton = useRef<HTMLButtonElement>(null);
  const purchaseSelector = useRef<HTMLSelectElement>(null);
  const releasedProductLink = useRef<HTMLAnchorElement>(null);
  // undefined permits a visible single-purchase default; null explicitly selects account viewing.
  const [selectedId, setSelectedId] = useState<string | null | undefined>(initialPurchaseId);
  const [selectionState, setSelectionState] = useState<SelectionState>({ status: initialPurchaseId && emailVerified ? "loading" : "ready" });
  const [recoveryPending, setRecoveryPending] = useState(false);
  const [recoveryFailure, setRecoveryFailure] = useState<{ error: BillingErrorKey; requestId: string }>();
  const sessionRefused = selectionState.status === "error" && selectionState.sessionRefused === true;
  const canRead = emailVerified && !sessionRefused;
  const rememberFocus = useCallback(() => {
    const focused = document.activeElement;
    if (focused !== document.body) focusBeforeStatusChange.current = focused;
  }, []);
  const continueLinkRef = useCallback((link: HTMLAnchorElement | null) => {
    if (!link) return;
    // Capture focus while React detaches the link, before removing it from the DOM.
    return () => {
      if (document.activeElement === link) rememberFocus();
    };
  }, [rememberFocus]);
  const applyRefusal = useCallback(({ httpStatus, message, requestId }: PurchaseReadRefusal) => {
    cancel();
    if (initialPurchaseId) claimPaymentOpening(initialPurchaseId, userId, visit.current)?.();
    const sessionRefused = httpStatus === 401 || httpStatus === 403;
    if (sessionRefused) rememberFocus();
    // A concurrent selection failure cannot restore a refused cabinet session.
    setSelectionState((previous) => previous.status === "error" && previous.sessionRefused
      ? previous : { status: "error", message, requestId, sessionRefused });
  }, [cancel, initialPurchaseId, rememberFocus, userId]);
  const widget = useBillingWidget(userId, emailVerified, applyRefusal);
  const { open: openWidget, close: closeWidget } = widget;
  const handleRefusal = useCallback((refusal: PurchaseReadRefusal) => {
    applyRefusal(refusal);
    if (refusal.httpStatus === 401 || refusal.httpStatus === 403) closeWidget();
  }, [applyRefusal, closeWidget]);
  const purchases = useAccountPurchases(canRead, handleRefusal);
  const { applyStatus } = purchases;
  const { wait, start: startWait, onReturn, confirm, clear: clearWait } = useFirstPackageWait();
  const openPaymentWidget = useCallback((purchaseId: string, productId: string) => {
    void openWidget(purchaseId, () => startWait(purchaseId, productId));
  }, [openWidget, startWait]);
  const selectedWait = canRead && wait && selectedId === wait.purchaseId && selectionState.status !== "error"
    && !purchases.paymentSelectionLost(wait.purchaseId, wait.productId, wait.openedAt) ? wait : undefined;
  const paymentWidgetOpen = widget.state.status === WidgetStatus.Open && widget.state.target !== null;
  const paid = usePaidAccess(canRead, handleRefusal, paymentWidgetOpen, purchases.observeAccess, selectedWait && {
    openedAt: selectedWait.openedAt,
    fastUntil: selectedWait.status === FirstPackageStatus.Waiting ? selectedWait.deadline : undefined,
    onReturn,
  });
  const usage = usePaidUsage(canRead, handleRefusal);
  const currentPaid = paid.state.status === PaidReadStatus.Ready ? paid.state : undefined;
  const progress = selectedWait && currentPaid?.data.products.find((item) =>
    item.product_id === selectedWait.productId)?.purchase_progress;
  const packageAllowances = selectedWait && currentPaid && progress?.status === "confirmed_package"
    && progress.purchase_intent_id === selectedWait.purchaseId
    && currentPaid.data.grants.some((grant) => grant.product_id === selectedWait.productId)
    ? currentPaid.data.allowances.filter((item) => item.product_id === selectedWait.productId) : [];
  const packageConfirmed = packageAllowances.length > 0;
  const sessionLost = paid.state.status === PaidReadStatus.Unavailable && paid.state.sessionLost;
  const anotherCurrentPurchase = selectedWait && currentPaid && currentPaid.startedAt >= selectedWait.openedAt
    && progress?.status === "waiting_for_first_package" && progress.purchase_intent_id !== selectedWait.purchaseId;
  const summaryWait = sessionLost || anotherCurrentPurchase ? undefined : selectedWait;
  const packageStatus = packageConfirmed ? FirstPackageStatus.Confirmed
    : summaryWait?.status === FirstPackageStatus.Confirmed ? undefined : summaryWait?.status;

  useEffect(() => {
    if (wait && (!selectedWait || sessionLost || anotherCurrentPurchase)) clearWait();
    else if (selectedWait && packageConfirmed) confirm(selectedWait.openedAt);
  }, [anotherCurrentPurchase, clearWait, confirm, packageConfirmed, selectedWait, sessionLost, wait]);

  useEffect(() => {
    if (!initialPurchaseId || !canRead) return;
    const consumeOpening = claimPaymentOpening(initialPurchaseId, userId, visit.current);
    const operation = begin();
    const requestId = newRequestId();
    async function load(purchaseId: string) {
      if (!operation.token) throw new Error("session_required");
      const readStartedAt = performance.now();
      const result = await purchaseStatus(operation.token, purchaseId, requestId);
      if (operation.isCurrent()) {
        if (result.purchase_intent_id === purchaseId) applyStatus(result, readStartedAt);
        if (result.purchase_intent_id !== purchaseId || (!result.scope_held && !purchaseReleased(result))) {
          consumeOpening?.();
          setSelectionState({ status: "error", requestId });
          return;
        }
        const payable = purchaseCanPay(result);
        if (!payable) consumeOpening?.();
        setSelectionState({ status: "ready", openPayment: payable ? consumeOpening : undefined });
      }
    }
    void load(initialPurchaseId).catch((error: unknown) => {
      const refusal = purchaseReadRefusal(error, requestId);
      if (refusal) {
        if (operation.isCurrent()) {
          handleRefusal(refusal);
        } else if (refusal.httpStatus === 401 && operation.isCurrentSession()) {
          reportBillingSessionRefusal(error, refusal.requestId, handleRefusal);
        }
        return;
      }
      if (!operation.isCurrent()) return;
      consumeOpening?.();
      setSelectionState({ status: "error", requestId: safeRequestId(error) || requestId });
    });
    return cancel;
  }, [applyStatus, begin, cancel, canRead, handleRefusal, initialPurchaseId, userId]);

  useEffect(() => subscribeToSessionChanges(() => {
    cancel();
    setRecoveryPending(false);
    setRecoveryFailure(undefined);
    clearWait();
    setSelectedId(null);
    setSelectionState({ status: "error", requestId: "" });
  }), [cancel, clearWait]);

  const directPurchase = initialPurchaseId ? purchases.findPurchase(initialPurchaseId) : undefined;
  const options = directPurchase
    ? [directPurchase, ...purchases.items.filter((item) => item.purchase_intent_id !== directPurchase.purchase_intent_id)]
    : purchases.items;
  const defaultPurchase = purchases.status === "ready" && !purchases.cursor && purchases.items.length === 1 ? purchases.items[0] : undefined;
  const selection = selectedId === undefined ? defaultPurchase : options.find((item) => item.purchase_intent_id === selectedId);
  const selectionId = selection?.purchase_intent_id;
  const released = selectionState.status === "ready" && selectedId ? purchases.findReleasedPurchase(selectedId) : undefined;
  const selectionBlocked = selectionState.status !== "ready" || (!!selectedId && !selection);
  const checking = selection?.checking === true;
  const canPay = !selectionBlocked && purchaseCanPay(selection) && !checking;
  const canRecover = !selectionBlocked && selection?.state === "manual_review" && !checking;
  const widgetStatus = widget.state.status;
  const widgetOpen = widgetStatus === WidgetStatus.Open;
  const paymentTarget = "target" in widget.state ? widget.state.target : null;
  const paymentPurchaseId = "purchaseId" in widget.state ? widget.state.purchaseId : undefined;
  const paymentUnavailable = paymentPurchaseId !== undefined && (
    selectionState.status === "error" || selectionId !== paymentPurchaseId || (!checking && !purchaseCanPay(selection))
  );

  useLayoutEffect(() => {
    if (released) {
      automaticPaymentId.current = undefined;
      claimPaymentOpening(released.purchase_intent_id, userId, visit.current)?.();
    }
    if (paymentUnavailable) {
      if (billingSection.current?.contains(document.activeElement)) rememberFocus();
      closeWidget();
      return;
    }
    const focused = focusBeforeStatusChange.current;
    focusBeforeStatusChange.current = null;
    if (
      focused &&
      document.activeElement === document.body &&
      (!focused.isConnected || focused.matches(":disabled"))
    ) {
      const target = sessionRefused ? retrySessionButton.current
        : released ? releasedProductLink.current
        : canPay && !widget.loading ? paymentButton.current : purchaseSelector.current;
      target?.focus();
    }
  });

  useLayoutEffect(() => {
    const purchaseId = automaticPaymentId.current;
    if (!purchaseId || widgetStatus === WidgetStatus.Bootstrapping) return;
    automaticPaymentId.current = undefined;
    const notice = paymentNotice.current;
    if (notice && !paymentUnavailable && paymentTarget?.purchase_intent_id === purchaseId) {
      // The sticky navigation can wrap, so account for its live height.
      const navigationBottom = document.querySelector(".top-nav")?.getBoundingClientRect().bottom ?? 0;
      notice.style.scrollMarginTop = `${Math.max(0, navigationBottom)}px`;
      notice.scrollIntoView({ behavior: "instant", block: "nearest" });
    }
  }, [paymentTarget, paymentUnavailable, widgetStatus]);

  const summaryOpening = summaryWait?.openedAt;
  useLayoutEffect(() => {
    const summary = packageSummary.current;
    if (summaryOpening === undefined || !summary) return;
    const navigation = document.querySelector(".top-nav");
    function positionSummary() {
      summary?.style.setProperty("--billing-summary-top", `${navigation?.getBoundingClientRect().bottom ?? 0}px`);
    }
    positionSummary();
    summary.scrollIntoView?.({ behavior: "instant", block: "nearest" });
    if (!navigation || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(positionSummary);
    observer.observe(navigation);
    return () => observer.disconnect();
  }, [summaryOpening]);

  useEffect(() => {
    if (!checking && selectionState.status === "ready" && selectionState.openPayment?.() && canPay && selection && selectionId === initialPurchaseId) {
      billingSection.current?.scrollIntoView({ behavior: "instant", block: "start" });
      automaticPaymentId.current = selectionId;
      openPaymentWidget(selection.purchase_intent_id, selection.product_id);
    }
  }, [canPay, checking, initialPurchaseId, openPaymentWidget, selection, selectionId, selectionState]);

  const statusTarget = canRead && !selectionBlocked ? selection : undefined;
  const needsReason = statusTarget?.state === "manual_review" && statusTarget.one_time_payment_ready === false && statusTarget.reason === undefined;
  const paymentConflict = statusTarget?.one_time_payment_ready && widget.state.status === WidgetStatus.Error && widget.state.message === "purchaseConflict";
  const poll = usePurchaseStatusPoll(
    statusTarget,
    undefined,
    (result, startedAt) => {
      if (result.purchase_intent_id !== statusTarget?.purchase_intent_id) return;
      if (purchaseReleased(result) && billingSection.current?.contains(document.activeElement)) rememberFocus();
      applyStatus(result, startedAt);
    },
    handleRefusal,
    {
      enabled: statusTarget !== undefined && (checking || needsReason || purchaseNeedsStatus(statusTarget)),
      initialDelayMs: checking || needsReason || paymentConflict ? 0 : undefined,
      acceptLateSessionRefusal: true
    }
  );
  const paidOnlyProducts = [...new Set([
    ...(paid.state.status === PaidReadStatus.Ready ? [...paid.state.data.grants, ...paid.state.data.products].map((item) => item.product_id) : []),
    ...(usage.state.status === PaidReadStatus.Ready ? usage.state.data.items.map((item) => item.product_id) : []),
  ])].filter((id) => !purchases.items.some((item) => item.product_id === id));

  function refreshPaid(widgetClosed = false) {
    purchases.refresh();
    void paid.refresh({ afterCurrent: true, background: widgetClosed && !!summaryWait, coalesce: widgetClosed && !!summaryWait });
    void usage.refresh();
  }

  function choose(id: string) {
    automaticPaymentId.current = undefined;
    cancel();
    widget.close();
    poll.clearPause();
    setRecoveryPending(false);
    setRecoveryFailure(undefined);
    if (id !== selectedId) clearWait();
    setSelectedId(id || null);
    setSelectionState({ status: "ready" });
  }

  function manage(id: string, productId: string) {
    choose(id);
    billingSection.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    openPaymentWidget(id, productId);
  }

  function openSelected() {
    automaticPaymentId.current = undefined;
    // Freeze explicit account viewing if inventory finishes after this click.
    setSelectedId(selection?.purchase_intent_id ?? null);
    if (selection) openPaymentWidget(selection.purchase_intent_id, selection.product_id);
    else void openWidget();
  }

  async function recoverSelected() {
    if (!canRecover || !selectionId || recoveryPending) return;
    const operation = begin();
    const requestId = newRequestId();
    const startedAt = performance.now();
    setSelectedId(selectionId);
    setRecoveryPending(true);
    setRecoveryFailure(undefined);

    function applyRecoveryStatus(result: Awaited<ReturnType<typeof purchaseStatus>>, readStartedAt: number) {
      if (!operation.isCurrent() || result.purchase_intent_id !== selectionId ||
        (!result.scope_held && !purchaseReleased(result))) return false;
      const changed = result.state !== "manual_review";
      if (changed && billingSection.current?.contains(document.activeElement)) rememberFocus();
      applyStatus(result, readStartedAt);
      return changed;
    }

    try {
      if (!operation.token) throw new Error("session_required");
      const result = await advancePurchase(operation.token, selectionId, requestId);
      applyRecoveryStatus(result, startedAt);
    } catch (error) {
      const id = safeRequestId(error) || requestId;
      const refusal = billingSessionRefusal(error, id);
      if (refusal) {
        if (operation.isCurrent() || (refusal.httpStatus === 401 && operation.isCurrentSession())) {
          handleRefusal(refusal);
        }
        return;
      }
      if (!operation.isCurrent()) return;
      if (operation.token && advanceOutcomeUncertain(error)) {
        try {
          const readStartedAt = performance.now();
          const saved = await purchaseStatus(operation.token, selectionId, requestId);
          if (applyRecoveryStatus(saved, readStartedAt)) return;
        } catch (readError) {
          const readRefusal = purchaseReadRefusal(readError, requestId);
          if (readRefusal) {
            if (operation.isCurrent()) {
              handleRefusal(readRefusal);
            } else if (readRefusal.httpStatus === 401 && operation.isCurrentSession()) {
              reportBillingSessionRefusal(readError, readRefusal.requestId, handleRefusal);
            }
            return;
          }
        }
      }
      if (operation.isCurrent()) setRecoveryFailure({ error: billingErrorKey(error), requestId: id });
    } finally {
      if (operation.isLatest()) setRecoveryPending(false);
    }
  }

  return <>
    <section ref={billingSection} id="billing" className="account-products-panel account-billing-panel" aria-label={b("title")}>
      <h2>{b("title")}</h2>
      <p className="card-copy">{b("description")}</p>
      {!emailVerified && <p className="card-copy">{b("verificationRequired")}</p>}
      {emailVerified && <div className="billing-selection">
        {!sessionRefused && <>
          <label htmlFor="billing-purchase">{b("selectedPurchase")}</label>
          <select ref={purchaseSelector} id="billing-purchase" value={released ? "choose-view" : selection?.purchase_intent_id ?? selectedId ?? ""} disabled={selectionState.status === "loading"} onChange={(event) => choose(event.target.value)}>
            {released && <option value="choose-view" disabled>{b("chooseView")}</option>}
            <option value="">{b("accountView")}</option>
            {selectionBlocked && selectedId && !selection && !released && <option value={selectedId}>{selectionState.status === "loading" ? p("loading") : b("selectionUnavailable")}</option>}
            {options.map((item) => <option key={item.purchase_intent_id} value={item.purchase_intent_id}>{b("purchaseOption", { product: item.product_id, id: item.purchase_intent_id })}</option>)}
          </select>
        </>}
        {selectionState.status === "loading" && <p role="status">{p("loading")}</p>}
        {selectionBlocked && !released && selectionState.status !== "loading" && <div className="notice error" role="alert">
          <p>{b((selectionState.status === "error" ? selectionState.message : undefined) ?? "selectionUnavailable")}</p>
          {selectionState.status === "error" && selectionState.requestId && <p>{b("requestId", { id: selectionState.requestId })}</p>}
          {sessionRefused && <button ref={retrySessionButton} className="btn-secondary" type="button" onClick={() => window.location.reload()}>{p("retry")}</button>}
        </div>}
        {released && <div className="notice">
          <p role="status">{p(`states.${released.state}`)}</p>
          <p>{p("reference", { id: released.purchase_intent_id })}</p>
          <Link ref={releasedProductLink} href={`/products/${encodeURIComponent(released.product_id)}`}>{t("detailAction")}</Link>
        </div>}
        {!sessionRefused && selection && <p className="billing-selected-product">{b("selectedProduct", { product: selection.product_id })}</p>}
        {!selectionBlocked && checking && !poll.paused && <p role="status">{p("loading")}</p>}
        {poll.paused && <p role="status">{p("statusPollingPaused")}</p>}
        {canRecover && <>
          <p role="status">{p(recoveryPending ? "working" : "states.manual_review")}</p>
          <button className="btn-primary" type="button" aria-disabled={recoveryPending} onClick={() => void recoverSelected()}>{p("recover")}</button>
          {recoveryFailure && <div className="notice error" role="alert">
            <p>{b(`errors.${recoveryFailure.error}`)}</p>
            <p>{b("requestId", { id: recoveryFailure.requestId })}</p>
          </div>}
        </>}
        {!selectionBlocked && selection && !canPay && !(selection.state === "linked" && selection.one_time_payment_ready === false) &&
          <p>{!checking && b("preparationRequired")} <Link ref={continueLinkRef} href={`/products/${encodeURIComponent(selection.product_id)}`}>{p("continue")}</Link></p>}
      </div>}
      <div aria-live="polite">
        {paymentTarget && !paymentUnavailable && <div ref={paymentNotice} className="notice">
          <p>{b("paymentTarget", { agreement: paymentTarget.agreement_reference, seller: paymentTarget.seller_reference })}</p>
          <p>{b("paymentTargetNote")}</p>
        </div>}
      </div>
      <FirstPackageSummary ref={packageSummary} status={summaryWait && packageStatus} productId={summaryWait?.productId} allowances={packageAllowances} />
      {!released && <button ref={paymentButton} className="btn-primary" type="button" aria-describedby={widgetOpen ? "billing-refresh-hint" : undefined} disabled={!emailVerified || selectionBlocked || (!!selection && !canPay) || widget.loading} onClick={openSelected}>
        {widget.loading ? b("loading") : widgetOpen ? b("refresh") : canPay ? b("pay") : b("open")}
      </button>}
      {widgetOpen && !paymentUnavailable && <p id="billing-refresh-hint" className="card-copy">{b("refreshHint")}</p>}
      {!released && <WidgetView widget={widget} onClose={() => refreshPaid(true)} />}
    </section>
    {!sessionRefused && <section className="account-products-panel" aria-label={t("title")}>
      <div className="account-products-heading">
        <h2>{t("title")}</h2>
        <p className="card-copy">{t("description")}</p>
        <div className="account-products-actions">
          <Link className="btn-secondary" href="/products">{t("allProducts")}</Link>
          {emailVerified && <button className="btn-secondary" type="button" onClick={() => refreshPaid()} disabled={paid.state.status === PaidReadStatus.Loading}>{a("refresh")}</button>}
        </div>
      </div>
      {emailVerified && paid.state.status === PaidReadStatus.Unavailable && <div className="notice error" role="alert">
        <p>{a(paid.state.deadlinePending ? "deadlinePending" : "unavailable")}</p>
        {paid.state.requestId && <p>{b("requestId", { id: paid.state.requestId })}</p>}
      </div>}
      {emailVerified && paid.state.status === PaidReadStatus.Ready && paid.state.data.evidence_complete && !paid.state.data.products.length && !paid.state.data.grants.length && <p className="card-copy">{a("empty")}</p>}
      {purchases.status === "loading" && <p role="status">{t("loading")}</p>}
      {purchases.status === "error" && <div className="notice error" role="alert">
        <p>{t("unavailable")}</p>
        {purchases.requestId && <p>{b("requestId", { id: purchases.requestId })}</p>}
        <button className="btn-secondary" type="button" onClick={purchases.retry}>{p("retry")}</button>
      </div>}
      {purchases.status === "ready" && !purchases.items.length && <p className="card-copy">{t("empty")}</p>}
      <div className="account-products-grid">
        {purchases.items.map((item) => <article className="account-product-card" key={item.purchase_intent_id}>
          <div className="account-product-heading"><h3><Link href={`/products/${encodeURIComponent(item.product_id)}`}>{item.product_id}</Link></h3></div>
          {!item.checking && <p className="card-copy">{item.state === "linked"
            ? item.one_time_payment_ready === false ? p("oneTimePackage") : t("prepared")
            : t("pending")}</p>}
          {emailVerified && <PaidProductAccess
            productId={item.product_id}
            paid={paid}
            packageStatus={summaryWait?.purchaseId === item.purchase_intent_id ? packageStatus : undefined}
          />}
          {emailVerified && <PaidProductUsage productId={item.product_id} usage={usage} />}
          <div className="account-product-actions">
            <Link className="btn-secondary" href={`/products/${encodeURIComponent(item.product_id)}`}>{t("detailAction")}</Link>
            {purchaseCanPay(item) && !item.checking
              ? <button className="btn-secondary" type="button" disabled={!emailVerified} onClick={() => manage(item.purchase_intent_id, item.product_id)}>
                {item.one_time_payment_ready ? b("pay") : p("manage")}
              </button>
              : !(item.state === "linked" && item.one_time_payment_ready === false) &&
                <Link ref={item.purchase_intent_id === selectionId ? continueLinkRef : undefined} className="btn-secondary" href={`/products/${encodeURIComponent(item.product_id)}`}>{p("continue")}</Link>}
          </div>
        </article>)}
        {paidOnlyProducts.map((id) => <article className="account-product-card" key={id}>
          <div className="account-product-heading"><h3><Link href={`/products/${encodeURIComponent(id)}`}>{id}</Link></h3></div>
          <PaidProductAccess productId={id} paid={paid} />
          <PaidProductUsage productId={id} usage={usage} />
          <Link className="btn-secondary" href={`/products/${encodeURIComponent(id)}`}>{t("detailAction")}</Link>
        </article>)}
      </div>
      {purchases.cursor && <button className="btn-secondary" type="button" disabled={purchases.status === "loading"} onClick={() => void purchases.load(purchases.cursor!)}>{t("loadMore")}</button>}
    </section>}
  </>;
}

"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { Link } from "@/i18n/navigation";
import { CatalogPreviewClient } from "@/shared/catalog/CatalogPreviewClient";
import type { CheckoutTarget } from "@/shared/config/checkout";
import { isCommercialProduct } from "@/shared/config/products";
import { subscribeToSessionChanges } from "@/shared/session/use-session-operation";
import { CheckoutPanel } from "./CheckoutPanel";
import type { PurchaseReadRefusal } from "./errors";
import { useCheckout } from "./use-checkout";
import { useAccountPurchases } from "./use-account-purchases";
import { WidgetStatus, useBillingWidget } from "./use-billing-widget";
import { purchaseCanPay } from "./use-purchase-status-poll";
import { WidgetView } from "./WidgetView";
import { usePaidAccess } from "./use-paid-access";
import { FirstPackageSummary, PaidProductAccess } from "./PaidProductAccess";
import { PaidProductUsage } from "./PaidProductUsage";
import { usePaidUsage } from "./use-paid-usage";
import { PaidReadStatus } from "./use-paid-read";
import { FirstPackageStatus, useFirstPackageWait } from "./use-first-package-wait";

type AccountBillingProps = {
  userId: string;
  emailVerified: boolean;
  target?: CheckoutTarget;
  onNavigate?: (target: CheckoutTarget, replace: boolean) => void;
};

export function AccountBilling(props: AccountBillingProps) {
  return <Cabinet key={`${props.userId}:${props.emailVerified}`} {...props} />;
}

function Cabinet({ userId, emailVerified, target, onNavigate }: AccountBillingProps) {
  const account = useTranslations("Account");
  const t = useTranslations("Account.products");
  const b = useTranslations("Billing");
  const p = useTranslations("Purchase");
  const catalog = useTranslations("CatalogPreview");
  const a = useTranslations("Account.products.paid");
  const billingSection = useRef<HTMLElement>(null);
  const paymentNotice = useRef<HTMLDivElement>(null);
  const packageSummary = useRef<HTMLDivElement>(null);
  const openingId = useRef<string | undefined>(undefined);
  const focusBeforeStatusChange = useRef<Element | null>(null);
  const retrySessionButton = useRef<HTMLButtonElement>(null);
  const paymentButton = useRef<HTMLButtonElement>(null);
  const purchaseSelector = useRef<HTMLSelectElement>(null);
  const releasedProductLink = useRef<HTMLAnchorElement>(null);
  const [local, setLocal] = useState<CheckoutTarget>(target ?? { kind: "plain" });
  const choice = onNavigate && target ? target : local;
  const [sessionRefused, setSessionRefused] = useState<PurchaseReadRefusal>();
  const canRead = emailVerified && !sessionRefused;
  const rememberFocus = useCallback(() => {
    const focused = document.activeElement;
    if (focused !== document.body) focusBeforeStatusChange.current = focused;
  }, []);
  const applyRefusal = useCallback((refusal: PurchaseReadRefusal) => {
    rememberFocus();
    setSessionRefused((previous) => previous ?? refusal);
  }, [rememberFocus]);
  const widget = useBillingWidget(userId, emailVerified, applyRefusal);
  const { open: openWidget, close: closeWidget } = widget;
  const handleRefusal = useCallback((refusal: PurchaseReadRefusal) => {
    applyRefusal(refusal);
    if (refusal.httpStatus === 401 || refusal.httpStatus === 403) closeWidget();
  }, [applyRefusal, closeWidget]);
  const purchases = useAccountPurchases(canRead, handleRefusal);
  const [defaultId, setDefaultId] = useState<string>();
  if (choice.kind !== "plain" && defaultId) setDefaultId(undefined);
  if (choice.kind === "plain" && !defaultId && purchases.status === "ready" && !purchases.cursor && purchases.items.length === 1) {
    setDefaultId(purchases.items[0].purchase_intent_id);
  }
  const productId = choice.kind === "product" ? choice.productId : "";
  const purchaseId = choice.kind === "purchase" ? choice.purchaseId : choice.kind === "plain" ? defaultId : undefined;
  const checkout = useCheckout({
    productId, purchaseId, emailVerified: canRead,
    account: { purchases, onRefused: handleRefusal, paymentButton, releasedLink: releasedProductLink }
  });
  const { purchase, released, checking, readRefused } = checkout;
  const selectedId = purchase?.purchase_intent_id ?? purchaseId;
  const selection = selectedId ? purchases.findPurchase(selectedId) : undefined;
  const hasTarget = !!(purchaseId || productId);
  const invalid = choice.kind === "invalid";
  const loading = hasTarget && checkout.state.kind === "loading";
  const canPay = canRead && !!checkout.payable && !checkout.working;
  const accountView = !hasTarget && !invalid;
  const settledId = productId && !checkout.working ? purchase?.purchase_intent_id : undefined;
  useEffect(() => {
    if (settledId) onNavigate?.({ kind: "purchase", purchaseId: settledId, notice: choice.notice }, true);
  }, [choice.notice, onNavigate, settledId]);

  const { wait, start: startWait, onReturn, confirm, clear: clearWait } = useFirstPackageWait();
  const selectedWait = canRead && wait && selectedId === wait.purchaseId && !readRefused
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

  useEffect(() => subscribeToSessionChanges(() => {
    clearWait();
    setSessionRefused({ message: "errors.session", httpStatus: 401, requestId: "", readRefused: true });
  }), [clearWait]);

  useEffect(() => {
    if (choice.kind === "plain") return;
    // When revisiting a cached deep link, Next can append the link's hash
    // to the same hash from the initial URL. Keep this history entry intact.
    if (window.location.hash === "#billing#billing") {
      window.history.replaceState(window.history.state, "", "#billing");
    }
    if (window.location.hash === "#billing") {
      billingSection.current?.scrollIntoView?.({ behavior: "instant", block: "start" });
    }
  }, [choice]);

  const widgetStatus = widget.state.status;
  const widgetOpen = widgetStatus === WidgetStatus.Open;
  const paymentTarget = "target" in widget.state ? widget.state.target : null;
  const paymentPurchaseId = "purchaseId" in widget.state ? widget.state.purchaseId : undefined;
  const paymentUnavailable = paymentPurchaseId === undefined
    ? !accountView && (widgetOpen || widget.loading)
    : !canRead || readRefused || released || selectedId !== paymentPurchaseId || (!checking && !purchaseCanPay(purchase));

  useLayoutEffect(() => {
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
    const purchaseId = openingId.current;
    if (!purchaseId || widgetStatus === WidgetStatus.Bootstrapping) return;
    openingId.current = undefined;
    const notice = paymentNotice.current;
    if (notice && !paymentUnavailable && paymentTarget?.purchase_intent_id === purchaseId) {
      // The sticky navigation can wrap, so account for its live height.
      const navigationBottom = document.querySelector(".top-nav")?.getBoundingClientRect().bottom ?? 0;
      notice.style.scrollMarginTop = `${Math.max(0, navigationBottom)}px`;
      notice.scrollIntoView?.({ behavior: "instant", block: "nearest" });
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

  const paidOnlyProducts = [...new Set([
    ...(paid.state.status === PaidReadStatus.Ready ? [...paid.state.data.grants, ...paid.state.data.products].map((item) => item.product_id) : []),
    ...(usage.state.status === PaidReadStatus.Ready ? usage.state.data.items.map((item) => item.product_id) : []),
  ])].filter((id) => !purchases.items.some((item) => item.product_id === id));

  function refreshPaid(widgetClosed = false) {
    purchases.refresh();
    void paid.refresh({ afterCurrent: true, background: widgetClosed && !!summaryWait, coalesce: widgetClosed && !!summaryWait });
    void usage.refresh();
  }

  function choose(next: CheckoutTarget) {
    openingId.current = undefined;
    widget.close();
    checkout.poll.clearPause();
    if (next.kind !== "purchase" || next.purchaseId !== selectedId) clearWait();
    if (next.kind === "product" && next.productId === productId && released) checkout.restart();
    if (onNavigate) onNavigate(next, false);
    else setLocal(next);
  }

  function manage(id: string) {
    choose({ kind: "purchase", purchaseId: id });
    billingSection.current?.focus({ preventScroll: true });
    billingSection.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }

  function openSelected() {
    if (canPay && purchase) {
      const { purchase_intent_id: id, product_id: product } = purchase;
      billingSection.current?.scrollIntoView?.({ behavior: "instant", block: "start" });
      openingId.current = id;
      void openWidget(id, () => startWait(id, product), checkout.recheckPayment);
    } else if (accountView && canRead) {
      if (choice.kind === "plain") choose({ kind: "account" });
      void openWidget();
    }
  }

  const selectedProduct = purchase?.product_id ?? productId;
  const placeholder = released || invalid || (productId && !selectedId);
  return <>
    <section ref={billingSection} tabIndex={-1} id="billing" className="account-products-panel account-billing-panel" aria-label={b("title")}>
      <h2>{b("title")}</h2>
      {choice.notice && <p className="notice" role="status">{account("purchaseUnavailable")}</p>}
      <p className="card-copy">{b("description")}</p>
      {!emailVerified && <p className="card-copy">{b("verificationRequired")}</p>}
      {emailVerified && <div className="billing-selection">
        {sessionRefused ? <div className="notice error" role="alert">
          <p>{b(sessionRefused.message)}</p>
          {sessionRefused.requestId && <p>{b("requestId", { id: sessionRefused.requestId })}</p>}
          <button ref={retrySessionButton} className="btn-secondary" type="button" onClick={() => window.location.reload()}>{p("retry")}</button>
        </div> : <>
          <label htmlFor="billing-purchase">{b("selectedPurchase")}</label>
          <select ref={purchaseSelector} id="billing-purchase" value={placeholder ? "choose-view" : selectedId ?? ""}
            disabled={loading} onChange={({ target: { value } }) =>
              choose(value ? { kind: "purchase", purchaseId: value } : { kind: "account" })}>
            {placeholder && <option value="choose-view" disabled>{productId && !released ? productId : b("chooseView")}</option>}
            <option value="">{b("accountView")}</option>
            {selectedId && !selection && !released && <option value={selectedId}>{loading ? p("loading") : b("selectionUnavailable")}</option>}
            {purchases.items.map((item) => <option key={item.purchase_intent_id} value={item.purchase_intent_id}>{b("purchaseOption", { product: item.product_id, id: item.purchase_intent_id })}</option>)}
          </select>
          {invalid && <p role="alert">{b("selectionUnavailable")}</p>}
          {selectedProduct && <p className="billing-selected-product">{b("selectedProduct", { product: selectedProduct })}</p>}
          {productId && checkout.state.kind === "none" && (isCommercialProduct(productId)
            ? <CatalogPreviewClient key={productId} productId={productId} onOfferAvailability={checkout.setCatalogReady} onRecheck={checkout.restart} />
            : <p>{account("purchaseUnavailable")}</p>)}
          {checking && !checkout.poll.paused && <p role="status">{p("loading")}</p>}
          {hasTarget && <CheckoutPanel checkout={checkout} />}
          {released && purchase && <div className="notice">
            <Link ref={releasedProductLink} href={`/products/${encodeURIComponent(purchase.product_id)}`}>{t("detailAction")}</Link>
            {isCommercialProduct(purchase.product_id) && <button type="button" className="btn-secondary"
              onClick={() => choose({ kind: "product", productId: purchase.product_id })}>{catalog("checkAvailability")}</button>}
          </div>}
        </>}
      </div>}
      <div aria-live="polite">
        {paymentTarget && !paymentUnavailable && <div ref={paymentNotice} className="notice">
          <p>{b("paymentTarget", { agreement: paymentTarget.agreement_reference, seller: paymentTarget.seller_reference })}</p>
          <p>{b("paymentTargetNote")}</p>
        </div>}
      </div>
      <FirstPackageSummary ref={packageSummary} status={summaryWait && packageStatus} productId={summaryWait?.productId} allowances={packageAllowances} />
      {!released && <button ref={paymentButton} className="btn-primary" type="button" aria-describedby={widgetOpen ? "billing-refresh-hint" : undefined} disabled={!canRead || (!accountView && !canPay) || widget.loading} onClick={openSelected}>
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
            {!item.checking && !(item.state === "linked" && item.one_time_payment_ready === false) &&
              <button className="btn-secondary" type="button" disabled={!emailVerified} onClick={() => manage(item.purchase_intent_id)}>
                {purchaseCanPay(item) && !item.one_time_payment_ready ? p("manage") : p("continue")}
              </button>}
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

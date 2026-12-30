"use client";

import { useTranslations } from "next-intl";
import { PurchaseTerms } from "./PurchaseTerms";
import { ReviewSubmission } from "./checkout-session";
import type { useCheckout } from "./use-checkout";

export function CheckoutPanel({ checkout }: { checkout: ReturnType<typeof useCheckout> }) {
  const t = useTranslations("Purchase");
  const b = useTranslations("Billing");
  const catalog = useTranslations("CatalogPreview");
  const {
    state, setState, failure, working, readRefused, blocked, checking,
    purchase, linked, needsRecovery, recoveryPending, oneTime, payable, released, refused, poll,
    offerAvailable, review, refresh, confirm, resume, reviewPanel, confirmButton,
    refreshButton, resumeButton
  } = checkout;

  if (!offerAvailable && state.kind === "none") return null;

  const reviewMessage = purchase && needsRecovery
    ? purchase.reason === "one_time_payment_review" ? "paymentReview"
      : purchase.reason === "purchase_terms_changed_after_preparation" ? "preparedTermsReview" : null
    : null;
  const resumable = purchase && purchase.scope_held && !linked && !payable && !reviewMessage && !checking && !blocked;
  return <section className={linked ? "purchase-panel purchase-complete" : "purchase-panel"} aria-label={t("title")}>
    {!linked && <h3>{t("title")}</h3>}
    <div role="status">
      {linked ? <h3>{t(oneTime ? "oneTimePackage" : "states.linked")}</h3> : purchase &&
        <p>{t(recoveryPending ? "states.awaiting_external_result" : `states.${purchase.state}`)}</p>}
    </div>
    <div className="purchase-actions">
      {offerAvailable && state.kind === "none" && <button className="btn-primary" type="button" disabled={working} onClick={() => void review()}>{t("buy")}</button>}
      {(refused || state.kind === "unavailable" || state.kind === "review" || purchase) &&
        <button ref={refreshButton} className="btn-secondary" type="button" aria-disabled={working} onClick={() => void refresh()}>{refused ? catalog("checkAvailability") : t("refresh")}</button>}
    </div>
    {state.kind === "loading" && <p role="status">{t("loading")}</p>}
    {working && <p role="status">{t("working")}</p>}
    {poll.paused && <p role="status">{t("statusPollingPaused")}</p>}
    {refused && <p role="status">{catalog("purchaseUnavailable")}</p>}
    {state.kind === "unavailable" && <p>{t("unknown")}</p>}
    {state.kind === "review" && <div ref={reviewPanel} tabIndex={-1} className="purchase-review">
      <h4>{t("reviewTitle")}</h4>
      <PurchaseTerms review={state.review} />
      <p>{t("draftLegal")}</p>
      <fieldset className="purchase-consents" disabled={working || state.submission !== ReviewSubmission.Draft}>
        <legend>{t("consents")}</legend>
        {state.review.documents.map((doc) => <div key={doc.document_version_id}>
          <a href={doc.url_path} lang="ru" target="_blank" rel="noreferrer">{doc.title} · {doc.version}</a>
          <label className="checkbox-row"><input type="checkbox" checked={state.selected.includes(doc.document_version_id)} onChange={(event) => {
            const checked = event.target.checked;
            setState({ ...state, selected: checked ? [...state.selected, doc.document_version_id] : state.selected.filter((id) => id !== doc.document_version_id) });
          }} /><span lang="ru">{doc.acceptance_text}</span></label>
        </div>)}
      </fieldset>
      {state.submission !== ReviewSubmission.Draft && <p>{t("confirmationUncertain")}</p>}
      <button ref={confirmButton} className="btn-primary" type="button" aria-disabled={working || undefined}
        disabled={readRefused || !state.review.documents.length || state.selected.length !== state.review.documents.length}
        onClick={() => void confirm()}>{t(state.submission === ReviewSubmission.Draft ? "confirm" : "retryConfirm")}</button>
    </div>}
    {purchase && <div key={purchase.purchase_intent_id} className={linked ? undefined : "purchase-status"}>
      {purchase.reason && !payable && !recoveryPending && <p>{t(reviewMessage ?? (purchase.reason === "terms_changed" ? "termsChanged" : purchase.reason === "purchase_pending" ? "pending" : "reviewRequired"))}</p>}
      <p className="catalog-product-id">{t("reference", { id: purchase.purchase_intent_id })}</p>
      <details><summary>{t("acceptedTerms")}</summary><PurchaseTerms review={purchase.accepted} /></details>
      {!linked && <>
        {resumable && !readRefused && !recoveryPending &&
          <button ref={resumeButton} className="btn-primary" type="button" aria-disabled={working}
            onClick={() => void resume()}>{t(needsRecovery ? "recover" : "continue")}</button>}
        {!released && !payable && <p>{t("awaitingVerification")}</p>}
      </>}
    </div>}
    {failure && <div className="notice error" role="alert"><p>{b(failure.message)}</p>{failure.requestId && <p>{b("requestId", { id: failure.requestId })}</p>}</div>}
  </section>;
}

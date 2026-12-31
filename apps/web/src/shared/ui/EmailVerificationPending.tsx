"use client";

import { useState } from "react";
import { MailCheck } from "lucide-react";
import { useTranslations } from "next-intl";
import {
  ApiError,
  apiErrorCode,
  requestEmailVerification,
  sessionChangedEvent,
  sessionStorageKey
} from "@/shared/api/auth";
import { useSessionOperation } from "@/shared/session/use-session-operation";
import { transportErrorMessageKey } from "./transport-error";

export function EmailVerificationPending({
  languageTag,
  expectedSessionToken,
  getCheckoutProductId
}: {
  languageTag: string;
  expectedSessionToken: string;
  getCheckoutProductId?: () => string | undefined;
}) {
  const { begin: beginOperation } = useSessionOperation();
  const t = useTranslations("EmailVerification");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function resend() {
    if (loading) return;

    const operation = beginOperation();
    const sessionToken = operation.token;
    if (sessionToken !== expectedSessionToken) {
      return;
    }

    setNotice("");
    setError("");

    setLoading(true);
    try {
      await requestEmailVerification(sessionToken, languageTag, getCheckoutProductId?.());
      if (!operation.isCurrent()) {
        return;
      }
      setNotice(t("pending.accepted"));
    } catch (requestError) {
      if (!operation.isCurrent()) {
        return;
      }
      if (requestError instanceof ApiError && requestError.status === 401) {
        window.localStorage.removeItem(sessionStorageKey);
        window.dispatchEvent(new Event(sessionChangedEvent));
        setError(t("errors.signInRequired"));
      } else if (
        requestError instanceof ApiError &&
        requestError.status === 500 &&
        apiErrorCode(requestError) === "internal_server_error"
      ) {
        setError(t("errors.internalServer"));
      } else {
        setError(t(transportErrorMessageKey(requestError)));
      }
    } finally {
      if (operation.isLatest()) setLoading(false);
    }
  }

  return (
    <div className="form-grid email-verification-pending">
      <span className="badge badge-running">
        <MailCheck size={12} aria-hidden="true" />
        {t("pending.badge")}
      </span>
      <h2>{t("pending.title")}</h2>
      <p className="card-copy">{t("pending.description")}</p>
      <div aria-live="polite">
        {notice ? <div className="notice">{notice}</div> : null}
        {error ? <div className="notice error">{error}</div> : null}
      </div>
      <button
        className="btn-secondary"
        type="button"
        aria-disabled={loading}
        onClick={() => void resend()}
      >
        {loading ? t("pending.resending") : t("pending.resend")}
      </button>
    </div>
  );
}

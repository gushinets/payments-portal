"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { LogOut, MailCheck } from "lucide-react";
import { useTranslations } from "next-intl";
import type { SessionUserResponse } from "@/generated/api-contracts/types.gen";
import { Link, useRouter } from "@/i18n/navigation";
import {
  ApiError,
  confirmEmailVerification,
  getSession,
  logoutSession,
  sessionChangedEvent,
  sessionStorageKey,
  submitAuth
} from "@/shared/api/auth";
import { checkoutFromParams, checkoutHref } from "@/shared/config/checkout";
import { useVerificationProductHint } from "@/shared/session/verification-product";
import {
  AuthForm,
  authErrorMessageKey,
  EmailVerificationPending,
  type AuthFormSubmitValues
} from "@/shared/ui";
import {
  subscribeToSessionChanges,
  useSessionOperation
} from "@/shared/session/use-session-operation";
import {
  emailVerificationErrorMessageKey,
  type EmailVerificationErrorMessageKey
} from "./errors";

type VerificationState =
  | { status: "loading" }
  | { status: "signed_out" }
  | { status: "session_error"; messageKey: EmailVerificationErrorMessageKey }
  | { status: "authenticated"; sessionToken: string; user: SessionUserResponse }
  | { status: "verified" };

export function EmailVerificationClient({
  languageTag
}: {
  languageTag: string;
}) {
  const { begin: beginOperation, beginAuth } = useSessionOperation();
  const t = useTranslations("EmailVerification");
  const authT = useTranslations("Auth");
  const router = useRouter();
  const verificationTokenRef = useRef("");
  const [checkoutProductId, setCheckoutProductId] = useState<string>();
  useVerificationProductHint(checkoutProductId);
  const accountHref = checkoutProductId ? checkoutHref({ kind: "product", productId: checkoutProductId }) : "/account";
  const fragmentReadRef = useRef(false);
  const skipSessionRefreshRef = useRef(false);
  const [hasVerificationToken, setHasVerificationToken] = useState(false);
  const [verificationState, setVerificationState] =
    useState<VerificationState>({ status: "loading" });
  const [authError, setAuthError] = useState("");
  const [verificationError, setVerificationError] = useState<EmailVerificationErrorMessageKey | "verify.missingToken" | "">("");
  const [loading, setLoading] = useState(false);
  const [sessionLoadAttempt, setSessionLoadAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let refreshId = 0;
    if (!fragmentReadRef.current) {
      fragmentReadRef.current = true;
      const fragment = new URLSearchParams(window.location.hash.slice(1));
      if (window.location.hash) {
        window.history.replaceState(
          window.history.state,
          "",
          `${window.location.pathname}${window.location.search}`
        );
      }
      verificationTokenRef.current = fragment.get("token") ?? "";
      setHasVerificationToken(Boolean(verificationTokenRef.current));
      const target = checkoutFromParams(fragment);
      if (target.kind === "product") setCheckoutProductId(target.productId);
    }

    function acceptResult(id: number, token: string): boolean {
      if (cancelled || id !== refreshId) return false;
      if (window.localStorage.getItem(sessionStorageKey) !== token) {
        void loadSession();
        return false;
      }
      return true;
    }

    async function loadSession() {
      const currentRefreshId = ++refreshId;
      const sessionToken = window.localStorage.getItem(sessionStorageKey);
      if (!sessionToken) {
        if (!cancelled) {
          setVerificationState({ status: "signed_out" });
        }
        return;
      }

      try {
        const session = await getSession(sessionToken);
        if (acceptResult(currentRefreshId, sessionToken)) {
          setVerificationState({
            status: "authenticated",
            sessionToken,
            user: session.user
          });
        }
      } catch (requestError) {
        if (!acceptResult(currentRefreshId, sessionToken)) return;
        if (
          requestError instanceof ApiError &&
          requestError.status === 401
        ) {
          window.localStorage.removeItem(sessionStorageKey);
          notifySessionChanged();
          if (!cancelled) {
            setVerificationState({ status: "signed_out" });
          }
          return;
        }
        setVerificationState({
          status: "session_error",
          messageKey: emailVerificationErrorMessageKey(requestError)
        });
      }
    }

    function handleSessionChanged() {
      if (skipSessionRefreshRef.current) {
        skipSessionRefreshRef.current = false;
        refreshId += 1;
        return;
      }
      if (!cancelled) {
        setAuthError("");
        setVerificationError("");
        setLoading(false);
        setVerificationState({ status: "loading" });
        void loadSession();
      }
    }

    void loadSession();
    const unsubscribe = subscribeToSessionChanges(handleSessionChanged);
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [sessionLoadAttempt]);

  function notifySessionChanged() {
    skipSessionRefreshRef.current = true;
    window.dispatchEvent(new Event(sessionChangedEvent));
  }

  function retrySessionLoad() {
    setVerificationState({ status: "loading" });
    setSessionLoadAttempt((attempt) => attempt + 1);
  }

  async function authenticate(values: AuthFormSubmitValues) {
    const operation = beginAuth();
    setAuthError("");
    setLoading(true);
    try {
      const response = await submitAuth(values, { languageTag });
      if (!operation.isCurrent()) return;
      window.localStorage.setItem(sessionStorageKey, response.token);
      notifySessionChanged();
      setVerificationState({ status: "authenticated", sessionToken: response.token, user: response.user });
    } catch (requestError) {
      if (operation.isCurrent()) {
        setAuthError(authT(authErrorMessageKey(requestError)));
      }
    } finally {
      if (operation.isLatest()) setLoading(false);
    }
  }

  async function switchAccount() {
    const operation = beginOperation();
    const sessionToken = operation.token;
    if (
      sessionToken &&
      window.localStorage.getItem(sessionStorageKey) === sessionToken
    ) {
      window.localStorage.removeItem(sessionStorageKey);
      notifySessionChanged();
    }
    if (operation.isLatest()) {
      setVerificationState({ status: "signed_out" });
      setAuthError("");
      setVerificationError("");
      setLoading(false);
    }
    try {
      if (sessionToken) {
        await logoutSession(sessionToken);
      }
    } catch {
      // Local logout is already complete; backend revocation is best-effort.
    }
  }

  async function verify() {
    const operation = beginOperation();
    const sessionToken = operation.token;
    const verificationToken = verificationTokenRef.current;
    setVerificationError("");

    if (!sessionToken) {
      setVerificationState({ status: "signed_out" });
      setVerificationError("errors.signInRequired");
      return;
    }
    if (verificationState.status !== "authenticated" || sessionToken !== verificationState.sessionToken) {
      retrySessionLoad();
      return;
    }
    if (!verificationToken) {
      setHasVerificationToken(false);
      setVerificationError("verify.missingToken");
      return;
    }

    setLoading(true);
    try {
      await confirmEmailVerification(sessionToken, verificationToken);
      if (!operation.isCurrent()) {
        return;
      }
      verificationTokenRef.current = "";
      setHasVerificationToken(false);
      setVerificationState({ status: "verified" });
      notifySessionChanged();
      if (checkoutProductId) router.replace(accountHref);
    } catch (requestError) {
      if (!operation.isCurrent()) {
        return;
      }
      if (requestError instanceof ApiError && requestError.status === 401) {
        window.localStorage.removeItem(sessionStorageKey);
        notifySessionChanged();
        setVerificationState({ status: "signed_out" });
      }
      setVerificationError(emailVerificationErrorMessageKey(requestError));
    } finally {
      if (operation.isLatest()) setLoading(false);
    }
  }

  if (verificationState.status === "loading") {
    return (
      <section className="page-section compact auth-page-section">
        <div className="form-panel auth-page-panel" role="status">
          {t("verify.loading")}
        </div>
      </section>
    );
  }

  if (verificationState.status === "verified") {
    return (
      <VerificationPanel title={t("verify.successTitle")}>
        <div className="notice">{t("verify.successDescription")}</div>
        <Link className="btn-primary" href={accountHref}>
          {t("verify.openAccount")}
        </Link>
      </VerificationPanel>
    );
  }

  if (verificationState.status === "session_error") {
    return (
      <VerificationPanel title={t("verify.title")}>
        <div className="notice" role="alert">
          {t(verificationState.messageKey)}
        </div>
        <button
          className="btn-primary"
          type="button"
          onClick={retrySessionLoad}
        >
          {t("verify.retrySession")}
        </button>
      </VerificationPanel>
    );
  }

  if (verificationState.status === "signed_out") {
    return (
      <section className="page-section compact auth-page-section">
        <div className="form-panel auth-page-panel">
          {hasVerificationToken ? (
            <AuthForm
              title={t("verify.signInTitle")}
              badgeIcon={<MailCheck size={12} aria-hidden="true" />}
              initialMode="login"
              modeOrder={["login"]}
              prompt={<p className="card-copy">{t("verify.signInWithToken")}</p>}
              error={authError || (verificationError && t(verificationError))}
              loading={loading}
              onBeforeSubmit={() => {
                setAuthError("");
                setVerificationError("");
              }}
              onValidationError={setAuthError}
              onSubmit={authenticate}
            />
          ) : (
            <div className="form-grid">
              <span className="badge badge-running">
                <MailCheck size={12} aria-hidden="true" />
                {t("verify.badge")}
              </span>
              <h1 className="result-title">{t("verify.title")}</h1>
              <div className="notice">{t("verify.signedOutWithoutToken")}</div>
              <Link className="btn-primary" href="/account">
                {t("verify.signInAction")}
              </Link>
            </div>
          )}
        </div>
      </section>
    );
  }

  if (verificationState.user.email_verified && !hasVerificationToken) {
    return (
      <VerificationPanel title={t("verify.alreadyVerifiedTitle")}>
        <div className="notice">{t("verify.alreadyVerifiedDescription")}</div>
        <Link className="btn-primary" href="/account">
          {t("verify.openAccount")}
        </Link>
      </VerificationPanel>
    );
  }

  const pending = <EmailVerificationPending
    languageTag={languageTag}
    expectedSessionToken={verificationState.sessionToken}
    getCheckoutProductId={() => checkoutProductId}
  />;

  if (!hasVerificationToken) {
    return (
      <section className="page-section compact auth-page-section">
        <div className="form-panel auth-page-panel">
          {pending}
          <p className="card-copy">{t("verify.missingToken")}</p>
        </div>
      </section>
    );
  }

  return (
    <VerificationPanel title={t("verify.title")}>
      <p className="card-copy">{t("verify.description")}</p>
      <p className="card-copy">{verificationState.user.email}</p>
      <div aria-live="polite">
        {verificationError ? (
          <div className="notice error">{t(verificationError)}</div>
        ) : null}
      </div>
      {checkoutProductId && !verificationState.user.email_verified && verificationError === "errors.invalidOrExpiredToken" && pending}
      <div className="hero-actions">
        <button
          className="btn-primary"
          type="button"
          disabled={loading}
          onClick={() => void verify()}
        >
          {loading ? t("verify.verifying") : t("verify.action")}
        </button>
        <button
          className="btn-secondary"
          type="button"
          disabled={loading}
          onClick={() => void switchAccount()}
        >
          <LogOut size={15} aria-hidden="true" />
          {t("verify.switchAccountAction")}
        </button>
      </div>
    </VerificationPanel>
  );
}

function VerificationPanel({
  title,
  children
}: {
  title: string;
  children: ReactNode;
}) {
  const t = useTranslations("EmailVerification");

  return (
    <section className="page-section compact auth-page-section">
      <div className="form-panel auth-page-panel form-grid">
        <span className="badge badge-running">
          <MailCheck size={12} aria-hidden="true" />
          {t("verify.badge")}
        </span>
        <h1 className="result-title">{title}</h1>
        {children}
      </div>
    </section>
  );
}

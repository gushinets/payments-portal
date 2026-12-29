"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Clock3, LogOut, ShieldCheck, UserRound } from "lucide-react";
import { useTranslations } from "next-intl";
import { checkoutFromHistory, checkoutHref, type CheckoutTarget } from "@/shared/config/checkout";
import { AccountBilling } from "@/features/billing";
import type { SessionUserResponse } from "@/generated/api-contracts/types.gen";
import {
  ApiError,
  getSession,
  logoutSession,
  sessionChangedEvent,
  sessionStorageKey,
  submitAuth
} from "@/shared/api/auth";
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

const telegramLoginUrl = process.env.NEXT_PUBLIC_TELEGRAM_LOGIN_URL ?? "";

type AccountState =
  | { status: "loading" }
  | { status: "signed_out" }
  | { status: "session_error"; token: string }
  | { status: "authenticated"; sessionToken: string; user: SessionUserResponse };

export function AccountClient({ languageTag, initialTarget, children, requireVerifiedEmailForChildren = false }: { languageTag: string; initialTarget?: CheckoutTarget; children?: ReactNode; requireVerifiedEmailForChildren?: boolean }) {
  const t = useTranslations("Account");
  const [target, setTarget] = useState(initialTarget);
  const checkoutProductId = target?.kind === "product" ? target.productId : undefined;
  useEffect(() => {
    if (!initialTarget) return;
    const followHistory = () => setTarget(checkoutFromHistory());
    if (initialTarget.kind === "plain" && window.history.state?.accountView) followHistory();
    window.addEventListener("popstate", followHistory);
    return () => window.removeEventListener("popstate", followHistory);
  }, [initialTarget]);

  const navigate = useCallback((next: CheckoutTarget, replace: boolean) => {
    const path = checkoutHref(next).slice("/account".length);
    const href = window.location.pathname + path;
    if (replace) {
      // Keep the live product checkout mounted while its address becomes shareable.
      if (window.location.pathname + window.location.search + window.location.hash !== href) {
        window.history.replaceState(null, "", href);
      }
    } else {
      window.history.pushState({ accountView: next.kind === "account" }, "", href);
      setTarget(next);
    }
  }, []);
  const authT = useTranslations("Auth");
  const { begin: beginOperation, beginAuth } = useSessionOperation();
  const skipSessionRefreshRef = useRef(false);
  const [accountState, setAccountState] = useState<AccountState>({
    status: "loading"
  });
  const [authLoading, setAuthLoading] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [sessionLoadAttempt, setSessionLoadAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let refreshId = 0;

    function acceptResult(id: number, token: string): boolean {
      if (cancelled || id !== refreshId) return false;
      if (window.localStorage.getItem(sessionStorageKey) !== token) {
        void loadAccount();
        return false;
      }
      return true;
    }

    async function loadAccount() {
      const currentRefreshId = ++refreshId;
      const token = window.localStorage.getItem(sessionStorageKey);
      if (!token) {
        if (!cancelled && currentRefreshId === refreshId) {
          setAccountState({ status: "signed_out" });
        }
        return;
      }

      setAccountState({ status: "loading" });
      try {
        const session = await getSession(token);
        if (
          acceptResult(currentRefreshId, token) &&
          session.authenticated
        ) {
          setAccountState({ status: "authenticated", sessionToken: token, user: session.user });
        }
      } catch (requestError) {
        if (!acceptResult(currentRefreshId, token)) {
          return;
        }

        if (requestError instanceof ApiError && requestError.status === 401) {
          window.localStorage.removeItem(sessionStorageKey);
          notifySessionChanged();
          setAccountState({ status: "signed_out" });
        } else {
          setAccountState({ status: "session_error", token });
        }
      }
    }

    function handleSessionChanged() {
      if (skipSessionRefreshRef.current) {
        skipSessionRefreshRef.current = false;
        refreshId += 1;
        return;
      }
      setNotice("");
      setError("");
      setAuthLoading(false);
      if (initialTarget) setTarget(checkoutFromHistory());
      void loadAccount();
    }

    const unsubscribe = subscribeToSessionChanges(handleSessionChanged);
    void loadAccount();
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, [initialTarget, sessionLoadAttempt]);

  function notifySessionChanged() {
    skipSessionRefreshRef.current = true;
    window.dispatchEvent(new Event(sessionChangedEvent));
  }

  function retrySessionLoad() {
    setAccountState({ status: "loading" });
    setSessionLoadAttempt((attempt) => attempt + 1);
  }

  function signOutLocally() {
    if (accountState.status !== "session_error") {
      return;
    }

    const token = window.localStorage.getItem(sessionStorageKey);
    setNotice("");
    setError("");
    if (token && token !== accountState.token) {
      retrySessionLoad();
      return;
    }

    if (token === accountState.token) {
      window.localStorage.removeItem(sessionStorageKey);
      notifySessionChanged();
    }
    setAccountState({ status: "signed_out" });
  }

  async function authenticate(values: AuthFormSubmitValues) {
    const operation = beginAuth();
    setNotice("");
    setError("");
    setAuthLoading(true);
    try {
      const response = await submitAuth(values, { languageTag, checkoutProductId });
      if (!operation.isCurrent()) return;
      window.localStorage.setItem(sessionStorageKey, response.token);
      notifySessionChanged();
      setAccountState({ status: "authenticated", sessionToken: response.token, user: response.user });
      setNotice(
        values.mode === "register"
          ? authT("notices.registered")
          : authT("notices.signedIn")
      );
    } catch (requestError) {
      if (operation.isCurrent()) {
        setError(authT(authErrorMessageKey(requestError)));
      }
    } finally {
      if (operation.isLatest()) setAuthLoading(false);
    }
  }

  async function logout() {
    const operation = beginOperation();
    if (initialTarget) setTarget(checkoutFromHistory());
    const token = operation.token;
    if (token && window.localStorage.getItem(sessionStorageKey) === token) {
      window.localStorage.removeItem(sessionStorageKey);
      notifySessionChanged();
    }
    if (operation.isLatest()) {
      setAccountState({ status: "signed_out" });
      setNotice(authT("notices.signedOut"));
      setError("");
      setAuthLoading(false);
    }
    try {
      if (token) {
        await logoutSession(token);
      }
    } catch {
      // Local logout is already complete; backend revocation is best-effort.
    }
  }

  if (accountState.status === "loading") {
    return (
      <section className="page-section compact">
        <div className="form-panel" role="status">
          {t("loading")}
        </div>
      </section>
    );
  }

  if (accountState.status === "session_error") {
    return (
      <section className="page-section compact auth-page-section">
        <div className="form-panel auth-page-panel form-grid">
          <span className="badge badge-running">
            <UserRound size={12} aria-hidden="true" />
            {t("badge")}
          </span>
          <h1 className="legal-title">{t("title")}</h1>
          {target?.notice && <p className="notice" role="status">{t("purchaseUnavailable")}</p>}
          <div className="notice error" role="alert">
            {t("sessionError.notice")}
          </div>
          <button
            className="btn-primary"
            type="button"
            onClick={retrySessionLoad}
          >
            {t("sessionError.retryAction")}
          </button>
          <button
            className="btn-secondary"
            type="button"
            onClick={signOutLocally}
          >
            {t("sessionError.localSignOutAction")}
          </button>
        </div>
      </section>
    );
  }

  if (accountState.status === "signed_out") {
    return (
      <section className="page-section compact auth-page-section">
        <div className="form-panel auth-page-panel account-auth-panel">
          <h1 className="legal-title">{t("title")}</h1>
          {target?.notice && <p className="notice" role="status">{t("purchaseUnavailable")}</p>}
          <p className="card-copy">{t("signedOut.notice")}</p>
          <AuthForm
            title={authT("dialogTitle")}
            badgeIcon={<ShieldCheck size={12} aria-hidden="true" />}
            notice={notice}
            error={error}
            loading={authLoading}
            telegramLoginUrl={telegramLoginUrl}
            onModeChange={() => {
              setNotice("");
              setError("");
            }}
            onBeforeSubmit={() => {
              setNotice("");
              setError("");
            }}
            onValidationError={setError}
            onSubmit={authenticate}
          />
        </div>
      </section>
    );
  }

  return (
    <section className="account-dashboard">
      <div className="account-layout">
        <header className="account-heading">
          <div>
            <div className="eyebrow">
              <span className="eyebrow-dot" />
              {t("eyebrow")}
            </div>
            <h1 className="legal-title">{t("title")}</h1>
            <p className="hero-copy">{t("authenticated.description")}</p>
          </div>
        </header>
        <aside
          className="account-summary-panel"
          aria-labelledby="account-summary-title"
        >
          <h2 id="account-summary-title">
            {t("authenticated.summaryTitle")}
          </h2>
          <dl className="account-identity">
            <dt>{t("authenticated.emailLabel")}</dt>
            <dd className="account-summary-email">{accountState.user.email}</dd>
          </dl>
          <span
            className={`badge ${accountState.user.email_verified ? "badge-live" : "badge-demo"}`}
          >
            {accountState.user.email_verified ? (
              <ShieldCheck size={12} aria-hidden="true" />
            ) : (
              <Clock3 size={12} aria-hidden="true" />
            )}
            {t(
              accountState.user.email_verified
                ? "authenticated.emailVerified"
                : "authenticated.emailUnverified"
            )}
          </span>
          <div aria-live="polite">
            {notice ? <div className="notice">{notice}</div> : null}
          </div>
          {!accountState.user.email_verified ? (
            <>
              <EmailVerificationPending
                languageTag={languageTag}
                expectedSessionToken={accountState.sessionToken}
                getCheckoutProductId={() => checkoutProductId}
              />
              {!children && (target?.kind === "product" || target?.kind === "purchase") && <button className="btn-secondary" type="button" onClick={retrySessionLoad}>
                {t("authenticated.checkVerificationAction")}
              </button>}
            </>
          ) : null}
          <div className="account-summary-actions">
            <button
              className="btn-secondary"
              type="button"
              onClick={() => void logout()}
            >
              <LogOut size={15} aria-hidden="true" />
              {t("authenticated.signOutAction")}
            </button>
          </div>
        </aside>

        <div className="account-workspace">
          {requireVerifiedEmailForChildren && !accountState.user.email_verified ? (
            <div className="form-panel form-grid">
              <p role="status">{t("authenticated.verificationRequired")}</p>
              <button className="btn-primary" type="button" onClick={retrySessionLoad}>
                {t("authenticated.checkVerificationAction")}
              </button>
            </div>
          ) : children ?? <AccountBilling userId={accountState.user.user_id} emailVerified={accountState.user.email_verified}
            target={target} onNavigate={initialTarget ? navigate : undefined} />}
        </div>
      </div>
    </section>
  );
}

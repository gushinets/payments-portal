"use client";

import { useContext, useEffect, useEffectEvent, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { UserRound } from "lucide-react";
import { useTranslations } from "next-intl";
import type { SessionUserResponse } from "@/generated/api-contracts/types.gen";
import { Link, usePathname } from "@/i18n/navigation";
import { checkoutFromHistory } from "@/shared/config/checkout";
import {
  ApiError,
  getSession,
  sessionChangedEvent,
  sessionStorageKey,
  submitAuth
} from "@/shared/api/auth";
import {
  subscribeToSessionChanges,
  useSessionOperation
} from "@/shared/session/use-session-operation";
import { VerificationProduct } from "@/shared/session/verification-product";
import { AuthForm, AuthFormSubmitValues, AuthMode } from "./AuthForm";
import { EmailVerificationPending } from "./EmailVerificationPending";
import { authErrorMessageKey } from "./auth-errors";

const telegramLoginUrl = process.env.NEXT_PUBLIC_TELEGRAM_LOGIN_URL ?? "";

enum HeaderModalKind {
  Closed,
  AuthForm,
  EmailVerification
}

type HeaderModal =
  | { kind: HeaderModalKind.Closed }
  | { kind: HeaderModalKind.AuthForm; initialMode: AuthMode }
  | { kind: HeaderModalKind.EmailVerification; sessionToken: string };

const closedModal: HeaderModal = { kind: HeaderModalKind.Closed };

// Keep Tab inside the form even at the boundary with the browser toolbar.
function cycleDialogFocus(event: KeyboardEvent<HTMLDialogElement>) {
  const panel = event.currentTarget;
  const controls = panel.querySelectorAll<HTMLElement>("button:enabled:not([tabindex='-1']), input:enabled, a[href]");
  const first = controls[0];
  const last = controls[controls.length - 1];
  if (event.shiftKey && (event.target === panel || event.target === first)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && event.target === last) {
    event.preventDefault();
    first.focus();
  }
}

export function HeaderAccount({ languageTag }: { languageTag: string }) {
  const { beginAuth, cancel: cancelOperation } = useSessionOperation();
  const t = useTranslations("Auth");
  const pathname = usePathname();
  const verificationProductRef = useContext(VerificationProduct);
  const [sessionUser, setSessionUser] =
    useState<SessionUserResponse | null>(null);
  const sessionUserRef = useRef<SessionUserResponse | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [sessionLoadError, setSessionLoadError] = useState(false);
  const [sessionLoadAttempt, setSessionLoadAttempt] = useState(0);
  const [modal, setModal] = useState<HeaderModal>(closedModal);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const accountButton = useRef<HTMLButtonElement>(null);
  const accountLink = useRef<HTMLAnchorElement>(null);
  const restoreAccountFocus = useRef(false);

  const closeVerificationWhen = useEffectEvent((shouldClose: (sessionToken: string) => boolean) => {
    if (modal.kind === HeaderModalKind.EmailVerification && shouldClose(modal.sessionToken)) {
      restoreAccountFocus.current = dialog.current?.contains(document.activeElement) === true;
    }
    setModal((current) =>
      current.kind === HeaderModalKind.EmailVerification && shouldClose(current.sessionToken)
        ? closedModal
        : current
    );
  });

  useLayoutEffect(() => {
    const panel = dialog.current;
    if (!panel) return;
    if (!panel.open) {
      panel.showModal();
      panel.focus({ preventScroll: true });
    } else if (document.activeElement === document.body) {
      // Disabling submit or replacing the login form can remove the focused control.
      panel.focus({ preventScroll: true });
    }
  }, [modal.kind, loading]);

  useLayoutEffect(() => {
    if (!restoreAccountFocus.current) return;

    function cancelFocusRestore() {
      restoreAccountFocus.current = false;
    }

    if (modal.kind !== HeaderModalKind.Closed || document.activeElement !== document.body) {
      cancelFocusRestore();
      return;
    }

    const action = accountLink.current ?? accountButton.current;
    if (action) {
      cancelFocusRestore();
      action.focus();
      // Resizing can move the original trigger into a closed mobile menu.
      if (document.activeElement === document.body) {
        action.closest("nav")?.querySelector<HTMLButtonElement>(".menu-toggle")?.focus();
      }
      return;
    }

    // A replacement account may still be loading when the dialog disappears.
    document.addEventListener("focusin", cancelFocusRestore, { once: true });
    return () => document.removeEventListener("focusin", cancelFocusRestore);
  }, [modal.kind, loaded, sessionLoadError]);

  useEffect(() => {
    let cancelled = false;
    let refreshId = 0;
    let loadedToken = window.localStorage.getItem(sessionStorageKey);

    function acceptResult(id: number, token: string): boolean {
      if (cancelled || id !== refreshId) return false;
      if (window.localStorage.getItem(sessionStorageKey) !== token) {
        void loadHeaderSession();
        return false;
      }
      return true;
    }

    async function loadHeaderSession() {
      const currentRefreshId = ++refreshId;
      const token = window.localStorage.getItem(sessionStorageKey);
      closeVerificationWhen((sessionToken) => sessionToken !== token);
      if (token !== loadedToken) {
        loadedToken = token;
        sessionUserRef.current = null;
        setSessionUser(null);
        setSessionLoadError(false);
        setLoaded(false);
      }
      if (!token) {
        sessionUserRef.current = null;
        setSessionUser(null);
        setSessionLoadError(false);
        setLoaded(true);
        return;
      }

      try {
        const payload = await getSession(token);
        if (acceptResult(currentRefreshId, token) && payload.authenticated) {
          sessionUserRef.current = payload.user;
          setSessionUser(payload.user);
          setSessionLoadError(false);
          setLoaded(true);
          if (payload.user.email_verified) {
            closeVerificationWhen((sessionToken) => sessionToken === token);
          }
        }
      } catch (requestError) {
        if (!acceptResult(currentRefreshId, token)) return;
        if (requestError instanceof ApiError && requestError.status === 401) {
          window.localStorage.removeItem(sessionStorageKey);
          window.dispatchEvent(new Event(sessionChangedEvent));
        } else if (sessionUserRef.current === null) {
          setSessionLoadError(true);
        }
        // Keep the existing token during transient network failures.
      }
    }

    const timerId = window.setTimeout(() => {
      void loadHeaderSession();
    }, 0);
    const unsubscribe = subscribeToSessionChanges(() => {
      setError("");
      setNotice("");
      setLoading(false);
      void loadHeaderSession();
    });

    return () => {
      cancelled = true;
      window.clearTimeout(timerId);
      unsubscribe();
    };
  }, [sessionLoadAttempt]);

  function retrySessionLoad() {
    setSessionLoadError(false);
    setLoaded(false);
    setSessionLoadAttempt((attempt) => attempt + 1);
  }

  function closeAuthModal() {
    restoreAccountFocus.current = true;
    cancelOperation();
    setLoading(false);
    setModal(closedModal);
  }

  function openAuthModal(nextMode: AuthMode = "login") {
    cancelOperation();
    setLoading(false);
    setNotice("");
    setError("");
    setModal({ kind: HeaderModalKind.AuthForm, initialMode: nextMode });
  }

  // The shared header can outlive a checkout selection. Read it at each action.
  function getCheckoutProductId() {
    if (pathname === "/verify-email") return verificationProductRef?.current;
    if (pathname !== "/account") return;
    const target = checkoutFromHistory();
    return target.kind === "product" ? target.productId : undefined;
  }

  async function authenticate(values: AuthFormSubmitValues) {
    const operation = beginAuth();
    setError("");
    setNotice("");

    setLoading(true);
    try {
      const payload = await submitAuth(values, { languageTag, checkoutProductId: getCheckoutProductId() });
      if (!operation.isCurrent()) return;
      window.localStorage.setItem(sessionStorageKey, payload.token);
      window.dispatchEvent(new Event(sessionChangedEvent));
      sessionUserRef.current = payload.user;
      setSessionUser(payload.user);
      setSessionLoadError(false);
      setLoaded(true);
      restoreAccountFocus.current = payload.user.email_verified;
      setModal(payload.user.email_verified
        ? closedModal
        : { kind: HeaderModalKind.EmailVerification, sessionToken: payload.token });
    } catch (requestError) {
      if (operation.isCurrent()) {
        setError(t(authErrorMessageKey(requestError)));
      }
    } finally {
      if (operation.isLatest()) setLoading(false);
    }
  }

  const name = sessionUser?.first_name?.trim() || sessionUser?.email;
  return (
    <>
      {sessionLoadError ? (
        <button
          ref={accountButton}
          className="ui-button btn-secondary nav-account"
          type="button"
          onClick={retrySessionLoad}
        >
          <UserRound size={15} aria-hidden="true" />
          {t("header.account")}
        </button>
      ) : !loaded ? (
        <button className="ui-button btn-secondary nav-account" type="button" disabled>
          <UserRound size={15} aria-hidden="true" />
          {t("header.account")}
        </button>
      ) : sessionUser ? (
        <Link ref={accountLink} className="nav-account account-link" href="/account">
          <span className="account-link__avatar" aria-hidden="true">{name && Array.from(name)[0].toLocaleUpperCase(languageTag)}</span>
          <span className="account-link__name">{name}</span>
          <span className="visually-hidden">{t("header.accountArea")}</span>
        </Link>
      ) : (
        <button
          ref={accountButton}
          className="ui-button btn-secondary nav-account"
          type="button"
          onClick={() => openAuthModal("login")}
        >
          <span>{t("header.signIn")}</span>
        </button>
      )}

      {modal.kind !== HeaderModalKind.Closed ? createPortal(
        <dialog
          ref={dialog}
          className="auth-header-modal"
          aria-label={t("header.dialogAriaLabel")}
          tabIndex={-1}
          onCancel={closeAuthModal}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              closeAuthModal();
            } else if (event.key === "Tab") {
              cycleDialogFocus(event);
            }
          }}
        >
          <button
            className="auth-modal-overlay"
            type="button"
            tabIndex={-1}
            aria-label={t("header.closeDialogAriaLabel")}
            onClick={closeAuthModal}
          />
          <div className="form-panel auth-modal-panel">
            {modal.kind === HeaderModalKind.EmailVerification ? (
              <EmailVerificationPending
                languageTag={languageTag}
                expectedSessionToken={modal.sessionToken}
                getCheckoutProductId={getCheckoutProductId}
              />
            ) : (
              <AuthForm
                title={t("dialogTitle")}
                badgeIcon={<UserRound size={12} aria-hidden="true" />}
                initialMode={modal.initialMode}
                modeOrder={["login", "register"]}
                notice={notice}
                error={error}
                loading={loading}
                telegramLoginUrl={telegramLoginUrl}
                onModeChange={() => {
                  setNotice("");
                  setError("");
                }}
                onPasswordResetClick={closeAuthModal}
                onBeforeSubmit={() => {
                  setError("");
                  setNotice("");
                }}
                onValidationError={setError}
                onSubmit={authenticate}
              />
            )}
          </div>
        </dialog>,
        document.body
      ) : null}
    </>
  );
}

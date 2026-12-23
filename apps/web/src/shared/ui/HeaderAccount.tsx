"use client";

import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { UserRound } from "lucide-react";
import { useTranslations } from "next-intl";
import type { SessionUserResponse } from "@/generated/api-contracts/types.gen";
import { Link } from "@/i18n/navigation";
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

export function HeaderAccount({ languageTag }: { languageTag: string }) {
  const { beginAuth, cancel: cancelOperation } = useSessionOperation();
  const t = useTranslations("Auth");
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
  const dialog = useRef<HTMLDivElement>(null);
  const dialogCloseButton = useRef<HTMLButtonElement>(null);
  const accountButton = useRef<HTMLButtonElement>(null);
  const accountLink = useRef<HTMLAnchorElement>(null);
  const restoreAccountFocus = useRef(false);

  const closeVerificationWhen = useEffectEvent((shouldClose: (sessionToken: string) => boolean) => {
    if (modal.kind === HeaderModalKind.EmailVerification && shouldClose(modal.sessionToken)) {
      const focused = document.activeElement;
      restoreAccountFocus.current = focused !== null && (
        focused === dialogCloseButton.current || dialog.current?.contains(focused) === true
      );
    }
    setModal((current) =>
      current.kind === HeaderModalKind.EmailVerification && shouldClose(current.sessionToken)
        ? closedModal
        : current
    );
  });

  useLayoutEffect(() => {
    if (modal.kind === HeaderModalKind.AuthForm) {
      dialog.current?.focus({ preventScroll: true });
    } else if (modal.kind === HeaderModalKind.EmailVerification && document.activeElement === document.body) {
      dialog.current?.focus({ preventScroll: true });
    }
  }, [modal.kind]);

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

  async function authenticate(values: AuthFormSubmitValues) {
    const operation = beginAuth();
    setError("");
    setNotice("");

    setLoading(true);
    try {
      const payload = await submitAuth(values, { languageTag });
      if (!operation.isCurrent()) return;
      window.localStorage.setItem(sessionStorageKey, payload.token);
      window.dispatchEvent(new Event(sessionChangedEvent));
      sessionUserRef.current = payload.user;
      setSessionUser(payload.user);
      setSessionLoadError(false);
      setLoaded(true);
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
        <>
          <button
            ref={dialogCloseButton}
            className="auth-modal-overlay"
            type="button"
            aria-label={t("header.closeDialogAriaLabel")}
            onClick={closeAuthModal}
          />
          <div
            ref={dialog}
            className="form-panel auth-modal-panel auth-header-modal"
            role="dialog"
            aria-modal="true"
            aria-label={t("header.dialogAriaLabel")}
            tabIndex={-1}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.preventDefault();
                closeAuthModal();
              }
            }}
          >
            {modal.kind === HeaderModalKind.EmailVerification ? (
              <EmailVerificationPending languageTag={languageTag} expectedSessionToken={modal.sessionToken} />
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
        </>,
        document.body
      ) : null}
    </>
  );
}

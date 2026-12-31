import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { EmailVerificationClient } from "@/features/email-verification";
import { VerificationProductProvider } from "@/shared/session/verification-product";
import ruMessages from "@/messages/ru.json";
import {
  requestTimeoutMs,
  sessionChangedEvent,
  sessionStorageKey
} from "@/shared/api/auth";
import { HeaderAccount } from "@/shared/ui/HeaderAccount";
import { renderWithIntl } from "../setup/render-with-intl";

const fetchMock = vi.fn<typeof fetch>();

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" }
  });
}

function renderHeaderAccount() {
  return renderWithIntl(<>
    <HeaderAccount languageTag="ru" />
    <button type="button">Другое действие</button>
  </>, {
    locale: "ru",
    messages: {
      Auth: ruMessages.Auth,
      EmailVerification: ruMessages.EmailVerification
    }
  });
}

const modalToken = "modal-token";
const unverifiedUser = {
  tenant_id: "anytoolai",
  region: "ru",
  user_id: "11111111-1111-4111-8111-111111111111",
  email: "modal@example.com",
  email_verified: false
};
const replacementToken = "replacement-token";
const replacementUser = {
  ...unverifiedUser,
  user_id: "22222222-2222-4222-8222-222222222222",
  email: "new@example.com"
};

async function openPendingVerification(control?: string) {
  const user = userEvent.setup();
  fetchMock
    .mockResolvedValueOnce(jsonResponse({
      status: "authenticated", token: modalToken, user: unverifiedUser
    }))
    .mockResolvedValueOnce(jsonResponse({ authenticated: true, user: unverifiedUser }));

  renderHeaderAccount();
  await user.click(await screen.findByRole("button", { name: "Войти" }));
  await user.type(screen.getByLabelText("Email"), unverifiedUser.email);
  await user.type(screen.getByLabelText("Пароль"), "password-123{Enter}");

  expect(await screen.findByRole("heading", { name: ruMessages.EmailVerification.pending.title })).toBeVisible();
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  if (control) {
    const button = screen.getByRole("button", { name: control });
    button.focus();
    expect(button).toHaveFocus();
  }
  return user;
}

const verificationFocusScenarios = [
  { focusSource: "keyboard login" },
  { focusSource: "Resend", control: ruMessages.EmailVerification.pending.resend },
  { focusSource: "Close dialog", control: ruMessages.Auth.header.closeDialogAriaLabel }
];

describe("header account session", () => {
  beforeEach(() => {
    window.localStorage.clear();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it.each([
    ["/account", "product=second%2Bproduct&purchaseUnavailable=1", { checkout_product_id: "second+product" }],
    ["/account", "product=one&product=two", {}],
    ["/backend/authorize", "product=another", {}]
  ] as const)("rechecks the active header resend context on %s?%s", async (pathname, query, body) => {
    globalThis.__NEXT_INTL_PATHNAME__ = pathname;
    window.history.replaceState({}, "", `/ru${pathname}?product=first`);
    try {
      const user = await openPendingVerification();
      window.history.replaceState({}, "", `/ru${pathname}?${query}`);
      fetchMock.mockResolvedValueOnce(jsonResponse({ status: "accepted" }));
      await user.click(screen.getByRole("button", { name: ruMessages.EmailVerification.pending.resend }));
      expect(fetchMock.mock.calls[2][1]?.body).toBe(JSON.stringify(body));
    } finally {
      window.history.replaceState({}, "", "/");
    }
  });

  it("forgets the scrubbed letter when a plain verification screen replaces it in the same layout", async () => {
    globalThis.__NEXT_INTL_PATHNAME__ = "/verify-email";
    window.history.replaceState({}, "", "/ru/verify-email#token=test-letter&product=proposal_ai");
    function VerificationScreens() {
      const [visit, setVisit] = useState(1);
      return <VerificationProductProvider>
        <HeaderAccount languageTag="ru" />
        <button onClick={() => setVisit(2)}>New visit</button>
        <EmailVerificationClient key={visit} languageTag="ru" />
      </VerificationProductProvider>;
    }
    const user = userEvent.setup();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ status: "authenticated", token: modalToken, user: unverifiedUser }))
      .mockResolvedValueOnce(jsonResponse({ authenticated: true, user: unverifiedUser }))
      .mockResolvedValueOnce(jsonResponse({ authenticated: true, user: unverifiedUser }))
      .mockResolvedValueOnce(jsonResponse({ status: "accepted" }));
    try {
      renderWithIntl(<VerificationScreens />, { locale: "ru", messages: ruMessages });
      await screen.findByText(ruMessages.EmailVerification.verify.signInWithToken);
      await user.click(screen.getByRole("button", { name: "New visit" }));
      await screen.findByText(ruMessages.EmailVerification.verify.signedOutWithoutToken);
      await user.click(await screen.findByRole("button", { name: ruMessages.Auth.header.signIn }));
      const dialog = within(screen.getByRole("dialog"));
      await user.type(dialog.getByLabelText("Email"), unverifiedUser.email);
      await user.type(dialog.getByLabelText("Пароль"), "password-123{Enter}");
      await user.click(await dialog.findByRole("button", { name: ruMessages.EmailVerification.pending.resend }));
      await dialog.findByText(ruMessages.EmailVerification.pending.accepted);
      expect(fetchMock.mock.calls.at(-1)?.[1]?.body).toBe("{}");
    } finally {
      window.history.replaceState({}, "", "/");
    }
  });

  it("keeps the dialog outside the disclosure and restores focus on Escape", async () => {
    const { container } = renderHeaderAccount();
    const login = await screen.findByRole("button", { name: "Войти" });
    fireEvent.click(login);
    const dialog = screen.getByRole("dialog");
    expect(container).not.toContainElement(dialog);
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(dialog).not.toBeInTheDocument();
    expect(login).toHaveFocus();
  });

  it.each([true, false])("submits modal login once with Enter (email verified: %s)", async (emailVerified) => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(async (input) => jsonResponse(
      String(input).endsWith("/api/auth/login")
        ? {
          status: "authenticated",
          token: "modal-token",
          user: {
            tenant_id: "anytoolai", region: "ru",
            user_id: "11111111-1111-4111-8111-111111111111",
            email: "modal@example.com", email_verified: emailVerified
          }
        }
        : {
          authenticated: true,
          user: {
            tenant_id: "anytoolai", region: "ru",
            user_id: "11111111-1111-4111-8111-111111111111",
            email: "modal@example.com", email_verified: emailVerified
          }
        }
    ));
    renderHeaderAccount();
    await user.click(await screen.findByRole("button", { name: "Войти" }));
    await user.type(screen.getByLabelText("Email"), "modal@example.com");
    await user.type(screen.getByLabelText("Пароль"), "password-123{Enter}");

    expect(await screen.findByText("modal@example.com")).toBeVisible();
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("modal-token");
    expect(fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/api/auth/login"))).toHaveLength(1);
    if (emailVerified) {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    } else {
      expect(screen.getByRole("heading", { name: ruMessages.EmailVerification.pending.title })).toBeVisible();
      expect(screen.getByRole("dialog")).toHaveFocus();
      expect(screen.getByRole("dialog").querySelector("form")).toBeNull();
    }
  });

  it.each([true, false])("retains successful modal auth through a transient session read (verified: %s)", async (emailVerified) => {
    const user = userEvent.setup();
    fetchMock.mockImplementation(async (input) => String(input).endsWith("/api/auth/login")
      ? jsonResponse({
        status: "authenticated", token: "modal-token",
        user: { tenant_id: "anytoolai", region: "ru", user_id: "11111111-1111-4111-8111-111111111111", email: "modal@example.com", email_verified: emailVerified }
      })
      : jsonResponse({ detail: "unavailable" }, 503));
    renderHeaderAccount();
    await user.click(await screen.findByRole("button", { name: "Войти" }));
    await user.type(screen.getByLabelText("Email"), "modal@example.com");
    await user.type(screen.getByLabelText("Пароль"), "password-123{Enter}");
    expect(await screen.findByRole("link", { name: /modal@example.com/ })).toBeVisible();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("modal-token");
    expect(screen.queryByRole("button", { name: "Аккаунт" })).not.toBeInTheDocument();
    if (!emailVerified) expect(screen.getByRole("heading", { name: ruMessages.EmailVerification.pending.title })).toBeVisible();
  });

  it.each(verificationFocusScenarios)("closes the email verification dialog on logout after $focusSource", async ({ control }) => {
    await openPendingVerification(control);

    act(() => {
      window.localStorage.removeItem(sessionStorageKey);
      window.dispatchEvent(new StorageEvent("storage", {
        key: sessionStorageKey, oldValue: modalToken, storageArea: window.localStorage
      }));
    });

    const signIn = screen.getByRole("button", { name: "Войти" });
    expect(signIn).toBeVisible();
    expect(signIn).toHaveFocus();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: ruMessages.Auth.header.closeDialogAriaLabel })).not.toBeInTheDocument();
  });

  it.each(verificationFocusScenarios.flatMap((scenario) =>
    ["is left alone", "moves to another control", "moves and then blurs"].map((focus) => ({ ...scenario, focus }))
  ))(
    "closes the dialog before the replacement account loads after $focusSource when focus $focus",
    async ({ control, focus }) => {
      const user = await openPendingVerification(control);
      const replacementSession = Promise.withResolvers<Response>();
      fetchMock.mockReturnValueOnce(replacementSession.promise);

      act(() => {
        window.localStorage.setItem(sessionStorageKey, replacementToken);
        window.dispatchEvent(new StorageEvent("storage", {
          key: sessionStorageKey, oldValue: modalToken, newValue: replacementToken, storageArea: window.localStorage
        }));
      });

      expect(fetchMock).toHaveBeenCalledTimes(3);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: ruMessages.Auth.header.closeDialogAriaLabel })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: ruMessages.Auth.header.account })).toBeDisabled();
      const otherAction = screen.getByRole("button", { name: "Другое действие" });
      if (focus !== "is left alone") {
        await user.tab();
        expect(otherAction).toHaveFocus();
        if (focus === "moves and then blurs") otherAction.blur();
      }

      await act(async () => {
        replacementSession.resolve(jsonResponse({ authenticated: true, user: replacementUser }));
      });

      const accountLink = screen.getByRole("link", { name: /new@example.com/ });
      expect(accountLink).toBeVisible();
      expect(accountLink).toHaveAttribute("href", "/ru/account");
      const expectedFocus = focus === "is left alone" ? accountLink
        : focus === "moves to another control" ? otherAction : document.body;
      expect(expectedFocus).toHaveFocus();
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    }
  );

  it.each(verificationFocusScenarios)("closes the email verification dialog after verification following $focusSource", async ({ control }) => {
    await openPendingVerification(control);
    fetchMock.mockResolvedValueOnce(jsonResponse({
      authenticated: true, user: { ...unverifiedUser, email_verified: true }
    }));

    await act(async () => {
      window.dispatchEvent(new Event(sessionChangedEvent));
    });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: ruMessages.Auth.header.closeDialogAriaLabel })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /modal@example.com/ })).toHaveFocus();
  });

  it("does not resend from the old dialog before the replacement storage event", async () => {
    const user = await openPendingVerification();
    fetchMock.mockImplementation(async (url) => String(url).endsWith("/api/auth/session")
      ? jsonResponse({ authenticated: true, user: replacementUser })
      : jsonResponse({ status: "accepted" }, 202));

    window.localStorage.setItem(sessionStorageKey, replacementToken);
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: ruMessages.EmailVerification.pending.resend }));

    expect(fetchMock).not.toHaveBeenCalledWith(
      expect.stringContaining("/api/auth/email-verification/request"),
      expect.anything()
    );
    expect(dialog).toBeVisible();

    await act(async () => {
      window.dispatchEvent(new StorageEvent("storage", {
        key: sessionStorageKey, oldValue: modalToken, newValue: replacementToken, storageArea: window.localStorage
      }));
    });

    expect(screen.getByRole("link", { name: /new@example.com/ })).toBeVisible();
    expect(dialog).not.toBeInTheDocument();
  });

  it("keeps the dialog and lets the same unverified session resend the email after a refresh", async () => {
    const user = await openPendingVerification();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ authenticated: true, user: unverifiedUser }))
      .mockResolvedValueOnce(jsonResponse({ status: "accepted" }, 202));

    await act(async () => {
      window.dispatchEvent(new Event(sessionChangedEvent));
    });

    await user.click(screen.getByRole("button", { name: ruMessages.EmailVerification.pending.resend }));

    expect(await screen.findByText(ruMessages.EmailVerification.pending.accepted)).toBeVisible();
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining("/api/auth/email-verification/request"),
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: `Bearer ${modalToken}` })
      })
    );
  });

  it("retains the trusted session when a successful response has invalid JSON syntax", async () => {
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock
      .mockResolvedValueOnce(
        jsonResponse({
          authenticated: true,
          user: {
            tenant_id: "anytoolai",
            region: "ru",
            user_id: "11111111-1111-4111-8111-111111111111",
            email: "header@example.com",
            email_verified: true
          }
        })
      )
      .mockResolvedValueOnce(
        new Response("not-json", { status: 200 })
      );

    renderHeaderAccount();

    expect(await screen.findByText("header@example.com")).toBeVisible();

    act(() => {
      window.dispatchEvent(new Event(sessionChangedEvent));
    });

    await waitFor(() =>
      expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token")
    );
    expect(await screen.findByText("header@example.com")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("clears the trusted session and dispatches a session change after a 401", async () => {
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "unauthorized" }, 401));

    try {
      renderHeaderAccount();

      await waitFor(() =>
        expect(window.localStorage.getItem(sessionStorageKey)).toBeNull()
      );
      expect(sessionChangedListener).toHaveBeenCalledTimes(1);
      expect(await screen.findByRole("button", { name: "Войти" })).toBeVisible();
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it("ignores a stale 401 after the bearer changes", async () => {
    const sessionChangedListener = vi.fn();
    let resolveSession: (response: Response) => void = () => undefined;
    const sessionRequest = new Promise<Response>((resolve) => {
      resolveSession = resolve;
    });

    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    window.localStorage.setItem(sessionStorageKey, "token-a");
    fetchMock.mockReturnValueOnce(sessionRequest).mockResolvedValueOnce(jsonResponse({
      authenticated: true,
      user: { tenant_id: "anytoolai", region: "ru", user_id: "11111111-1111-4111-8111-111111111111", email: "new@example.com", email_verified: true }
    }));

    try {
      renderHeaderAccount();

      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      window.localStorage.setItem(sessionStorageKey, "token-b");

      await act(async () => {
        resolveSession(jsonResponse({ detail: "unauthorized" }, 401));
      });

      expect(window.localStorage.getItem(sessionStorageKey)).toBe("token-b");
      expect(sessionChangedListener).not.toHaveBeenCalled();
      expect(screen.queryByRole("button", { name: "Войти" })).not.toBeInTheDocument();
      expect(await screen.findByText("new@example.com")).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it("ignores a stale successful response after the bearer changes", async () => {
    let resolveSession: (response: Response) => void = () => undefined;
    const sessionRequest = new Promise<Response>((resolve) => {
      resolveSession = resolve;
    });

    window.localStorage.setItem(sessionStorageKey, "token-a");
    fetchMock.mockReturnValueOnce(sessionRequest).mockResolvedValueOnce(jsonResponse({
      authenticated: true,
      user: { tenant_id: "anytoolai", region: "ru", user_id: "11111111-1111-4111-8111-111111111111", email: "new@example.com", email_verified: true }
    }));

    renderHeaderAccount();

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    window.localStorage.setItem(sessionStorageKey, "token-b");

    await act(async () => {
      resolveSession(
        jsonResponse({
          authenticated: true,
          user: {
            tenant_id: "anytoolai",
            region: "ru",
            user_id: "22222222-2222-4222-8222-222222222222",
            email: "user-a@example.com",
            email_verified: true
          }
        })
      );
    });

    expect(screen.queryByText("user-a@example.com")).not.toBeInTheDocument();
    expect(await screen.findByText("new@example.com")).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("retains the trusted session after a transient 500 response", async () => {
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ detail: { code: "internal_server_error" } }, 500)
    );

    try {
      renderHeaderAccount();

      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
      expect(sessionChangedListener).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Аккаунт" })).not.toBeDisabled();
      expect(screen.queryByRole("button", { name: "Войти" })).not.toBeInTheDocument();

      fetchMock.mockResolvedValueOnce(
        jsonResponse({
          authenticated: true,
          user: {
            tenant_id: "anytoolai",
            region: "ru",
            user_id: "11111111-1111-4111-8111-111111111111",
            email: "header@example.com",
            email_verified: true
          }
        })
      );
      fireEvent.click(screen.getByRole("button", { name: "Аккаунт" }));

      expect(await screen.findByText("header@example.com")).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it("retains the trusted session during a transient network failure", async () => {
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockRejectedValueOnce(new TypeError("network unavailable"));

    renderHeaderAccount();

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
    expect(screen.getByRole("button", { name: "Аккаунт" })).not.toBeDisabled();
    expect(screen.queryByRole("button", { name: "Войти" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("times out while reading a stalled successful response body", async () => {
    vi.useFakeTimers();
    window.localStorage.setItem(sessionStorageKey, "session-token");
    const sessionChangedListener = vi.fn();
    const requestSignals: AbortSignal[] = [];
    let bodyController: ReadableStreamDefaultController<Uint8Array> | undefined;
    let bodySettled = false;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        bodyController = controller;
      }
    });

    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    fetchMock.mockImplementationOnce(async (_input, init) => {
      if (!(init?.signal instanceof AbortSignal)) {
        throw new Error("expected request abort signal");
      }

      requestSignals.push(init.signal);
      init.signal.addEventListener(
        "abort",
        () => {
          bodySettled = true;
          bodyController?.error(
            new DOMException("Request aborted", "AbortError")
          );
        },
        { once: true }
      );

      return new Response(body, {
        status: 200,
        headers: { "Content-Type": "application/json" }
      });
    });

    try {
      renderHeaderAccount();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(requestSignals[0]?.aborted).toBe(false);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(requestTimeoutMs);
      });

      expect(requestSignals[0]?.aborted).toBe(true);
      expect(screen.getByRole("button", { name: "Аккаунт" })).not.toBeDisabled();
      expect(screen.queryByRole("button", { name: "Войти" })).not.toBeInTheDocument();
      expect(window.localStorage.getItem(sessionStorageKey)).toBe(
        "session-token"
      );
      expect(sessionChangedListener).not.toHaveBeenCalled();
      expect(fetchMock).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
      if (!bodySettled) {
        bodyController?.error(new DOMException("Test cleanup", "AbortError"));
      }
    }
  });
});

import { paidState } from "../fixtures/paid-access";
import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AccountClient } from "@/features/account";
import ptMessages from "@/messages/pt.json";
import ruMessages from "@/messages/ru.json";
import {
  requestTimeoutMs,
  sessionChangedEvent,
  sessionStorageKey
} from "@/shared/api/auth";
import { HeaderAccount } from "@/shared/ui/HeaderAccount";
import { savedPurchase } from "../fixtures/purchase";
import { renderWithIntl } from "../setup/render-with-intl";

const fetchMock = vi.fn<typeof fetch>();
const purchasesFetchMock = vi.fn<typeof fetch>();

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" }
  });
}

const accountUser = {
  tenant_id: "anytoolai",
  region: "ru",
  user_id: "11111111-1111-4111-8111-111111111111",
  email: "account@example.com",
  email_verified: true
};

function sessionResponse(email = accountUser.email) {
  return jsonResponse({ authenticated: true, user: { ...accountUser, email } });
}

function deferredResponse() {
  let resolveResponse: (response: Response) => void = () => undefined;
  const promise = new Promise<Response>((resolve) => {
    resolveResponse = resolve;
  });
  return { promise, resolveResponse };
}

function renderAccountClient(locale: "ru" | "pt" = "ru", withHeader = false) {
  const messages = locale === "pt" ? ptMessages : ruMessages;
  return renderWithIntl(
    <>
      {withHeader ? <header><HeaderAccount languageTag="ru" /></header> : null}
      <AccountClient languageTag={locale === "pt" ? "pt-BR" : "ru"} />
    </>,
    {
      locale,
      messages: {
        Auth: messages.Auth,
        Account: messages.Account,
        Billing: messages.Billing,
        Purchase: messages.Purchase,
        CatalogPreview: messages.CatalogPreview,
        EmailVerification: messages.EmailVerification
      }
    }
  );
}

describe("direct account authentication and session", () => {
  beforeEach(() => {
    window.localStorage.clear();
    fetchMock.mockReset();
    purchasesFetchMock.mockReset().mockImplementation(async () => jsonResponse({ purchases: [{ ...savedPurchase, created_at: "2026-10-27T12:00:00Z" }], next_cursor: null }));
    vi.stubGlobal("fetch", ((input, init) => String(input).endsWith("/api/purchase-intents/" + savedPurchase.purchase_intent_id)
      ? Promise.resolve(jsonResponse(savedPurchase)) : String(input).endsWith("/api/paid-access") ? Promise.resolve(Response.json(paidState({ access_revision: 0, grants: [], allowances: [], products: [], effective_until: null }))) : String(input).endsWith("/api/paid-usage") ? Promise.resolve(Response.json({ access_revision: 0, items: [] })) : String(input).endsWith("/api/purchase-intents")
      ? purchasesFetchMock(input, init) : String(input).includes("/api/purchase-intents/current?")
        ? Promise.resolve(jsonResponse({ purchase: null })) : fetchMock(input, init)) satisfies typeof fetch);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("retains a marked product through sign-in, resend, recheck and resolution to an exact URL", async () => {
    const user = userEvent.setup();
    const productId = savedPurchase.product_id;
    const address = "/ru/account?purchaseUnavailable=1&product=proposal_ai#billing";
    window.history.replaceState({}, "", address);
    const original = window.fetch;
    const current = vi.fn(async () => jsonResponse({ purchase: { ...savedPurchase, state: "created" } }));
    vi.stubGlobal("fetch", ((input, init) => String(input).endsWith("/api/purchase-intents/current?product_id=proposal_ai")
      ? current() : original(input, init)) satisfies typeof fetch);
    fetchMock.mockResolvedValueOnce(jsonResponse({
      status: "authenticated", token: "login-token", user: { ...accountUser, email_verified: false }
    })).mockResolvedValueOnce(jsonResponse({ status: "accepted" }, 202)).mockResolvedValueOnce(sessionResponse());
    purchasesFetchMock.mockImplementation(async () => jsonResponse({ purchases: [], next_cursor: null }));
    try {
      renderWithIntl(<AccountClient languageTag="ru" initialTarget={{ kind: "product", productId, notice: true }} />,
        { locale: "ru", messages: ruMessages });
      await user.type(await screen.findByLabelText("Email"), accountUser.email);
      await user.type(screen.getByLabelText("Пароль"), "existing-password");
      await user.click(screen.getByRole("button", { name: "Войти" }));
      await user.click(await screen.findByRole("button", { name: ruMessages.EmailVerification.pending.resend }));
      await screen.findByText(ruMessages.EmailVerification.pending.accepted);
      expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ email: accountUser.email, password: "existing-password" }));
      expect(fetchMock.mock.calls[1][1]?.body).toBe(JSON.stringify({ checkout_product_id: productId }));
      expect(current).not.toHaveBeenCalled();
      expect(purchasesFetchMock).not.toHaveBeenCalled();
      expect(window.location.href).toContain(address);
      await user.click(screen.getByRole("button", { name: ruMessages.Account.authenticated.checkVerificationAction }));
      await screen.findByText(ruMessages.Purchase.acceptedTerms);
      const billing = screen.getByRole("region", { name: ruMessages.Billing.title });
      expect(within(billing).getByText(ruMessages.Account.purchaseUnavailable)).toBeVisible();
      expect(window.location.href).toContain(`/ru/account?purchaseUnavailable=1&purchase=${savedPurchase.purchase_intent_id}#billing`);
      await user.selectOptions(within(billing).getByRole("combobox"), "");
      expect(window.location.search).toBe("");
      expect(screen.queryByText(ruMessages.Account.purchaseUnavailable)).toBeNull();
      expect(fetchMock).toHaveBeenCalledTimes(3);
    } finally {
      window.history.replaceState({}, "", "/");
    }
  });

  it("gates authorization until email is rechecked without losing the request URL", async () => {
    window.localStorage.setItem(sessionStorageKey, "parent-token");
    window.history.replaceState({}, "", "/ru/backend/authorize?state=pending-pkce");
    fetchMock.mockResolvedValueOnce(jsonResponse({ authenticated: true, user: { ...accountUser, email_verified: false } }));
    renderWithIntl(<AccountClient languageTag="ru" requireVerifiedEmailForChildren><button>Authorize product</button></AccountClient>, {
      locale: "ru", messages: ruMessages,
    });
    const recheck = await screen.findByRole("button", { name: ruMessages.Account.authenticated.checkVerificationAction });
    expect(screen.queryByRole("button", { name: "Authorize product" })).not.toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(sessionResponse());
    fireEvent.click(recheck);
    expect(await screen.findByRole("button", { name: "Authorize product" })).toBeVisible();
    expect(window.location.search).toBe("?state=pending-pkce");
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("parent-token");
    window.history.replaceState({}, "", "/");
  });

  it("renders direct login and registration without loading commerce APIs", async () => {
    renderAccountClient();

    expect(
      await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })
    ).toBeVisible();
    expect(
      screen.getByRole("heading", { name: ruMessages.Account.title })
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Вход" })
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Регистрация" })
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Забыли пароль?" })).toHaveAttribute(
      "href",
      "/ru/forgot-password"
    );
    expect(
      screen.queryByRole("region", { name: ruMessages.Account.products.title })
    ).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(purchasesFetchMock).not.toHaveBeenCalled();
  });

  it.each([
    ["ru", true],
    ["ru", false],
    ["pt", true],
    ["pt", false]
  ] as const)(
    "shows compact identity and only owned purchase cards in %s (email verified: %s)",
    async (locale, emailVerified) => {
      const messages = locale === "pt" ? ptMessages : ruMessages;
      window.localStorage.setItem(sessionStorageKey, "session-token");
      fetchMock.mockResolvedValueOnce(
        jsonResponse({
          authenticated: true,
          user: { ...accountUser, email_verified: emailVerified }
        })
      );

      renderAccountClient(locale);

      expect(await screen.findByText(accountUser.email)).toBeVisible();
      expect(
        screen.getByText(
          emailVerified
            ? messages.Account.authenticated.emailVerified
            : messages.Account.authenticated.emailUnverified
        )
      ).toBeVisible();
      const pendingVerification = screen.queryByRole("heading", {
        name: messages.EmailVerification.pending.title
      });
      if (emailVerified) {
        expect(pendingVerification).not.toBeInTheDocument();
      } else {
        expect(pendingVerification).toBeVisible();
        expect(
          screen.getByRole("button", {
            name: messages.EmailVerification.pending.resend
          })
        ).toBeEnabled();
      }

      const products = screen.getByRole("region", {
        name: messages.Account.products.title
      });
      expect(within(products).getByRole("link", { name: messages.Account.products.allProducts })).toHaveAttribute("href", `/${locale}/products`);
      if (emailVerified) {
        const card = within(await within(products).findByRole("article"));
        expect(card.getByRole("heading", { name: "proposal_ai" })).toBeVisible();
        expect(card.getByText(messages.Account.products.prepared)).toBeVisible();
        expect(card.getByRole("link", { name: messages.Account.products.detailAction })).toHaveAttribute("href", `/${locale}/products/proposal_ai`);
        expect(purchasesFetchMock).toHaveBeenCalledTimes(1);
        expect(purchasesFetchMock.mock.calls[0]?.[1]?.headers).toHaveProperty("Authorization");
      } else {
        expect(within(products).queryByRole("article")).not.toBeInTheDocument();
        expect(purchasesFetchMock).not.toHaveBeenCalled();
      }
      expect(within(products).queryByText("new_published_tool")).not.toBeInTheDocument();
      expect(screen.queryByText(accountUser.user_id)).not.toBeInTheDocument();
      expect(
        screen.getByRole("button", {
          name: messages.Account.authenticated.signOutAction
        })
      ).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/session");
    }
  );

  it("blocks resend before a replacement storage event and allows it for the loaded session", async () => {
    const user = userEvent.setup();
    const unverifiedUser = { ...accountUser, email_verified: false };
    const replacementUser = {
      ...unverifiedUser, user_id: "22222222-2222-4222-8222-222222222222", email: "replacement@example.com"
    };
    const resendName = ruMessages.EmailVerification.pending.resend;
    window.localStorage.setItem(sessionStorageKey, "token-a");
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ authenticated: true, user: unverifiedUser }))
      .mockResolvedValue(jsonResponse({ status: "accepted" }, 202));
    renderAccountClient();
    expect(await screen.findByText(unverifiedUser.email)).toBeVisible();

    window.localStorage.setItem(sessionStorageKey, "token-b");
    await user.click(screen.getByRole("button", { name: resendName }));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByText(unverifiedUser.email)).toBeVisible();

    fetchMock.mockResolvedValueOnce(jsonResponse({ authenticated: true, user: replacementUser }));
    await act(async () => {
      window.dispatchEvent(new StorageEvent("storage", {
        key: sessionStorageKey, oldValue: "token-a", newValue: "token-b", storageArea: window.localStorage
      }));
    });

    expect(screen.getByText(replacementUser.email)).toBeVisible();
    await user.click(screen.getByRole("button", { name: resendName }));
    expect(await screen.findByText(ruMessages.EmailVerification.pending.accepted)).toBeVisible();
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining("/api/auth/email-verification/request"),
      expect.objectContaining({ headers: expect.objectContaining({ Authorization: "Bearer token-b" }) })
    );
  });

  it("synchronizes login and logout events after mounting", async () => {
    renderAccountClient();

    expect(
      await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })
    ).toBeVisible();

    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        authenticated: true,
        user: {
          tenant_id: "anytoolai",
          region: "ru",
          user_id: "11111111-1111-4111-8111-111111111111",
          email: "synced-account@example.com",
          email_verified: true
        }
      })
    );
    window.localStorage.setItem(sessionStorageKey, "session-token");
    act(() => {
      window.dispatchEvent(new Event(sessionChangedEvent));
    });

    expect(await screen.findByText("synced-account@example.com")).toBeVisible();
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/session");

    window.localStorage.removeItem(sessionStorageKey);
    act(() => {
      window.dispatchEvent(new Event(sessionChangedEvent));
    });

    expect(
      await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })
    ).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("revokes the backend session and clears the local bearer token", async () => {
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock
      .mockResolvedValueOnce(
        jsonResponse({
          authenticated: true,
          user: {
            tenant_id: "anytoolai",
            region: "ru",
            user_id: "11111111-1111-4111-8111-111111111111",
            email: "account@example.com",
            email_verified: true
          }
        })
      )
      .mockResolvedValueOnce(jsonResponse({ status: "logged_out" }));
    const user = userEvent.setup();
    renderAccountClient();

    await user.click(await screen.findByRole("button", { name: "Выйти" }));

    await waitFor(() =>
      expect(window.localStorage.getItem(sessionStorageKey)).toBeNull()
    );
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain("/api/auth/logout");
  });

  it.each([true, false])(
    "presents the generated login user directly (email verified: %s)",
    async (emailVerified) => {
      const sessionChangedListener = vi.fn();
      window.addEventListener(sessionChangedEvent, sessionChangedListener);
      fetchMock.mockResolvedValueOnce(
        jsonResponse({
          status: "authenticated",
          token: "login-token",
          user: { ...accountUser, email_verified: emailVerified }
        })
      );
      const user = userEvent.setup();

      try {
        renderAccountClient();
        await user.type(await screen.findByLabelText("Email"), accountUser.email);
        await user.type(screen.getByLabelText("Пароль"), "existing-password");
        await user.click(
          screen.getByRole("button", { name: "Войти" })
        );

        expect(await screen.findByText(accountUser.email)).toBeVisible();
        expect(window.localStorage.getItem(sessionStorageKey)).toBe("login-token");
        expect(sessionChangedListener).toHaveBeenCalledTimes(1);
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/login");
        const requestBody: unknown = JSON.parse(
          String(fetchMock.mock.calls[0]?.[1]?.body)
        );
        expect(requestBody).toEqual({
          email: accountUser.email,
          password: "existing-password"
        });
        if (emailVerified) {
          expect(
            screen.queryByRole("heading", {
              name: ruMessages.EmailVerification.pending.title
            })
          ).not.toBeInTheDocument();
        } else {
          expect(
            screen.getByRole("heading", {
              name: ruMessages.EmailVerification.pending.title
            })
          ).toBeVisible();
        }
      } finally {
        window.removeEventListener(sessionChangedEvent, sessionChangedListener);
      }
    }
  );

  it("registers with both explicit legal confirmations and canonical pt-BR metadata", async () => {
    const password = 'Valid1! Юникод "quote";';
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        status: "registered",
        token: "registered-token",
        user: { ...accountUser, email_verified: false }
      })
    );
    const user = userEvent.setup();
    renderAccountClient("pt");

    await user.click(
      await screen.findByRole("button", {
        name: ptMessages.Auth.modes.register
      })
    );
    await user.type(
      screen.getByLabelText(ptMessages.Auth.fields.emailLabel),
      accountUser.email
    );
    await user.type(
      screen.getByLabelText(ptMessages.Auth.fields.passwordLabel),
      password
    );
    await user.type(
      screen.getByLabelText(ptMessages.Auth.fields.passwordConfirmLabel),
      password
    );
    const submit = screen.getAllByRole("button", {
      name: ptMessages.Auth.actions.createAccount
    })[1];
    await user.click(submit);
    expect(
      screen.getByText(ptMessages.Auth.validation.personalConsentRequired)
    ).toBeVisible();
    expect(fetchMock).not.toHaveBeenCalled();
    const checkboxes = screen.getAllByRole("checkbox");
    await user.click(checkboxes[0]);
    await user.click(submit);
    expect(
      screen.getByText(ptMessages.Auth.validation.offerConsentRequired)
    ).toBeVisible();
    expect(fetchMock).not.toHaveBeenCalled();
    await user.click(checkboxes[1]);
    await user.click(submit);

    expect(await screen.findByText(accountUser.email)).toBeVisible();
    expect(
      screen.getByRole("heading", {
        name: ptMessages.EmailVerification.pending.title
      })
    ).toBeVisible();
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("registered-token");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/register");
    const requestBody: unknown = JSON.parse(
      String(fetchMock.mock.calls[0]?.[1]?.body)
    );
    expect(requestBody).toEqual({
      email: accountUser.email,
      password,
      personal_consent: true,
      offer_consent: true
    });
    expect(fetchMock.mock.calls[0]?.[1]?.headers).toMatchObject({
      "Accept-Language": "pt-BR"
    });
  });

  it("rejects invalid JSON auth success without storing a bearer", async () => {
    fetchMock.mockResolvedValueOnce(
      new Response("invalid-json", { status: 200 })
    );
    const user = userEvent.setup();
    renderAccountClient();
    await user.type(await screen.findByLabelText("Email"), accountUser.email);
    await user.type(screen.getByLabelText("Пароль"), "existing-password");
    await user.click(
      screen.getByRole("button", { name: "Войти" })
    );

    expect(await screen.findByText(ruMessages.Auth.errors.contract)).toBeVisible();
    expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
    expect(screen.getByLabelText("Email")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("clears only the current bearer on a session 401 and dispatches the session change", async () => {
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "unauthorized" }, 401));

    try {
      renderAccountClient();

      expect(
        await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })
      ).toBeVisible();
      expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
      expect(sessionChangedListener).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it.each([
    [
      "500",
      () => jsonResponse({ detail: { code: "internal_server_error" } }, 500)
    ],
    ["503", () => jsonResponse({ detail: "unavailable" }, 503)],
    ["invalid JSON", () => new Response("invalid-json", { status: 200 })]
  ])(
    "preserves the bearer and permits local sign-out after a session %s",
    async (_label, response) => {
      const dispatchEvent = vi.spyOn(window, "dispatchEvent");
      window.localStorage.setItem(sessionStorageKey, "session-token");
      fetchMock.mockResolvedValueOnce(response());
      renderAccountClient();

      expect(await screen.findByRole("alert")).toHaveTextContent(
        ruMessages.Account.sessionError.notice
      );
      expect(
        screen.getByRole("button", {
          name: ruMessages.Account.sessionError.retryAction
        })
      ).toBeVisible();
      expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
      expect(
        screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })
      ).not.toBeInTheDocument();
      expect(
        screen.queryByRole("region", { name: ruMessages.Account.products.title })
      ).not.toBeInTheDocument();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(dispatchEvent).not.toHaveBeenCalled();
      await userEvent.setup().click(screen.getByRole("button", {
        name: "Выйти на этом устройстве"
      }));
      expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
      expect(dispatchEvent).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({ type: sessionChangedEvent })
      );
      expect(await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })).toBeVisible();
      expect(screen.getByLabelText("Email")).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/session");
    }
  );

  it.each([
    ["network failure", new TypeError("network unavailable")],
    ["abort", new DOMException("Request aborted", "AbortError")]
  ])(
    "preserves the bearer and permits local sign-out after a session %s",
    async (_label, error) => {
      const dispatchEvent = vi.spyOn(window, "dispatchEvent");
      window.localStorage.setItem(sessionStorageKey, "session-token");
      fetchMock.mockRejectedValueOnce(error);
      renderAccountClient();

      expect(await screen.findByRole("alert")).toHaveTextContent(
        ruMessages.Account.sessionError.notice
      );
      expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
      expect(
        screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })
      ).not.toBeInTheDocument();
      expect(screen.getByRole("button", {
        name: ruMessages.Account.sessionError.retryAction
      })).toBeVisible();
      expect(dispatchEvent).not.toHaveBeenCalled();
      await userEvent.setup().click(screen.getByRole("button", {
        name: "Выйти на этом устройстве"
      }));
      expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
      expect(dispatchEvent).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({ type: sessionChangedEvent })
      );
      expect(await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })).toBeVisible();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(String(fetchMock.mock.calls[0]?.[0])).toContain("/api/auth/session");
    }
  );

  it("keeps the bearer on timeout and permits immediate local sign-out", async () => {
    vi.useFakeTimers();
    const dispatchEvent = vi.spyOn(window, "dispatchEvent");
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockImplementationOnce(
      (_input, init) => new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener(
          "abort",
          () => reject(new DOMException("Request aborted", "AbortError")),
          { once: true }
        );
      })
    );
    renderAccountClient();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(requestTimeoutMs);
    });

    expect(screen.getByRole("alert")).toHaveTextContent(
      ruMessages.Account.sessionError.notice
    );
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
    expect(
      screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", {
      name: ruMessages.Account.sessionError.retryAction
    })).toBeVisible();
    expect(dispatchEvent).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Выйти на этом устройстве" }));
    expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
    expect(dispatchEvent).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ type: sessionChangedEvent })
    );
    expect(screen.getByRole("heading", { name: ruMessages.Auth.dialogTitle })).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("reloads a replacement bearer instead of signing out the newer session", async () => {
    const dispatchEvent = vi.spyOn(window, "dispatchEvent");
    window.localStorage.setItem(sessionStorageKey, "old-token");
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "unavailable" }, 503))
      .mockResolvedValueOnce(sessionResponse("new@example.com"));
    renderAccountClient();
    const signOut = await screen.findByRole("button", { name: "Выйти на этом устройстве" });
    window.localStorage.setItem(sessionStorageKey, "new-token");

    await userEvent.setup().click(signOut);

    expect(await screen.findByText("new@example.com")).toBeVisible();
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("new-token");
    expect(screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })).not.toBeInTheDocument();
    expect(dispatchEvent).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain("/api/auth/session");
    expect(fetchMock.mock.calls[1]?.[1]?.headers).toMatchObject({ Authorization: "Bearer new-token" });
  });

  it("shows signed-out without announcing a revoke if the failed bearer is already gone", async () => {
    const dispatchEvent = vi.spyOn(window, "dispatchEvent");
    window.localStorage.setItem(sessionStorageKey, "old-token");
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "unavailable" }, 503));
    renderAccountClient();
    const signOut = await screen.findByRole("button", { name: "Выйти на этом устройстве" });
    window.localStorage.removeItem(sessionStorageKey);
    await userEvent.setup().click(signOut);

    expect(await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })).toBeVisible();
    expect(screen.queryByText(ruMessages.Auth.notices.signedOut)).not.toBeInTheDocument();
    expect(dispatchEvent).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("synchronizes the header after local sign-out from a failed session", async () => {
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockImplementation(async () => jsonResponse({ detail: "unavailable" }, 503));
    renderAccountClient("ru", true);
    const signOut = await screen.findByRole("button", { name: "Выйти на этом устройстве" });
    await waitFor(() => expect(screen.getByRole("button", { name: ruMessages.Auth.header.account })).toBeEnabled());
    await userEvent.setup().click(signOut);

    expect(await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })).toBeVisible();
    expect(within(screen.getByRole("banner")).getByRole("button", { name: ruMessages.Auth.header.signIn })).toBeEnabled();
    expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.every(([url]) => String(url).includes("/api/auth/session"))).toBe(true);
  });

  it.each(["success", "401", "503"])("ignores an older session %s after local sign-out and a fresh login", async (result) => {
    const oldSession = deferredResponse();
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock
      .mockReturnValueOnce(oldSession.promise)
      .mockResolvedValueOnce(jsonResponse({ detail: "unavailable" }, 503))
      .mockResolvedValueOnce(jsonResponse({
        status: "authenticated",
        token: "session-token",
        user: { ...accountUser, email: "new@example.com" }
      }));
    renderAccountClient();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    act(() => window.dispatchEvent(new Event(sessionChangedEvent)));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Выйти на этом устройстве" }));
    await user.type(screen.getByLabelText("Email"), "new@example.com");
    await user.type(screen.getByLabelText("Пароль"), "existing-password{Enter}");
    expect(await screen.findByText("new@example.com")).toBeVisible();

    await act(async () => {
      oldSession.resolveResponse(result === "success"
        ? sessionResponse("old@example.com")
        : jsonResponse({ detail: "stale" }, Number(result)));
    });

    expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
    expect(screen.getByText("new@example.com")).toBeVisible();
    expect(screen.queryByText("old@example.com")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(String(fetchMock.mock.calls[2]?.[0])).toContain("/api/auth/login");
  });

  it("retries only the session read after a transient failure", async () => {
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: "unavailable" }, 503))
      .mockResolvedValueOnce(sessionResponse());
    const user = userEvent.setup();

    try {
      renderAccountClient();
      await user.click(
        await screen.findByRole("button", {
          name: ruMessages.Account.sessionError.retryAction
        })
      );

      expect(await screen.findByText(accountUser.email)).toBeVisible();
      expect(
        screen.getByRole("region", { name: ruMessages.Account.products.title })
      ).toBeVisible();
      expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
      expect(fetchMock).toHaveBeenCalledTimes(2);
      for (const [url, init] of fetchMock.mock.calls) {
        expect(String(url)).toContain("/api/auth/session");
        expect(init?.method).toBeUndefined();
        expect(init?.headers).toEqual({ Authorization: "Bearer session-token" });
      }
      expect(sessionChangedListener).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it("shows a retryable error after a session refresh fails instead of showing login", async () => {
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock
      .mockResolvedValueOnce(sessionResponse())
      .mockRejectedValueOnce(new TypeError("network unavailable"));
    renderAccountClient();
    expect(await screen.findByText(accountUser.email)).toBeVisible();

    act(() => window.dispatchEvent(new Event(sessionChangedEvent)));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      ruMessages.Account.sessionError.notice
    );
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
    expect(
      screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("region", { name: ruMessages.Account.products.title })
    ).not.toBeInTheDocument();
  });

  it.each(["success", "401"])("ignores a stale session %s after a newer login event", async (result) => {
    const oldSession = deferredResponse();
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    window.localStorage.setItem(sessionStorageKey, "old-token");
    fetchMock
      .mockReturnValueOnce(oldSession.promise)
      .mockResolvedValueOnce(sessionResponse("new@example.com"));

    try {
      renderAccountClient();
      await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      window.localStorage.setItem(sessionStorageKey, "new-token");
      act(() => window.dispatchEvent(new Event(sessionChangedEvent)));
      expect(await screen.findByText("new@example.com")).toBeVisible();

      await act(async () => {
        oldSession.resolveResponse(result === "401"
          ? jsonResponse({ detail: "unauthorized" }, 401)
          : sessionResponse("old@example.com"));
      });

      expect(window.localStorage.getItem(sessionStorageKey)).toBe("new-token");
      expect(screen.getByText("new@example.com")).toBeVisible();
      expect(screen.queryByText("old@example.com")).not.toBeInTheDocument();
      expect(sessionChangedListener).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it.each(["success", "401"])("recovers the current session after stale %s when storage changed without an event", async (result) => {
    const oldSession = deferredResponse();
    window.localStorage.setItem(sessionStorageKey, "old-token");
    fetchMock.mockReturnValueOnce(oldSession.promise).mockResolvedValueOnce(sessionResponse("new@example.com"));
    renderAccountClient();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    window.localStorage.setItem(sessionStorageKey, "new-token");

    await act(async () => {
      oldSession.resolveResponse(result === "401"
        ? jsonResponse({ detail: "unauthorized" }, 401)
        : sessionResponse("old@example.com"));
    });

    expect(window.localStorage.getItem(sessionStorageKey)).toBe("new-token");
    expect(screen.queryByText("old@example.com")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })).not.toBeInTheDocument();
    expect(await screen.findByText("new@example.com")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("ignores an older session 401 after a newer read of the same bearer succeeds", async () => {
    const oldSession = deferredResponse();
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock
      .mockReturnValueOnce(oldSession.promise)
      .mockResolvedValueOnce(sessionResponse());
    renderAccountClient();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    act(() => window.dispatchEvent(new Event(sessionChangedEvent)));
    expect(await screen.findByText(accountUser.email)).toBeVisible();

    await act(async () => {
      oldSession.resolveResponse(jsonResponse({ detail: "unauthorized" }, 401));
    });

    expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
    expect(screen.getByText(accountUser.email)).toBeVisible();
  });

  it("does not clear a bearer for a session 401 after unmount", async () => {
    const oldSession = deferredResponse();
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockReturnValueOnce(oldSession.promise);
    const { unmount } = renderAccountClient();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    unmount();

    await act(async () => {
      oldSession.resolveResponse(jsonResponse({ detail: "unauthorized" }, 401));
    });

    expect(window.localStorage.getItem(sessionStorageKey)).toBe("session-token");
  });

  it.each(["500", "503", "network failure"])("clears the matching local bearer when logout encounters a %s", async (failure) => {
    window.localStorage.setItem(sessionStorageKey, "session-token");
    fetchMock.mockResolvedValueOnce(sessionResponse());
    if (failure !== "network failure") {
      fetchMock.mockResolvedValueOnce(jsonResponse({ detail: "unavailable" }, Number(failure)));
    } else {
      fetchMock.mockRejectedValueOnce(new TypeError("network unavailable"));
    }
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    const user = userEvent.setup();

    try {
      renderAccountClient();
      await user.click(await screen.findByRole("button", { name: "Выйти" }));

      expect(await screen.findByRole("heading", { name: ruMessages.Auth.dialogTitle })).toBeVisible();
      expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
      expect(sessionChangedListener).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(String(fetchMock.mock.calls[1]?.[0])).toContain("/api/auth/logout");
      expect(fetchMock.mock.calls[1]?.[1]?.headers).toMatchObject({ Authorization: "Bearer session-token" });
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });

  it.each(["success", "failure"])("preserves a newer login when an older logout finishes with %s", async (result) => {
    const oldLogout = deferredResponse();
    window.localStorage.setItem(sessionStorageKey, "old-token");
    fetchMock
      .mockResolvedValueOnce(sessionResponse("old@example.com"))
      .mockReturnValueOnce(oldLogout.promise)
      .mockResolvedValueOnce(jsonResponse({
        status: "authenticated", token: "new-token",
        user: { ...accountUser, email: "new@example.com" }
      }));
    const sessionChangedListener = vi.fn();
    window.addEventListener(sessionChangedEvent, sessionChangedListener);
    try {
      renderAccountClient();
      fireEvent.click(await screen.findByRole("button", { name: "Выйти" }));
      expect(window.localStorage.getItem(sessionStorageKey)).toBeNull();
      expect(sessionChangedListener).toHaveBeenCalledTimes(1);
      const email = screen.getByLabelText("Email");
      fireEvent.change(email, { target: { value: "new@example.com" } });
      fireEvent.change(screen.getByLabelText("Пароль", { exact: true }), { target: { value: "Synthetic-password-123!" } });
      fireEvent.submit(email.closest("form")!);
      expect(await screen.findByText("new@example.com")).toBeVisible();
      expect(sessionChangedListener).toHaveBeenCalledTimes(2);

      await act(async () => {
        oldLogout.resolveResponse(result === "success"
          ? jsonResponse({ status: "logged_out" })
          : jsonResponse({ detail: "unavailable" }, 503));
      });

      expect(window.localStorage.getItem(sessionStorageKey)).toBe("new-token");
      expect(screen.getByText("new@example.com")).toBeVisible();
      expect(screen.queryByRole("heading", { name: ruMessages.Auth.dialogTitle })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Выйти" })).toBeEnabled();
      expect(sessionChangedListener).toHaveBeenCalledTimes(2);
      expect(fetchMock).toHaveBeenCalledTimes(3);
      expect(fetchMock.mock.calls[1]?.[1]?.headers).toMatchObject({ Authorization: "Bearer old-token" });
    } finally {
      window.removeEventListener(sessionChangedEvent, sessionChangedListener);
    }
  });
});

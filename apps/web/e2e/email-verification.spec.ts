import { expect, openHeader, test } from "./portal-test";
import type { Locator, Page } from "@playwright/test";
import pt from "../src/messages/pt.json";
import { emptyPaidState } from "../tests/fixtures/paid-access";
import { savedPurchase } from "../tests/fixtures/purchase";

const sessionStorageKey = "anytoolai_session_token_v1";
type MockUser = {
  tenant_id: string;
  region: string;
  user_id: string;
  email: string;
  email_verified: boolean;
};

function mockUser(email: string, emailVerified = false): MockUser {
  return {
    tenant_id: "anytoolai",
    region: "ru",
    user_id: "11111111-1111-4111-8111-111111111111",
    email,
    email_verified: emailVerified
  };
}

async function completeRegistrationForm(
  scope: Locator,
  email: string,
  password = "Valid-password-123!"
) {
  await scope
    .locator(".auth-mode-row")
    .getByRole("button", { name: /Регистрация|Criar conta|Registrierung/ })
    .click();
  await scope.locator('input[type="email"]').fill(email);
  await scope.locator('input[type="password"]').first().fill(password);
  await scope.locator('input[type="password"]').nth(1).fill(password);
  for (const checkbox of await scope.getByRole("checkbox").all()) {
    await checkbox.check();
  }
}

async function installSession(page: Page, token: string) {
  await page.addInitScript(
    ({ key, value }) => window.localStorage.setItem(key, value),
    { key: sessionStorageKey, value: token }
  );
}

test("registration shows guidance but leaves password-policy authority to the API", async ({
  page
}) => {
  const requests: unknown[] = [];
  await page.route("**/api/auth/register", async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({
      status: 400,
      contentType: "application/json",
      body: JSON.stringify({
        detail: { code: "password_policy_not_met" }
      })
    });
  });

  await page.goto("/ru/account");
  const scope = page.getByRole("main");
  await completeRegistrationForm(scope, "policy@example.com", "Aa1!aaaaaaa");
  const password = scope.getByLabel("Пароль", { exact: true });
  await expect(password).toHaveAccessibleDescription("От 12 до 128 символов.");
  await expect(password).toHaveAttribute("autocomplete", "new-password");
  await expect(scope.getByLabel("Повторите пароль")).toHaveAttribute("autocomplete", "new-password");
  await scope.getByRole("button", { name: /Создать аккаунт/ }).click();

  await expect(
    scope.getByText("Пароль должен содержать от 12 до 128 символов.")
  ).toBeVisible();
  expect(requests).toEqual([
    {
      email: "policy@example.com",
      password: "Aa1!aaaaaaa",
      personal_consent: true,
      offer_consent: true
    }
  ]);
});

test("registration submits decomposed Unicode and surrounding spaces verbatim", async ({
  page
}) => {
  const password = " α\u0301βγδεζηθικ ";
  const requests: unknown[] = [];
  const user = mockUser("unicode@example.com");

  await page.route("**/api/auth/register", async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "registered", token: "unicode-session", user })
    });
  });
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });

  await page.goto("/ru/account");
  const scope = page.getByRole("main");
  await completeRegistrationForm(scope, user.email, password);
  await scope.getByRole("button", { name: /Создать аккаунт/ }).click();

  await expect(
    scope.getByRole("heading", { name: "Подтвердите email", exact: true })
  ).toBeVisible();
  expect(requests).toEqual([
    {
      email: user.email,
      password,
      personal_consent: true,
      offer_consent: true
    }
  ]);
});

test("login keeps existing-credential validation and exposes unverified recovery", async ({
  page
}) => {
  const user = mockUser("login-unverified@example.com");
  const loginRequests: unknown[] = [];
  await page.route("**/api/auth/login", async (route) => {
    loginRequests.push(route.request().postDataJSON());
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "authenticated", token: "login-session", user })
    });
  });
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });

  await page.goto("/ru/account");
  const main = page.getByRole("main");
  await main.getByLabel("Email").fill(user.email);
  await main.getByLabel("Пароль").fill("password");
  await main
    .getByRole("button", { name: "Войти", exact: true })
    .click();

  await expect(
    main.getByRole("heading", { name: "Подтвердите email", exact: true })
  ).toBeVisible();
  await expect(
    main.getByRole("button", { name: "Отправить письмо ещё раз" })
  ).toBeVisible();
  expect(loginRequests).toEqual([{ email: user.email, password: "password" }]);
  await expect
    .poll(() => page.evaluate((key) => window.localStorage.getItem(key), sessionStorageKey))
    .toBe("login-session");
});

test("account registration and resend use the canonical pt-BR language tag", async ({
  page
}) => {
  const user = mockUser("account-pt@example.com");
  const registrationHeaders: Array<string | null> = [];
  const resendRequests: Array<{
    authorization: string | null;
    languageTag: string | null;
    body: unknown;
  }> = [];
  await page.route("**/api/auth/register", async (route) => {
    registrationHeaders.push(await route.request().headerValue("accept-language"));
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "registered", token: "account-session", user })
    });
  });
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });
  await page.route("**/api/auth/email-verification/request", async (route) => {
    resendRequests.push({
      authorization: await route.request().headerValue("authorization"),
      languageTag: await route.request().headerValue("accept-language"),
      body: route.request().postDataJSON()
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "accepted" })
    });
  });

  await page.goto("/pt/account");
  const scope = page.getByRole("main");
  await completeRegistrationForm(scope, user.email);
  await scope.getByRole("button", { name: "Criar conta" }).last().click();
  await expect(scope.getByText("Verifique seu e-mail")).toBeVisible();
  await scope.getByRole("button", { name: "Enviar o e-mail de verificação novamente" }).click();
  await expect(
    scope.getByText(/Se outra mensagem puder ser enviada/)
  ).toBeVisible();

  expect(registrationHeaders).toEqual(["pt-BR"]);
  expect(resendRequests).toEqual([
    {
      authorization: "Bearer account-session",
      languageTag: "pt-BR",
      body: {}
    }
  ]);
});

test("header registration sends its canonical language tag and stays authenticated", async ({
  page
}) => {
  const user = mockUser("header-de@example.com");
  const languageTags: Array<string | null> = [];
  await page.addInitScript(() => {
    window.localStorage.setItem("anytoolai_cookie_notice_v1", "accepted");
  });
  await page.route("**/api/auth/register", async (route) => {
    languageTags.push(await route.request().headerValue("accept-language"));
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "registered", token: "header-session", user })
    });
  });
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });

  await page.goto("/de");
  await (await openHeader(page)).getByRole("button", { name: "Anmelden" }).click();
  const dialog = page.getByRole("dialog");
  await completeRegistrationForm(dialog, user.email);
  await dialog.getByRole("button", { name: "Konto erstellen" }).click();

  await expect(dialog.getByText("E-Mail bestätigen")).toBeVisible();
  expect(languageTags).toEqual(["de"]);
  await expect
    .poll(() => page.evaluate((key) => window.localStorage.getItem(key), sessionStorageKey))
    .toBe("header-session");
});

test("account reload derives pending state from session and resends without an email address", async ({
  page
}) => {
  const user = mockUser("account-pending@example.com");
  const resendRequests: Array<{
    authorization: string | null;
    languageTag: string | null;
    body: unknown;
  }> = [];
  await installSession(page, "account-session");
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });
  await page.route("**/api/auth/email-verification/request", async (route) => {
    resendRequests.push({
      authorization: await route.request().headerValue("authorization"),
      languageTag: await route.request().headerValue("accept-language"),
      body: route.request().postDataJSON()
    });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "accepted" })
    });
  });

  await page.goto("/ru/account");
  const main = page.getByRole("main");
  await expect(
    main.getByRole("heading", { name: "Подтвердите email", exact: true })
  ).toBeVisible();
  await main.getByRole("button", { name: "Отправить письмо ещё раз" }).click();
  await expect(
    main.getByText("Если можно отправить новое письмо, оно уже в пути. Проверьте почту.")
  ).toBeVisible();

  expect(resendRequests).toEqual([
    {
      authorization: "Bearer account-session",
      languageTag: "ru",
      body: {}
    }
  ]);
});

test("fragment token stays memory-only, waits for sign-in and verifies without replacing bearer", async ({
  page
}) => {
  const user = mockUser("verify@example.com");
  let verified = false;
  let confirmRequests = 0;
  const sessionFacts: boolean[] = [];
  await page.route("**/api/auth/login", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "authenticated", token: "existing-bearer", user })
    });
  });
  await page.route("**/api/auth/email-verification/confirm", async (route) => {
    confirmRequests += 1;
    expect(await route.request().headerValue("authorization")).toBe(
      "Bearer existing-bearer"
    );
    expect(route.request().postDataJSON()).toEqual({ token: "fragment-token" });
    verified = true;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "verified" })
    });
  });
  await page.route("**/api/auth/session", async (route) => {
    sessionFacts.push(verified);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        authenticated: true,
        user: { ...user, email_verified: verified }
      })
    });
  });

  await page.goto("/ru/verify-email#token=fragment-token");
  await expect(page).toHaveURL(/\/ru\/verify-email$/);
  expect(confirmRequests).toBe(0);
  await expect(page.getByRole("heading", { name: "Войдите, чтобы подтвердить email" })).toBeVisible();
  const browserPersistence = await page.evaluate(() => ({
    local: Array.from({ length: window.localStorage.length }, (_, index) => [
      window.localStorage.key(index),
      window.localStorage.getItem(window.localStorage.key(index) ?? "")
    ]),
    session: Array.from({ length: window.sessionStorage.length }, (_, index) => [
      window.sessionStorage.key(index),
      window.sessionStorage.getItem(window.sessionStorage.key(index) ?? "")
    ]),
    cookies: document.cookie,
    search: window.location.search
  }));
  expect(JSON.stringify(browserPersistence)).not.toContain("fragment-token");
  expect(browserPersistence.search).toBe("");

  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Пароль").fill("password");
  await page
    .getByRole("main")
    .getByRole("button", { name: "Войти", exact: true })
    .click();
  await expect(page.getByRole("button", { name: "Подтвердить email" })).toBeVisible();
  expect(confirmRequests).toBe(0);

  await page.getByRole("button", { name: "Подтвердить email" }).click();
  await expect(page.getByRole("heading", { name: "Email подтверждён" })).toBeVisible();
  expect(confirmRequests).toBe(1);
  expect(
    await page.evaluate((key) => window.localStorage.getItem(key), sessionStorageKey)
  ).toBe("existing-bearer");
  await expect.poll(() => sessionFacts.includes(true)).toBe(true);
});

test("wrong authenticated account can switch without losing the in-memory verification token", async ({
  page
}) => {
  const wrongUser = mockUser("wrong-account@example.com", true);
  const correctUser = mockUser("correct-account@example.com");
  let confirmRequests = 0;
  await installSession(page, "wrong-account-bearer");
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user: wrongUser })
    });
  });
  await page.route("**/api/auth/email-verification/confirm", async (route) => {
    confirmRequests += 1;
    expect(route.request().postDataJSON()).toEqual({ token: "correct-account-token" });
    if (confirmRequests === 1) {
      await route.fulfill({
        status: 400,
        contentType: "application/json",
        body: JSON.stringify({
          detail: { code: "invalid_or_expired_verification_token" }
        })
      });
      return;
    }
    expect(await route.request().headerValue("authorization")).toBe(
      "Bearer correct-account-bearer"
    );
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "verified" })
    });
  });
  await page.route("**/api/auth/logout", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "logged_out" })
    });
  });
  await page.route("**/api/auth/login", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "authenticated",
        token: "correct-account-bearer",
        user: correctUser
      })
    });
  });

  await page.goto("/ru/verify-email#token=correct-account-token");
  await expect(page).toHaveURL(/\/ru\/verify-email$/);
  await expect(
    page.getByRole("heading", { name: "Подтвердите email", exact: true })
  ).toBeVisible();
  await expect(
    page.getByRole("main").getByText(wrongUser.email, { exact: true })
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Email уже подтверждён", exact: true })
  ).toHaveCount(0);

  await page.getByRole("button", { name: "Подтвердить email" }).click();
  await expect(
    page.getByText(
      "Ссылка подтверждения недействительна, истекла или уже была использована."
    )
  ).toBeVisible();

  await page.getByRole("button", { name: "Выйти и сменить аккаунт" }).click();
  await expect(
    page.getByRole("heading", { name: "Войдите, чтобы подтвердить email" })
  ).toBeVisible();
  expect(
    await page.evaluate((key) => window.localStorage.getItem(key), sessionStorageKey)
  ).toBeNull();

  await page.getByLabel("Email").fill(correctUser.email);
  await page.getByLabel("Пароль").fill("password");
  await page.getByRole("main").getByRole("button", { name: "Войти", exact: true }).click();
  await expect(page.getByRole("button", { name: "Подтвердить email" })).toBeVisible();
  await page.getByRole("button", { name: "Подтвердить email" }).click();

  await expect(page.getByRole("heading", { name: "Email подтверждён" })).toBeVisible();
  expect(confirmRequests).toBe(2);
});

test("transient session failure retries in place and preserves the verification capability", async ({
  page
}) => {
  const user = mockUser("retry-verification@example.com");
  let sessionRequests = 0;
  const confirmationTokens: string[] = [];
  await installSession(page, "retry-session");
  await page.route("**/api/auth/session", async (route) => {
    sessionRequests += 1;
    if (sessionRequests === 1) {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ detail: { code: "internal_server_error" } })
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });
  await page.route("**/api/auth/email-verification/confirm", async (route) => {
    confirmationTokens.push(route.request().postDataJSON().token);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "verified" })
    });
  });

  await page.goto("/ru/verify-email#token=retry-fragment-token");

  await expect(page).toHaveURL(/\/ru\/verify-email$/);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "Сервис временно недоступен"
  );
  await page
    .getByRole("button", { name: "Повторить загрузку сессии" })
    .click();
  await expect(
    page.getByRole("button", { name: "Подтвердить email" })
  ).toBeVisible();
  await page.getByRole("button", { name: "Подтвердить email" }).click();

  await expect(
    page.getByRole("heading", { name: "Email подтверждён" })
  ).toBeVisible();
  expect(confirmationTokens).toEqual(["retry-fragment-token"]);
});

test("invalid, expired, or used verification capability has one generic error", async ({
  page
}) => {
  const user = mockUser("invalid-token@example.com");
  await installSession(page, "invalid-token-session");
  await page.route("**/api/auth/session", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ authenticated: true, user })
    });
  });
  await page.route("**/api/auth/email-verification/confirm", async (route) => {
    await route.fulfill({
      status: 400,
      contentType: "application/json",
      body: JSON.stringify({
        detail: { code: "invalid_or_expired_verification_token" }
      })
    });
  });

  await page.goto("/ru/verify-email#token=used-or-expired-token");
  await page.getByRole("button", { name: "Подтвердить email" }).click();

  await expect(
    page.getByText(
      "Ссылка подтверждения недействительна, истекла или уже была использована."
    )
  ).toBeVisible();
});

test("logged-out verification without a token requires normal sign-in", async ({
  page
}) => {
  let resendRequests = 0;
  await page.route("**/api/auth/email-verification/request", async (route) => {
    resendRequests += 1;
    await route.abort();
  });

  await page.goto("/ru/verify-email");

  await expect(
    page.getByText(
      "Войдите обычным способом, затем запросите письмо подтверждения в аккаунте."
    )
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Войти" })).toHaveAttribute(
    "href",
    "/ru/account"
  );
  await expect(page.getByRole("button", { name: /Отправить письмо/ })).toHaveCount(0);
  expect(resendRequests).toBe(0);
});

// Synthetic mail delivery. The API tests check the actual URL builder and token rotation.
for (const entry of ["account", "header"] as const) {
  test(`checkout verification from ${entry} keeps the Kernel notice only in the original tab`, async ({ page, context }) => {
    const user = mockUser("buyer@example.com");
    const product = "proposal_ai";
    const marked = "/pt/account?purchaseUnavailable=1&";
    const address = marked + "product=proposal_ai#billing";
    const unrelated = {
      product_id: "brief_decoder", purchase_intent_id: "55555555-5555-4555-8555-555555555555",
      state: "linked", created_at: "2026-10-27T12:00:00Z"
    };
    const mails: string[] = [];
    const currentReads: string[] = [];
    const unexpected: string[] = [];
    let confirmations = 0;
    await context.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
    await context.route("**/api/**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname;
      if (path === "/api/auth/session") return route.fulfill({ json: { authenticated: true, user } });
      if (path === "/api/auth/register" || path === "/api/auth/email-verification/request") {
        const registration = path.endsWith("/register");
        const body = request.postDataJSON();
        expect(body).toEqual(registration
          ? { email: user.email, password: "Valid-password-123!", personal_consent: true, offer_consent: true, checkout_product_id: product }
          : { checkout_product_id: product });
        expect(await request.headerValue("accept-language")).toBe("pt-BR");
        if (!registration) expect(await request.headerValue("authorization")).toBe("Bearer buyer-session");
        mails.push("/pt/verify-email#" + new URLSearchParams({ token: registration ? "first-mail" : "second-mail", product: body.checkout_product_id }));
        return route.fulfill({ json: registration ? { status: "registered", token: "buyer-session", user } : { status: "accepted" } });
      }
      if (path === "/api/auth/email-verification/confirm") {
        expect(request.postDataJSON()).toEqual({ token: "second-mail" });
        expect(await request.headerValue("authorization")).toBe("Bearer buyer-session");
        confirmations++;
        user.email_verified = true;
        return route.fulfill({ json: { status: "verified" } });
      }
      if (request.method() === "GET" && path === "/api/catalog/free-quota/proposal_ai") {
        return route.fulfill({ status: 404, json: { detail: { code: "free_quota_source_not_found" } } });
      }
      if (path === "/api/catalog/products/proposal_ai") {
        return route.fulfill({ status: 404, json: { detail: { code: "catalog_product_not_found" } } });
      }
      if (request.method() === "GET" && user.email_verified) {
        if (path === "/api/purchase-intents") return route.fulfill({ json: { purchases: [unrelated], next_cursor: null } });
        if (path === "/api/purchase-intents/current") {
          currentReads.push(url.searchParams.get("product_id")!);
          return route.fulfill({ json: { purchase: entry === "header" ? savedPurchase : null } });
        }
        if (path === "/api/purchase-intents/" + savedPurchase.purchase_intent_id) return route.fulfill({ json: savedPurchase });
        if (path === "/api/paid-access") return route.fulfill({ json: emptyPaidState() });
        if (path === "/api/paid-usage") return route.fulfill({ json: { access_revision: 0, items: [] } });
      }
      unexpected.push(request.method() + " " + path);
      return route.fulfill({ status: 503, json: {} });
    });

    await page.goto("/pt/products/proposal_ai?from=paid-start-denied");
    await expect(page).toHaveURL(address);
    const notice = page.getByText(pt.Account.purchaseUnavailable);
    await expect(notice).toBeVisible();
    if (entry === "header") await (await openHeader(page)).getByRole("button", { name: pt.Auth.header.signIn }).click();
    const form = page.getByRole(entry === "header" ? "dialog" : "main");
    await completeRegistrationForm(form, user.email);
    await expect(form.getByRole("checkbox")).toHaveCount(2);
    await form.getByRole("button", { name: pt.Auth.actions.createAccount }).last().click();
    await expect(form.getByText(pt.EmailVerification.pending.title)).toBeVisible();
    await expect(page).toHaveURL(address);
    await expect(notice).toBeVisible();
    await form.getByRole("button", { name: pt.EmailVerification.pending.resend }).click();
    await expect(form.getByText(pt.EmailVerification.pending.accepted)).toBeVisible();
    if (entry === "header") await page.keyboard.press("Escape");
    await expect(page).toHaveURL(address);
    await expect(notice).toBeVisible();
    expect(mails).toEqual(["/pt/verify-email#token=first-mail&product=proposal_ai", "/pt/verify-email#token=second-mail&product=proposal_ai"]);
    expect(currentReads).toEqual([]);
    expect(unexpected).toEqual([]);

    const mail = await context.newPage();
    await mail.goto(mails[1]);
    await expect(mail).toHaveURL("/pt/verify-email");
    await expect(mail.locator(".locale-switcher")).toHaveCount(0);
    expect(confirmations).toBe(0);
    await mail.getByRole("button", { name: pt.EmailVerification.verify.action }).click();
    const selected = entry === "header" ? "purchase=" + savedPurchase.purchase_intent_id : "product=proposal_ai";
    await expect(mail).toHaveURL("/pt/account?" + selected + "#billing");
    await expect(mail.getByText(pt.Account.purchaseUnavailable)).toHaveCount(0);
    await expect(page).toHaveURL(address);
    await page.getByRole("button", { name: pt.Account.authenticated.checkVerificationAction }).click();
    await expect(page).toHaveURL(marked + selected + "#billing");
    await expect(notice).toBeVisible();
    for (const tab of [mail, page]) {
      await expect(tab.getByRole("heading", { name: unrelated.product_id })).toBeVisible();
      const billing = tab.getByRole("region", { name: pt.Billing.title });
      await expect(billing.getByRole("combobox")).not.toHaveValue(unrelated.purchase_intent_id);
      if (entry === "header") await expect(billing.getByRole("button", { name: pt.Billing.pay })).toBeEnabled();
      else await expect(billing.getByText(pt.CatalogPreview.notFound)).toBeVisible();
    }
    expect(confirmations).toBe(1);
    expect(currentReads).toEqual([product, product]);
    expect(unexpected).toEqual([]);
  });
}

test("two signed-out mail tabs keep independent products through sign-in and explicit verification", async ({ page, context }) => {
  const user = mockUser("two-tabs@example.com");
  const products = ["brief_decoder", "Продукт +/#?%2F&а=1"];
  const reads: string[] = [];
  const confirmed: string[] = [];
  const unexpected: string[] = [];
  await context.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
  await context.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    switch (url.pathname) {
      case "/api/auth/session": return route.fulfill({ json: { authenticated: true, user } });
      case "/api/auth/login":
        expect(request.postDataJSON()).toEqual({ email: user.email, password: "password-123" });
        return route.fulfill({ json: { status: "authenticated", token: "signed-in", user } });
      case "/api/auth/email-verification/confirm":
        confirmed.push(request.postDataJSON().token);
        if (request.postDataJSON().token === "mail-0") {
          return route.fulfill({ status: 400, json: { detail: { code: "invalid_or_expired_verification_token" } } });
        }
        user.email_verified = true;
        return route.fulfill({ json: { status: "verified" } });
      case "/api/auth/email-verification/request":
        // During cooldown the previous letter stays valid.
        expect(request.postDataJSON()).toEqual({ checkout_product_id: products[0] });
        return route.fulfill({ json: { status: "accepted" } });
      case "/api/purchase-intents/current":
        reads.push(url.searchParams.get("product_id")!);
        return route.fulfill({ json: { purchase: null } });
      case "/api/purchase-intents":
        if (request.method() === "GET") return route.fulfill({ json: { purchases: [], next_cursor: null } });
        break;
      case "/api/paid-access": return route.fulfill({ json: emptyPaidState() });
      case "/api/paid-usage": return route.fulfill({ json: { access_revision: 0, items: [] } });
    }
    if (url.pathname.startsWith("/api/catalog/products/")) return route.fulfill({ status: 404, json: { detail: { code: "catalog_product_not_found" } } });
    unexpected.push(url.pathname);
    return route.fulfill({ status: 503, json: {} });
  });
  const tabs = [page, await context.newPage()];
  for (const [index, tab] of tabs.entries()) {
    await tab.goto("/pt/verify-email#" + new URLSearchParams({ token: "mail-" + index, product: products[index] }));
    await expect(tab).toHaveURL("/pt/verify-email");
    await expect(tab.getByRole("main").getByLabel(pt.Auth.fields.emailLabel, { exact: true })).toBeVisible();
  }
  const main = page.getByRole("main");
  await main.locator('input[type="email"]').fill(user.email);
  await main.locator('input[type="password"]').fill("password-123");
  await main.getByRole("button", { name: pt.Auth.actions.signIn, exact: true }).last().click();
  for (const [index, tab] of tabs.entries()) {
    const action = tab.getByRole("button", { name: pt.EmailVerification.verify.action });
    await expect(action).toBeVisible();
    expect(confirmed).toHaveLength(index);
    await action.click();
    if (index === 0) {
      await expect(tab.getByText(pt.EmailVerification.errors.invalidOrExpiredToken)).toBeVisible();
      await tab.getByRole("button", { name: pt.EmailVerification.pending.resend }).click();
      await expect(tab.getByText(pt.EmailVerification.pending.accepted)).toBeVisible();
      await expect(tab).toHaveURL("/pt/verify-email");
      expect(reads).toEqual([]);
      continue;
    }
    await expect(tab).toHaveURL("/pt/account?" + new URLSearchParams({ product: products[index] }) + "#billing");
    await expect(tab.getByText(pt.CatalogPreview.notFound)).toBeVisible();
  }
  expect(confirmed).toEqual(["mail-0", "mail-1"]);
  expect(reads).toEqual([products[1]]);
  expect(unexpected).toEqual([]);
});

test("header sign-in on the scrubbed verification page keeps only that letter's product for resend", async ({ page }) => {
  const user = mockUser("header-mail@example.com");
  const resends: unknown[] = [];
  await page.addInitScript(() => localStorage.setItem("anytoolai_cookie_notice_v1", "accepted"));
  await page.route("**/api/auth/session", (route) => route.fulfill({ json: { authenticated: true, user } }));
  await page.route("**/api/auth/login", (route) => route.fulfill({ json: { status: "authenticated", token: "header-user", user } }));
  await page.route("**/api/auth/email-verification/request", (route) => {
    resends.push(route.request().postDataJSON());
    return route.fulfill({ json: { status: "accepted" } });
  });
  await page.goto("/pt/verify-email#token=mail&product=proposal_ai");
  await expect(page).toHaveURL("/pt/verify-email");
  const header = await openHeader(page);
  await expect(page.locator(".locale-switcher")).toHaveCount(0);
  await header.getByRole("button", { name: pt.Auth.header.signIn }).click();
  const dialog = page.getByRole("dialog");
  await dialog.locator('input[type="email"]').fill(user.email);
  await dialog.locator('input[type="password"]').fill("password-123");
  await dialog.getByRole("button", { name: pt.Auth.actions.signIn, exact: true }).last().click();
  await dialog.getByRole("button", { name: pt.EmailVerification.pending.resend }).click();
  await expect(dialog.getByText(pt.EmailVerification.pending.accepted)).toBeVisible();
  expect(resends).toEqual([{ checkout_product_id: "proposal_ai" }]);
});

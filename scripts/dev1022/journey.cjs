/* Local Stage A only. Never print browser exceptions, URLs or response bodies. */
delete process.env.DEBUG;
delete process.env.PWDEBUG;
const { execFileSync } = require("node:child_process");
const { randomUUID } = require("node:crypto");
const { chromium } = require("@playwright/test");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { dockerPath, validSession, bindRun } = require("./journey-checks.cjs");
const dockerExecutable = dockerPath(process.env.DEV1022_DOCKER);
const ru = require("../../apps/web/src/messages/ru.json");

const portal = "http://localhost:31022";
const fit = "http://127.0.0.1:31023";
const relay = fit + "/api/backend/v1";
let stage = "verify Docker ownership";

function check(ok) {
  if (!ok) throw new Error(stage);
}

function docker(args, input) {
  return execFileSync(dockerExecutable, args, {
    input, encoding: "utf8", stdio: ["pipe", "pipe", "pipe"],
  }).trim();
}

async function provision(page, run) {
  stage = "register a synthetic local account";
  const email = randomUUID() + "@example.com";
  const password = randomUUID() + "Aa1!";
  const response = await page.request.post("http://127.0.0.1:8000/api/auth/register", {
    maxRedirects: 0,
    headers: { "Accept-Language": "ru" },
    data: {
      tenant_id: "anytoolai", region: "ru", email, password,
      personal_consent: true, offer_consent: true,
    },
  });
  check(response.status() === 200);
  // SMTP is disabled. Only this newly generated local account is preverified.
  stage = "prepare local verified email fixture";
  const result = run.verifyEmail(
    `UPDATE users SET email_verified_at=now() WHERE email='${email}'
      AND tenant_id='anytoolai' AND region='ru' AND email_verified_at IS NULL RETURNING 1;`,
  );
  check(result === "1");
  return { email, password };
}

async function session(page) {
  const response = await page.request.get(relay + "/auth/session");
  check(response.status() === 200);
  const body = await response.json();
  check(validSession(body));
  return body.user.id;
}

async function login(browser, run) {
  const context = await browser.newContext({ locale: "en-US" });
  context.setDefaultTimeout(20000);
  const page = await context.newPage();
  // Check the response in the callback document before location.replace
  // discards the body. Only a boolean leaves the page.
  let responseSafe = false;
  await page.exposeFunction("recordShape", ok => { responseSafe = ok; });
  await page.addInitScript(origin => {
    if (location.origin !== origin || location.pathname !== "/auth/portal/callback") return;
    const fetch = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const result = await fetch(...args);
      if (args[0] === "/api/backend/v1/auth/portal/exchange") {
        await window.recordShape(Object.keys(await result.clone().json()).join() === "returnPath");
      }
      return result;
    };
  }, fit);
  const { email, password } = await provision(page, run);
  stage = "start FitCheck login";
  await page.goto(fit);
  await page.getByRole("button", { name: /Continue with Payment Portal|Войти через Payment Portal/ }).click();
  await page.waitForURL(portal + "/ru/backend/authorize?**");
  const query = new URL(page.url()).searchParams;
  check(query.get("consumer_id") === "fitcheck" && query.get("code_challenge_method") === "S256");

  stage = "authenticate through Portal";
  const main = page.getByRole("main");
  await page.getByRole("button", { name: ru.CookieBanner.acceptAction, exact: true }).click();
  await main.getByLabel("Email").fill(email);
  await main.getByLabel("Пароль", { exact: true }).fill(password);
  await main.getByRole("button", { name: "Войти", exact: true }).click();
  const authorize = main.getByRole("button", { name: ru.BackendSession.continue, exact: true });
  await authorize.waitFor();
  if (await page.evaluate(() => Boolean(localStorage.getItem("anytoolai_session_token_v1")))) {
    console.log("Portal parent storage observed (DEV-1090)");
  }

  stage = "fixed callback and FitCheck exchange";
  const [callback, exchange] = await Promise.all([
    page.waitForResponse(fit + "/auth/portal/callback"),
    page.waitForResponse(relay + "/auth/portal/exchange"),
    authorize.click(),
  ]);
  stage = "callback status " + callback.status() + " and policy";
  check(callback.ok() && callback.headers()["referrer-policy"] === "no-referrer");
  stage = "exchange status " + exchange.status() + " and referrer";
  check(exchange.ok() && !exchange.request().headers().referer);
  stage = "return path";
  await page.waitForURL(url => url.origin === fit && url.pathname === "/" && !url.hash);

  stage = "exchange response shape";
  check(responseSafe);
  stage = "FitCheck local session and storage";
  const cookie = (await context.cookies(fit)).find(item => /^fitcheck_session_[0-9a-f]{32}$/.test(item.name));
  check(cookie?.httpOnly && cookie.sameSite === "Lax" && cookie.path === "/");
  const storage = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]));
  check(!storage.includes(cookie.value) && !/access_token|code_verifier|anytoolai_session_token_v1/.test(storage));
  const owner = await session(page);
  console.log("Passed FitCheck login, callback, response shape and local cookie checks");
  return { page, owner };
}

async function outage({ page, owner }, run) {
  stage = "Portal outage";
  run.pause();
  try {
    const me = await page.request.get(relay + "/me");
    check(me.status() === 503 && (await me.json()).error.code === "service_unavailable");
    check((await page.request.get(relay + "/quota?mode=guest")).status() === 403);
  } finally {
    run.unpause();
  }
  stage = "recover original session";
  check(await session(page) === owner);
  console.log("Passed outage denial, guest denial and recovery");
}

async function run() {
  const marker = join(__dirname, "../../.harness/dev1022-87383");
  const targets = bindRun(JSON.parse(readFileSync(marker, "utf8")), docker);
  stage = "start Chromium";
  const browser = await chromium.launch();
  try {
    const first = await login(browser, targets);
    const second = await login(browser, targets);
    stage = "distinct accounts";
    check(first.owner !== second.owner);
    if (process.argv.includes("--outage")) await outage(first, targets);
    stage = "Portal parent logout";
    const account = await first.page.context().newPage();
    await account.goto(portal + "/ru/account");
    const [logout] = await Promise.all([
      account.waitForResponse(r => r.url().endsWith("/api/auth/logout") && r.request().method() === "POST"),
      account.getByRole("main").getByRole("button", { name: ru.Account.authenticated.signOutAction }).click(),
    ]);
    check(logout.ok());
    stage = "revocation and second account isolation";
    const revoked = await first.page.request.get(relay + "/auth/session");
    check(revoked.status() === 401 && (await revoked.json()).error.code === "portal_revoked");
    check(await session(second.page) === second.owner);
    console.log("Passed parent revocation and account isolation");
  } finally {
    await browser.close();
  }
}

run().catch(() => {
  console.error("Failed at " + stage);
  process.exitCode = 1;
});

import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AccountBilling } from "@/features/billing";
import { paidAccessRefreshMs } from "@/features/billing/use-paid-access";
import pt from "@/messages/pt.json";
import ru from "@/messages/ru.json";
import { sessionChangedEvent, sessionStorageKey } from "@/shared/api/auth";
import { emptyPaidState, paidState } from "../fixtures/paid-access";
import { purchaseUser, savedPurchase, widgetResponse } from "../fixtures/purchase";
import { renderWithIntl } from "../setup/render-with-intl";

const mount = vi.hoisted(() => vi.fn());
vi.mock("@/features/billing/official-widget-sdk", () => ({ mountOfficialWidget: mount }));
const paid = vi.fn();
const fetcher = vi.fn<typeof fetch>();
const a = ru.Account.products.paid;
const purchase = { purchase_intent_id: savedPurchase.purchase_intent_id, product_id: "proposal_ai", state: "linked", created_at: "2026-10-27T12:00:00Z" };
function renderCabinet(userId = purchaseUser.user_id, emailVerified = true) {
  return renderWithIntl(<AccountBilling userId={userId} emailVerified={emailVerified} />, { locale: "ru", messages: ru });
}
const refresh = () => fireEvent.click(screen.getByRole("button", { name: a.refresh }));
function expectPackageStatus(message: string) {
  const card = within(screen.getByRole("article"));
  expect(card.getByText(message)).toBeVisible();
  const announcements = screen.getAllByRole("status").filter((node) => node.textContent?.includes(message));
  expect(announcements).toHaveLength(1);
  expect(screen.getByRole("region", { name: ru.Billing.title })).toContainElement(announcements[0]);
  expect(announcements[0]).toBeVisible();
}

function eligibleWidget() {
  const originalFetch = fetcher.getMockImplementation()!;
  fetcher.mockImplementation((input, init) => new URL(String(input)).pathname === "/api/billing/widget-bootstrap"
    ? Promise.resolve(Response.json(widgetResponse(true, true))) : originalFetch(input, init));
}
beforeEach(() => {
  window.localStorage.setItem(sessionStorageKey, "synthetic-paid-session");
  paid.mockReset().mockImplementation(async () => Response.json(paidState()));
  mount.mockReset().mockReturnValue(() => {});
  fetcher.mockReset().mockImplementation(async (input) => {
    const path = new URL(String(input)).pathname;
    if (path === "/api/paid-access") return paid();
    if (path === `/api/purchase-intents/${purchase.purchase_intent_id}`) return Response.json(savedPurchase);
    if (path === "/api/purchase-intents") return Response.json({ purchases: [purchase], next_cursor: null });
    if (path === "/api/billing/widget-bootstrap") return Response.json(widgetResponse(true));
    throw new Error("unexpected_request");
  });
  vi.stubGlobal("fetch", fetcher);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.localStorage.clear(); });

it("shows committed access and purchased quantity separately from preparation and unavailable usage", async () => {
  renderCabinet();
  const card = within(await screen.findByRole("article"));
  expect(await card.findByText(a.confirmed)).toBeVisible();
  expect(card.getByText("Приобретённый лимит: 100 generation")).toBeVisible();
  expect(card.getByText(a.simulated)).toBeVisible();
  expect(card.getByText(a.usageUnavailable)).toBeVisible();
  expect(card.getByText(ru.Account.products.prepared)).toBeVisible();
  expect(document.body).not.toHaveTextContent(/unlimited|безлимит|осталось: 0|использовано: 0/i);
  expect(fetcher.mock.calls.every(([url]) => !String(url).includes("catalog"))).toBe(true);
});

it.each(["no_paid_access", "unavailable"] as const)("keeps empty effective contents separate from %s product evidence", async (status) => {
  paid.mockImplementation(async () => Response.json(paidState({ access_revision: 2, grants: [], allowances: [], products: [{ product_id: "proposal_ai", status, observed_at: null, effective_until: null }], effective_until: null })));
  renderCabinet();
  const card = within(await screen.findByRole("article"));
  expect(await card.findByText(a[status])).toBeVisible();
  expect(card.queryByText(a.confirmed)).not.toBeInTheDocument();
  expect(card.getByText(a.usageUnavailable)).toBeVisible();
});

it("shows confirmed empty only after a successful complete read", async () => {
  paid.mockImplementation(async () => Response.json(emptyPaidState()));
  renderCabinet();
  expect(await screen.findByText(a.empty)).toBeVisible();
  paid.mockImplementation(async () => Response.json({ detail: { code: "unavailable" } }, { status: 503 }));
  refresh();
  expect(await screen.findByRole("alert")).toHaveTextContent(a.unavailable);
  expect(screen.queryByText(a.empty)).not.toBeInTheDocument();
});

it("does not request paid access before email verification", async () => {
  renderCabinet(purchaseUser.user_id, false);
  await act(async () => {});
  expect(paid).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: a.refresh })).not.toBeInTheDocument();
});

it("starts a local two-second read after eligible Widget READY and completes only for its purchase", async () => {
  vi.useFakeTimers();
  eligibleWidget();
  let ready!: () => void;
  mount.mockImplementationOnce((_node, _response, _title, _current, _failure, onReady: () => void) => {
    ready = onReady;
    return () => {};
  });
  paid.mockImplementation(async () => Response.json(emptyPaidState()));
  const pending = "Проверяем активацию вашего пакета";
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await act(async () => {});
  expect(screen.queryByText(pending)).not.toBeInTheDocument();
  act(() => ready());
  expectPackageStatus(pending);
  const reads = paid.mock.calls.length;
  await act(async () => vi.advanceTimersByTimeAsync(1_999));
  expect(paid).toHaveBeenCalledTimes(reads);
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(paid).toHaveBeenCalledTimes(reads + 1);
  const committed = (purchaseId: string) => {
    const data = paidState();
    return { ...data, products: [{ ...data.products[0], purchase_progress: {
      purchase_intent_id: purchaseId, status: "confirmed_package",
    } }] };
  };
  const summary = within(screen.getByRole("region", { name: ru.Billing.title }));
  paid.mockImplementationOnce(async () => Response.json(committed("55555555-5555-4555-8555-555555555555")));
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(summary.queryByText("Приобретённый лимит: 100 generation")).not.toBeInTheDocument();
  paid.mockImplementation(async () => Response.json(committed(purchase.purchase_intent_id)));
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(summary.getByText("Приобретённый лимит: 100 generation")).toBeVisible();
  expectPackageStatus(a.confirmed);
  expect(screen.queryByText(pending)).not.toBeInTheDocument();
  await act(async () => vi.advanceTimersByTimeAsync(2_000));
  expect(paid).toHaveBeenCalledTimes(reads + 3);
});

it("keeps the saved wait through close, a busy read and one late hidden return", async () => {
  vi.useFakeTimers();
  eligibleWidget();
  mount.mockImplementation((_node, _response, _title, _current, _failure, ready: () => void) => { ready(); return () => {}; });
  paid.mockImplementation(async () => Response.json(emptyPaidState()));
  const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  const changeVisibility = (value: DocumentVisibilityState) => {
    visibility.mockReturnValue(value);
    fireEvent(document, new Event("visibilitychange"));
  };
  renderCabinet();
  await advance(1);
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await advance(1);

  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  await advance(2_000);
  const reads = paid.mock.calls.length;
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.close }));
  fireEvent.focus(window);
  expectPackageStatus(a.checkingPackage);
  expect(paid).toHaveBeenCalledTimes(reads);
  await act(async () => finish(Response.json({ detail: { code: "paid_access_busy" } }, { status: 503 })));
  expect(paid).toHaveBeenCalledTimes(reads + 1);
  expectPackageStatus(a.checkingPackage);

  changeVisibility("hidden");
  await advance(300_000);
  expect(paid).toHaveBeenCalledTimes(reads + 1);
  expectPackageStatus(a.unconfirmed);
  changeVisibility("visible");
  expectPackageStatus(a.checkingPackage);
  await advance(1);
  expect(paid).toHaveBeenCalledTimes(reads + 2);
  await advance(29_998);
  changeVisibility("hidden");
  await advance(2);
  changeVisibility("visible");
  fireEvent.focus(window);
  await advance(1);
  expectPackageStatus(a.unconfirmed);
  const ordinaryReads = paid.mock.calls.length;
  await advance(2_000);
  expect(paid).toHaveBeenCalledTimes(ordinaryReads);
  await advance(30_000);
  expect(paid).toHaveBeenCalledTimes(ordinaryReads + 1);
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await advance(1);
  expectPackageStatus(a.checkingPackage);
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "" } });
  expect(screen.queryByText(a.checkingPackage)).not.toBeInTheDocument();
  const clearedReads = paid.mock.calls.length;
  await advance(2_000);
  expect(paid).toHaveBeenCalledTimes(clearedReads);
});

it("shows the exact package on return when an in-flight read finished while hidden", async () => {
  vi.useFakeTimers();
  eligibleWidget();
  mount.mockImplementation((_node, _response, _title, _current, _failure, ready: () => void) => { ready(); return () => {}; });
  paid.mockImplementation(async () => Response.json(emptyPaidState()));
  const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  renderCabinet();
  await advance(1);
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await advance(1);
  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  await advance(2_000);
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  fireEvent(document, new Event("visibilitychange"));
  const committed = paidState();
  committed.products[0].purchase_progress = {
    status: "confirmed_package", purchase_intent_id: purchase.purchase_intent_id,
  };
  await act(async () => finish(Response.json(committed)));
  paid.mockImplementationOnce(() => new Promise<Response>(() => {}));
  visibility.mockReturnValue("visible");
  fireEvent(document, new Event("visibilitychange"));
  const summary = within(screen.getByRole("region", { name: ru.Billing.title }));
  expect(summary.getByText("Приобретённый лимит: 100 generation")).toBeVisible();
});

it("keeps the confirmed package at popup return during the ordinary refresh", async () => {
  vi.useFakeTimers();
  eligibleWidget();
  mount.mockImplementation((_node, _response, _title, _current, _failure, ready: () => void) => { ready(); return () => {}; });
  paid.mockImplementation(async () => Response.json(emptyPaidState()));
  const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  renderCabinet();
  await advance(1);
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await advance(1);

  const focus = vi.spyOn(document, "hasFocus").mockReturnValue(false);
  fireEvent.blur(window);
  const committed = paidState();
  committed.products[0].purchase_progress = { status: "confirmed_package", purchase_intent_id: purchase.purchase_intent_id };
  paid.mockResolvedValueOnce(Response.json(committed));
  await advance(2_000);
  const summary = within(screen.getByRole("region", { name: ru.Billing.title }));
  const quantity = "Приобретённый лимит: 100 generation";
  expect(summary.getByText(quantity)).toBeVisible();

  const reads = paid.mock.calls.length;
  paid.mockImplementation(() => new Promise<Response>((resolve) => {
    setTimeout(() => resolve(Response.json(committed)), 300);
  }));
  await advance(paidAccessRefreshMs - 2_002);
  expect(paid).toHaveBeenCalledTimes(reads + 1);
  await advance(100);
  focus.mockReturnValue(true);
  fireEvent.focus(window);
  expect(summary.getByText(quantity)).toBeVisible();
  await advance(600);
  expect(summary.getByText(quantity)).toBeVisible();
});

it.each(["session refused", "different current purchase"])("ends the fast wait when %s is observed", async (reason) => {
  vi.useFakeTimers();
  eligibleWidget();
  mount.mockImplementation((_node, _response, _title, _current, _failure, ready: () => void) => { ready(); return () => {}; });
  paid.mockImplementation(async () => Response.json(emptyPaidState()));
  const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  renderCabinet();
  await advance(1);
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await advance(1);
  expectPackageStatus(a.checkingPackage);
  const next = emptyPaidState();
  next.products = [{
    product_id: purchase.product_id, status: "no_paid_access", observed_at: null, effective_until: null,
    purchase_progress: { purchase_intent_id: "55555555-5555-4555-8555-555555555555", status: "waiting_for_first_package" },
  }];
  paid.mockResolvedValueOnce(reason === "session refused"
    ? Response.json({ detail: { code: "billing_session_required" } }, { status: 401 }) : Response.json(next));
  await advance(2_000);
  expect(screen.queryByText(a.checkingPackage)).not.toBeInTheDocument();
  const reads = paid.mock.calls.length;
  await advance(2_000);
  expect(paid).toHaveBeenCalledTimes(reads);
});

it("reads local committed state again after closing the Widget", async () => {
  renderCabinet();
  await screen.findByText(a.confirmed);
  fireEvent.click(await screen.findByRole("button", { name: ru.Billing.pay }));
  await screen.findByRole("button", { name: ru.Billing.close });
  paid.mockImplementation(async () => Response.json(paidState({ access_revision: 2, grants: [], allowances: [], effective_until: null, products: [{ product_id: "proposal_ai", status: "no_paid_access", observed_at: null, effective_until: null }] })));
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.close }));
  expect(await screen.findByText(a.no_paid_access)).toBeVisible();
  expect(paid).toHaveBeenCalledTimes(2);
});

it.each(["close", "close and focus"])("refreshes after %s during an older paid read", async (trigger) => {
  vi.useFakeTimers();
  const checking = emptyPaidState();
  checking.products = [{
    product_id: "proposal_ai", status: "no_paid_access", activation_check: "checking",
    observed_at: null, effective_until: null,
  }];
  paid.mockResolvedValueOnce(Response.json(checking));
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(screen.getByText(a.checking)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.pay }));
  await act(async () => vi.advanceTimersByTimeAsync(1));
  const closeWidget = screen.getByRole("button", { name: ru.Billing.close });

  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  refresh();
  fireEvent.click(closeWidget);
  if (trigger === "close and focus") fireEvent.focus(window);
  expect(paid).toHaveBeenCalledTimes(2);

  await act(async () => finish(Response.json(checking)));
  expect(paid).toHaveBeenCalledTimes(3);
  expect(screen.getByText(a.confirmed)).toBeVisible();
  const widgetRequests = fetcher.mock.calls.filter(([url]) =>
    new URL(String(url)).pathname === "/api/billing/widget-bootstrap");
  expect(widgetRequests).toHaveLength(1);
});

it("preserves independent paid products even if purchase inventory is unavailable", async () => {
  fetcher.mockImplementation(async (input) => new URL(String(input)).pathname === "/api/paid-access"
    ? Response.json(paidState({ grants: [{ product_id: "proposal_ai", valid_until: null }, { product_id: "brief_decoder", valid_until: null }] }))
    : Response.json({ detail: { code: "unavailable" } }, { status: 503 }));
  renderCabinet();
  await screen.findByRole("heading", { name: "brief_decoder" });
  expect(screen.getAllByText(a.confirmed)).toHaveLength(2);
  expect(screen.getByText(a.meteringUnavailable)).toBeVisible();
});

it("refuses overdue responses, shows correlation and retries only the local API", async () => {
  paid.mockResolvedValueOnce(Response.json({ detail: { code: "paid_access_deadline_pending", request_id: "safe-paid-read-id", private: "private-detail" } }, { status: 503 }));
  renderCabinet();
  expect(await screen.findByRole("alert")).toHaveTextContent(a.deadlinePending);
  expect(screen.getByRole("alert")).toHaveTextContent("safe-paid-read-id");
  expect(document.body).not.toHaveTextContent("private-detail");
  refresh();
  expect(await screen.findByText(a.confirmed)).toBeVisible();
  expect(paid).toHaveBeenCalledTimes(2);
});

it.each(["logout", "replacement", "silent", "unmount"])("ignores late state and stops refresh after %s", async (change) => {
  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  const view = renderCabinet();
  await waitFor(() => expect(paid).toHaveBeenCalledTimes(1));
  if (change === "unmount") view.unmount();
  else act(() => {
    if (change === "logout") window.localStorage.clear();
    else window.localStorage.setItem(sessionStorageKey, "another-session");
    if (change !== "silent") window.dispatchEvent(new Event(sessionChangedEvent));
  });
  await act(async () => finish(Response.json(paidState())));
  expect(screen.queryByText(a.confirmed)).not.toBeInTheDocument();
  vi.useFakeTimers();
  await act(async () => vi.advanceTimersByTimeAsync(paidAccessRefreshMs * 2));
  expect(paid).toHaveBeenCalledTimes(1);
});

it("refreshes while visible, pauses while hidden and catches up on visibility", async () => {
  vi.useFakeTimers();
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(screen.getByText(a.confirmed)).toBeVisible();
  await act(async () => vi.advanceTimersByTimeAsync(paidAccessRefreshMs));
  expect(paid).toHaveBeenCalledTimes(2);
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  act(() => document.dispatchEvent(new Event("visibilitychange")));
  await act(async () => vi.advanceTimersByTimeAsync(paidAccessRefreshMs * 2));
  expect(paid).toHaveBeenCalledTimes(2);
  visibility.mockReturnValue("visible");
  await act(async () => document.dispatchEvent(new Event("visibilitychange")));
  expect(paid).toHaveBeenCalledTimes(3);
});

it("queues one paid read when visibility returns during an older request", async () => {
  vi.useFakeTimers();
  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(paid).toHaveBeenCalledTimes(1);

  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  fireEvent(document, new Event("visibilitychange"));
  visibility.mockReturnValue("visible");
  fireEvent(document, new Event("visibilitychange"));
  fireEvent(document, new Event("visibilitychange"));
  expect(paid).toHaveBeenCalledTimes(1);

  const checking = emptyPaidState();
  checking.products = [{
    product_id: "proposal_ai", status: "no_paid_access", activation_check: "checking",
    observed_at: null, effective_until: null,
  }];
  await act(async () => finish(Response.json(checking)));
  expect(paid).toHaveBeenCalledTimes(2);
  expect(screen.getByText(a.confirmed)).toBeVisible();
});

it("shows the checking status in Brazilian Portuguese", async () => {
  const checking = emptyPaidState();
  checking.products = [{
    product_id: "proposal_ai", status: "no_paid_access", activation_check: "checking",
    observed_at: null, effective_until: null,
  }];
  paid.mockResolvedValueOnce(Response.json(checking));
  renderWithIntl(<AccountBilling userId={purchaseUser.user_id} emailVerified />, { locale: "pt", messages: pt });
  expect(await screen.findByText("Verificando a ativação")).toBeVisible();
});

it("preserves a focused product link through focus revalidation and its follow-up", async () => {
  vi.stubEnv("NEXT_PUBLIC_KERNEL_WEB_BASE_URL", "https://kernel.invalid");
  const grant = paidState();
  paid.mockResolvedValueOnce(Response.json(grant));
  renderCabinet();
  const link = await screen.findByRole("link", { name: a.openProduct });
  act(() => link.focus());
  expect(link).toHaveFocus();

  let finish!: (response: Response) => void;
  let finishFollowUp!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finishFollowUp = resolve; }));
  fireEvent.blur(window);
  fireEvent.focus(window);
  fireEvent.focus(window);
  expect(paid).toHaveBeenCalledTimes(2);
  expect(link).toHaveFocus();

  await act(async () => finish(Response.json(grant)));
  expect(paid).toHaveBeenCalledTimes(3);
  expect(link).toHaveFocus();

  await act(async () => finishFollowUp(Response.json(grant)));
  expect(screen.getByRole("link", { name: a.openProduct })).toBe(link);
  expect(link).toHaveFocus();
});

it("keeps a focused product link after a busy focus refresh until the original deadline", async () => {
  vi.useFakeTimers();
  vi.stubEnv("NEXT_PUBLIC_KERNEL_WEB_BASE_URL", "https://kernel.invalid");
  const grant = paidState({ effective_until: new Date(Date.now() + 1000).toISOString() });
  paid.mockResolvedValueOnce(Response.json(grant))
    .mockResolvedValueOnce(Response.json({ detail: { code: "paid_access_busy" } }, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ detail: { code: "paid_access_deadline_pending" } }, { status: 503 }));
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(500));
  const link = screen.getByRole("link", { name: a.openProduct });
  act(() => link.focus());

  await act(async () => {
    fireEvent.blur(window);
    fireEvent.focus(window);
  });
  expect(paid).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("link", { name: a.openProduct })).toBe(link);
  expect(link).toHaveFocus();

  await act(async () => vi.advanceTimersByTimeAsync(500));
  expect(link).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(a.deadlinePending);
});

it("expires the focused product link while a focus refresh is pending", async () => {
  vi.useFakeTimers();
  vi.stubEnv("NEXT_PUBLIC_KERNEL_WEB_BASE_URL", "https://kernel.invalid");
  paid.mockResolvedValueOnce(Response.json(paidState({ effective_until: new Date(Date.now() + 500).toISOString() })));
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  const link = screen.getByRole("link", { name: a.openProduct });
  act(() => link.focus());

  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  fireEvent.focus(window);
  expect(paid).toHaveBeenCalledTimes(2);
  expect(link).toHaveFocus();

  await act(async () => vi.advanceTimersByTimeAsync(510));
  expect(link).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(a.deadlinePending);
  await act(async () => finish(Response.json(emptyPaidState())));
  expect(screen.queryByRole("link", { name: a.openProduct })).not.toBeInTheDocument();
});

it("coalesces visible focus events behind an older paid read", async () => {
  renderCabinet();
  await screen.findByText(a.confirmed);
  const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  fireEvent.focus(window);
  expect(paid).toHaveBeenCalledTimes(1);

  visibility.mockReturnValue("visible");
  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  fireEvent.focus(window);
  await waitFor(() => expect(paid).toHaveBeenCalledTimes(2));
  fireEvent.focus(window);
  fireEvent.focus(window);
  expect(paid).toHaveBeenCalledTimes(2);
  const checking = emptyPaidState();
  checking.products = [{
    product_id: "proposal_ai", status: "no_paid_access", activation_check: "checking", observed_at: null, effective_until: null,
  }];
  await act(async () => finish(Response.json(checking)));
  expect(paid).toHaveBeenCalledTimes(3);
  expect(screen.getByText(a.confirmed)).toBeVisible();
});

it("queues one manual refresh when a paid access read is already running in the background", async () => {
  vi.useFakeTimers();
  const checking = emptyPaidState();
  checking.products = [{
    product_id: "proposal_ai", status: "no_paid_access", activation_check: "checking",
    observed_at: null, effective_until: null,
  }];
  paid.mockResolvedValueOnce(Response.json(checking));
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(screen.getByText(a.checking)).toBeVisible();

  let finishStaleRead!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finishStaleRead = resolve; }));
  fireEvent.focus(window);
  expect(paid).toHaveBeenCalledTimes(2);

  paid.mockResolvedValueOnce(Response.json(paidState()));
  expect(screen.getByRole("button", { name: a.refresh })).toBeEnabled();
  refresh();
  refresh();
  expect(paid).toHaveBeenCalledTimes(2);

  await act(async () => finishStaleRead(Response.json(checking)));
  expect(paid).toHaveBeenCalledTimes(3);
  expect(screen.getByText(a.confirmed)).toBeVisible();
});

it.each(["hidden", "new session", "session refusal", "unmount"])("drops the pending focus refresh after %s", async (change) => {
  let finish!: (response: Response) => void;
  paid.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
  const view = renderCabinet();
  await waitFor(() => expect(paid).toHaveBeenCalledTimes(1));
  fireEvent.focus(window);
  if (change === "hidden") {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    fireEvent(document, new Event("visibilitychange"));
  } else if (change === "new session") {
    window.localStorage.setItem(sessionStorageKey, "different-session");
    fireEvent(window, new Event(sessionChangedEvent));
  } else if (change === "unmount") {
    view.unmount();
  }
  const response = change === "session refusal"
    ? Response.json({ detail: { code: "billing_session_required" } }, { status: 401 })
    : Response.json(paidState());
  await act(async () => finish(response));
  expect(paid).toHaveBeenCalledTimes(1);
});

it("expires a successful view at its server deadline even before the next periodic refresh", async () => {
  vi.useFakeTimers();
  paid.mockResolvedValueOnce(Response.json(paidState({ effective_until: new Date(Date.now() + 500).toISOString() })))
    .mockResolvedValue(Response.json({ detail: { code: "paid_access_deadline_pending" } }, { status: 503 }));
  renderCabinet();
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(screen.getByText(a.confirmed)).toBeVisible();
  await act(async () => vi.advanceTimersByTimeAsync(510));
  expect(screen.queryByText(a.confirmed)).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(a.deadlinePending);
});

it("a Widget close refreshes saved paid state without browser-derived grants or purchase advances", async () => {
  paid.mockImplementation(async () => Response.json(paidState({ access_revision: 0, grants: [], allowances: [], products: [{ product_id: "proposal_ai", status: "unavailable", observed_at: null, effective_until: null }], effective_until: null })));
  renderCabinet();
  await screen.findByRole("article");
  fireEvent.click(await screen.findByRole("button", { name: ru.Billing.pay }));
  await screen.findByRole("button", { name: ru.Billing.close });
  fireEvent.click(screen.getByRole("button", { name: ru.Billing.close }));
  await waitFor(() => expect(paid).toHaveBeenCalledTimes(2));
  expect(screen.queryByText(a.confirmed)).not.toBeInTheDocument();
  expect(fetcher.mock.calls.some(([url]) => String(url).includes("advance"))).toBe(false);
});

it("does not adopt a silently replaced session on an already mounted account", async () => {
  renderCabinet();
  await screen.findByText(a.confirmed);
  window.localStorage.setItem(sessionStorageKey, "another-session");
  refresh();
  expect(screen.queryByText(a.confirmed)).not.toBeInTheDocument();
  expect(paid).toHaveBeenCalledTimes(1);
});

import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PasswordResetConfirmClient } from "@/features/password-reset/PasswordResetConfirmClient";
import { sessionChangedEvent, sessionStorageKey } from "@/shared/api/auth";
import ruMessages from "@/messages/ru.json";
import { renderWithIntl } from "../setup/render-with-intl";

const fetchMock = vi.fn<typeof fetch>();
function renderReset() {
  window.history.replaceState(null, "", "/ru/reset-password#token=reset-capability");
  return renderWithIntl(<PasswordResetConfirmClient />, { locale: "ru", messages: { PasswordReset: ruMessages.PasswordReset } });
}
describe("password reset session ownership", () => {
  beforeEach(() => { window.localStorage.clear(); fetchMock.mockReset(); vi.stubGlobal("fetch", fetchMock); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
  it.each(["matching", "replacement", "round-trip", "unmounted", "signed-out"])("reset success only removes its original current bearer: %s", async (scenario) => {
    let finish: (value: Response) => void = () => undefined;
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => { finish = resolve; }));
    if (scenario !== "signed-out") window.localStorage.setItem(sessionStorageKey, "original-token");
    const { unmount } = renderReset();
    const fields = screen.getAllByLabelText(/Новый пароль|Повторите пароль/);
    expect(fields).toHaveLength(2);
    for (const field of fields) fireEvent.change(field, { target: { value: "Synthetic-password-123!" } });
    fireEvent.submit(fields[0].closest("form")!);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    if (scenario === "replacement" || scenario === "round-trip") act(() => {
      window.localStorage.setItem(sessionStorageKey, "replacement-token");
      window.dispatchEvent(new StorageEvent("storage", { key: sessionStorageKey, storageArea: window.localStorage }));
      if (scenario === "round-trip") {
        window.localStorage.setItem(sessionStorageKey, "original-token");
        window.dispatchEvent(new Event(sessionChangedEvent));
      }
    });
    if (scenario === "unmounted") unmount();
    const listener = vi.fn(); window.addEventListener(sessionChangedEvent, listener);
    try {
      await act(async () => finish(new Response(JSON.stringify({ status: "password_reset" }), { status: 200 })));
      expect(window.localStorage.getItem(sessionStorageKey)).toBe(scenario === "matching" || scenario === "signed-out" ? null : scenario === "replacement" ? "replacement-token" : "original-token");
      expect(listener).toHaveBeenCalledTimes(scenario === "matching" ? 1 : 0);
      if (scenario !== "unmounted") expect(screen.getByText(ruMessages.PasswordReset.confirm.notices.success)).toBeVisible();
    } finally { window.removeEventListener(sessionChangedEvent, listener); }
  });
  it("keeps the success message and sign-in link after completing the form", async () => {
    const { confirm } = ruMessages.PasswordReset;
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ status: "password_reset" })));
    renderReset();
    const password = "Synthetic-password-123!";
    fireEvent.change(screen.getByLabelText(confirm.fields.passwordLabel), { target: { value: password } });
    fireEvent.change(screen.getByLabelText(confirm.fields.passwordConfirmLabel), { target: { value: password } });
    const submitButton = screen.getByRole("button", { name: confirm.actions.submit });
    const form = submitButton.closest("form")!;
    fireEvent.click(submitButton);

    expect(await screen.findByText(confirm.notices.success)).toBeVisible();
    fireEvent.submit(form);

    expect(screen.getByText(confirm.notices.success)).toBeVisible();
    expect(screen.getByRole("link", { name: confirm.actions.signIn })).toHaveAttribute("href", "/ru/account");
    expect(form).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("allows retrying with the same reset token after a password policy error", async () => {
    const { confirm, errors } = ruMessages.PasswordReset;
    fetchMock
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: "password_policy_not_met" } }), { status: 400 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ status: "password_reset" })));
    window.localStorage.setItem(sessionStorageKey, "original-token");
    renderReset();

    const password = screen.getByLabelText(confirm.fields.passwordLabel);
    const confirmation = screen.getByLabelText(confirm.fields.passwordConfirmLabel);
    const submitButton = screen.getByRole("button", { name: confirm.actions.submit });
    fireEvent.change(password, { target: { value: "short" } });
    fireEvent.change(confirmation, { target: { value: "short" } });
    fireEvent.click(submitButton);

    expect(await screen.findByText(errors.passwordPolicyNotMet)).toBeVisible();
    expect(window.localStorage.getItem(sessionStorageKey)).toBe("original-token");
    expect(submitButton).toBeEnabled();

    const correctedPassword = "Synthetic-password-123!";
    fireEvent.change(password, { target: { value: correctedPassword } });
    fireEvent.change(confirmation, { target: { value: correctedPassword } });
    fireEvent.click(submitButton);

    expect(await screen.findByText(confirm.notices.success)).toBeVisible();
    expect(screen.queryByText(errors.passwordPolicyNotMet)).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.map(([, request]) => JSON.parse(String(request?.body)))).toEqual([
      { token: "reset-capability", password: "short" },
      { token: "reset-capability", password: correctedPassword }
    ]);
  });
});

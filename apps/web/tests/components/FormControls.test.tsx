import { useState } from "react";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Auth as auth } from "@/messages/ru.json";
import { type AuthMode, Button, ButtonVariant, PasswordField, SegmentedTabs, TextField } from "@/shared/ui";
import { renderWithIntl } from "../setup/render-with-intl";

const intl = { locale: "ru", messages: { Auth: auth } } as const;

describe("Button", () => {
  it("uses native button types and prevents repeat activation while the caller is busy", async () => {
    const user = userEvent.setup();
    const submit = vi.fn();
    const cancel = vi.fn();
    function Form() {
      const [loading, setLoading] = useState(false);
      return (
        <form onSubmit={(event) => {
          event.preventDefault();
          submit();
          setLoading(true);
        }}>
          <input aria-label="Email" />
          <Button type="submit" loading={loading}>{auth.actions.signIn}</Button>
          <Button type="button" variant={ButtonVariant.Secondary} onClick={() => setLoading(false)}>Сбросить</Button>
          <Button type="button" variant={ButtonVariant.Danger} disabled onClick={cancel}>Отменить</Button>
        </form>
      );
    }
    renderWithIntl(<Form />, intl);
    const primary = screen.getByRole("button", { name: auth.actions.signIn });
    const secondary = screen.getByRole("button", { name: "Сбросить" });
    const danger = screen.getByRole("button", { name: "Отменить" });
    expect(primary).toHaveClass("btn-primary");
    expect(secondary).toHaveClass("btn-secondary");
    expect(danger).toHaveClass("btn-danger");
    expect(danger).toBeDisabled();
    await user.click(danger);
    expect(cancel).not.toHaveBeenCalled();
    await user.dblClick(primary);
    expect(primary).toBeDisabled();
    expect(primary).toHaveAttribute("aria-busy", "true");
    expect(primary).toHaveAccessibleName(auth.actions.signIn);
    expect(primary.querySelector(".button-spinner")).toHaveAttribute("aria-hidden", "true");
    await user.type(screen.getByRole("textbox"), "{Enter}");
    expect(submit).toHaveBeenCalledTimes(1);
    await user.click(secondary);
    expect(primary).toBeEnabled();
    expect(primary.querySelector(".button-spinner")).toBeNull();
    expect(primary).not.toHaveAttribute("aria-busy", "true");
    await user.click(primary);
    expect(submit).toHaveBeenCalledTimes(2);
  });
});

describe("Controlled fields", () => {
  it("links a visible label, hint and changing error to the same generated input ID", async () => {
    const user = userEvent.setup();
    function Email() {
      const [value, setValue] = useState("");
      return (
        <TextField
          type="email"
          label={auth.fields.emailLabel}
          hint="Рабочая почта"
          value={value}
          onChange={setValue}
          error={value && !value.includes("@") ? auth.validation.invalidEmail : undefined}
        />
      );
    }
    renderWithIntl(<Email />, intl);
    const email = screen.getByRole("textbox", { name: auth.fields.emailLabel });
    const id = email.id;
    expect(id).not.toBe("");
    await user.click(screen.getByText(auth.fields.emailLabel));
    expect(email).toHaveFocus();
    expect(email).toHaveAccessibleDescription("Рабочая почта");
    await user.keyboard("user");
    expect(email).toHaveAttribute("aria-invalid", "true");
    expect(email).toHaveAccessibleDescription(`Рабочая почта ${auth.validation.invalidEmail}`);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(auth.validation.invalidEmail);
    expect(alert.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    await user.keyboard("@example.com");
    expect(email).toHaveValue("user@example.com");
    expect(email).toHaveAttribute("id", id);
    expect(email).toHaveAttribute("aria-invalid", "false");
    expect(email).toHaveAccessibleDescription("Рабочая почта");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("toggles one password by keyboard without remounting, changing or submitting it", async () => {
    const user = userEvent.setup();
    const submit = vi.fn();
    function Passwords() {
      const [password, setPassword] = useState("");
      const [repeat, setRepeat] = useState("");
      return (
        <form onSubmit={(event) => {
          event.preventDefault();
          submit(new FormData(event.currentTarget).get("password"));
        }}>
          <PasswordField id="new-password" name="password" autoComplete="new-password"
            label={auth.fields.passwordLabel} toggleLabel="Показать пароль" hint={auth.passwordLengthHint}
            value={password} onChange={setPassword} />
          <PasswordField label={auth.fields.passwordConfirmLabel} toggleLabel="Показать повтор пароля"
            value={repeat} onChange={setRepeat} error={auth.validation.passwordMismatch} />
          <Button type="submit">{auth.actions.createAccount}</Button>
        </form>
      );
    }
    renderWithIntl(<Passwords />, intl);
    const field = screen.getByLabelText(auth.fields.passwordLabel);
    const repeat = screen.getByLabelText(auth.fields.passwordConfirmLabel);
    const toggle = screen.getByRole("button", { name: "Показать пароль", pressed: false });
    expect(field).toHaveAttribute("id", "new-password");
    expect(toggle).toHaveAttribute("aria-controls", field.id);
    expect(field).toHaveAccessibleDescription(auth.passwordLengthHint);
    expect(repeat.id).not.toBe(field.id);
    expect(repeat).toHaveAccessibleDescription(auth.validation.passwordMismatch);
    await user.type(field, "example-pass");
    await user.tab();
    expect(toggle).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(field).toHaveAttribute("type", "text");
    expect(field).toHaveValue("example-pass");
    expect(repeat).toHaveAttribute("type", "password");
    await user.keyboard(" ");
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByLabelText(auth.fields.passwordLabel)).toBe(field);
    expect(field).toHaveAttribute("type", "password");
    expect(field).toHaveAttribute("autocomplete", "new-password");
    expect(submit).not.toHaveBeenCalled();
    await user.tab({ shift: true });
    await user.keyboard("{Enter}");
    expect(submit).toHaveBeenCalledExactlyOnceWith("example-pass");
  });

  it("isolates generated IDs and disables both the password and its toggle", () => {
    renderWithIntl(<>
      <PasswordField label="A" toggleLabel="Показать A" hint="Первый" disabled value="" onChange={vi.fn()} />
      <PasswordField label="B" toggleLabel="Показать B" hint="Второй" value="" onChange={vi.fn()} />
    </>, intl);
    const first = screen.getByLabelText("A");
    const second = screen.getByLabelText("B");
    expect(first.id).not.toBe(second.id);
    expect(first).toHaveAccessibleDescription("Первый");
    expect(second).toHaveAccessibleDescription("Второй");
    expect(first).toBeDisabled();
    expect(screen.getByRole("button", { name: "Показать A" })).toBeDisabled();
    expect(second).not.toHaveAttribute("aria-invalid", "true");
  });
});

const tabs = [
  { value: "login", label: auth.modes.login, panel: <input aria-label="Email" /> },
  { value: "register", label: auth.modes.register, panel: <input aria-label="Имя" /> }
] as const;

describe("SegmentedTabs", () => {
  it("roves focus, wraps, and links the active tab to its panel without submitting", async () => {
    const user = userEvent.setup();
    const submit = vi.fn();
    function Guest() {
      const [mode, setMode] = useState<AuthMode>("login");
      return (
        <form onSubmit={(event) => { event.preventDefault(); submit(); }}>
          <SegmentedTabs label={auth.dialogTitle} tabs={tabs} value={mode} onChange={setMode} />
        </form>
      );
    }
    renderWithIntl(<Guest />, intl);
    const login = screen.getByRole("tab", { name: auth.modes.login });
    const register = screen.getByRole("tab", { name: auth.modes.register });
    expect(screen.getByRole("tablist")).toHaveAccessibleName(auth.dialogTitle);
    await user.tab();
    expect(login).toHaveFocus();
    for (const [key, selected] of [
      ["ArrowLeft", register], ["ArrowRight", login], ["End", register], ["Home", login],
      ["ArrowRight", register], ["ArrowLeft", login]
    ] as const) {
      await user.keyboard(`{${key}}`);
      expect(selected).toHaveFocus();
      expect(screen.getByRole("tab", { selected: true })).toBe(selected);
      expect(selected.tabIndex).toBe(0);
      expect(screen.getByRole("tab", { selected: false }).tabIndex).toBe(-1);
      const panel = screen.getByRole("tabpanel");
      expect(panel).toHaveAttribute("aria-labelledby", selected.id);
      expect(selected).toHaveAttribute("aria-controls", panel.id);
    }
    await user.click(register);
    await user.tab();
    expect(screen.getByRole("textbox", { name: "Имя" })).toHaveFocus();
    expect(screen.queryByRole("textbox", { name: "Email" })).not.toBeInTheDocument();
    expect(submit).not.toHaveBeenCalled();
  });

  it("leaves selection to the caller", async () => {
    const user = userEvent.setup();
    const change = vi.fn();
    renderWithIntl(<SegmentedTabs label={auth.dialogTitle} tabs={tabs} value="login" onChange={change} />, intl);
    await user.click(screen.getByRole("tab", { name: auth.modes.register }));
    expect(change).toHaveBeenCalledExactlyOnceWith("register");
    expect(screen.getByRole("tab", { selected: true })).toHaveAccessibleName(auth.modes.login);
  });
});

"use client";

import { CircleAlert, Eye } from "lucide-react";
import { type ComponentProps, useId, useState } from "react";

type FieldProps = Pick<ComponentProps<"input">,
  "id" | "name" | "ref" | "autoComplete" | "placeholder" | "disabled" |
  "required" | "readOnly" | "maxLength" | "onBlur"
> & {
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: string;
  error?: string;
};

type TextFieldProps = FieldProps & { type?: "text" | "email" | "tel" | "search" | "url" };
type PasswordFieldProps = FieldProps & { toggleLabel: string };
type InputProps =
  | (TextFieldProps & { toggleLabel?: never })
  | (PasswordFieldProps & { type: "password" });

export function TextField(props: TextFieldProps) {
  return <Field {...props} />;
}

export function PasswordField(props: PasswordFieldProps) {
  return <Field {...props} type="password" />;
}

function Field({
  label, id, value, onChange, error, hint, type = "text", toggleLabel, ...input
}: InputProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const [visible, setVisible] = useState(false);
  const hintId = hint ? `${inputId}-hint` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const description = [hintId, errorId].filter(Boolean).join(" ");

  return (
    <div className="form-field">
      <label className="field-label" htmlFor={inputId}>{label}</label>
      <div className={type === "password" ? "password-control" : undefined}>
        <input
          {...input}
          className="input"
          id={inputId}
          type={visible ? "text" : type}
          value={value}
          onChange={(event) => onChange(event.currentTarget.value)}
          aria-invalid={Boolean(error)}
          aria-describedby={description || undefined}
        />
        {type === "password" && (
          <button
            type="button"
            className="password-toggle"
            disabled={input.disabled}
            aria-label={toggleLabel}
            aria-controls={inputId}
            aria-pressed={visible}
            onClick={() => setVisible((current) => !current)}
          >
            <Eye size={18} aria-hidden="true" />
          </button>
        )}
      </div>
      {hint && <p className="field-hint" id={hintId}>{hint}</p>}
      <div className="field-error" id={errorId} role={error ? "alert" : undefined}>
        {error && <><CircleAlert size={16} aria-hidden="true" /><span>{error}</span></>}
      </div>
    </div>
  );
}

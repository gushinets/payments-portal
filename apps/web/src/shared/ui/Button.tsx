"use client";

import { type ComponentProps, useLayoutEffect, useRef } from "react";

export const ButtonVariant = {
  Primary: "primary",
  Secondary: "secondary",
  Danger: "danger"
} as const;

export type ButtonVariant = (typeof ButtonVariant)[keyof typeof ButtonVariant];

const variantClass = {
  [ButtonVariant.Primary]: "btn-primary",
  [ButtonVariant.Secondary]: "btn-secondary",
  [ButtonVariant.Danger]: "btn-danger"
} satisfies Record<ButtonVariant, string>;

type ButtonProps = Omit<ComponentProps<"button">, "type" | "aria-busy"> & {
  type: "button" | "submit" | "reset";
  variant?: ButtonVariant;
  loading?: boolean;
};

export function Button({
  type, variant = ButtonVariant.Primary, loading = false, disabled, children, className = "",
  onFocus, onBlur, ...props
}: ButtonProps) {
  const focusedButton = useRef<HTMLButtonElement | null>(null);

  useLayoutEffect(() => {
    const button = focusedButton.current;
    if (loading || !button || document.activeElement === button) return;
    focusedButton.current = null;
    if (!disabled && document.activeElement === document.body) button.focus();
  }, [loading, disabled]);

  return (
    <button
      {...props}
      type={type}
      className={`ui-button ${variantClass[variant]} ${className}`.trim()}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      onFocus={(event) => {
        focusedButton.current = event.currentTarget;
        onFocus?.(event);
      }}
      onBlur={(event) => {
        // Native disabling can drop focus to the body until the request finishes.
        if (!event.currentTarget.disabled) focusedButton.current = null;
        onBlur?.(event);
      }}
    >
      {loading && <span className="button-spinner" aria-hidden="true" />}
      {children}
    </button>
  );
}

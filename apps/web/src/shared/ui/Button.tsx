import type { ComponentProps } from "react";

type ButtonProps = Omit<ComponentProps<"button">, "type" | "aria-busy"> & {
  type: "button" | "submit" | "reset";
  variant?: "primary" | "secondary" | "danger";
  loading?: boolean;
};

export function Button({
  type, variant = "primary", loading = false, disabled, children, className = "", ...props
}: ButtonProps) {
  return (
    <button
      {...props}
      type={type}
      className={`ui-button btn-${variant} ${className}`.trim()}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
    >
      {loading && <span className="button-spinner" aria-hidden="true" />}
      {children}
    </button>
  );
}

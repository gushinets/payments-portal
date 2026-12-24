import { ArrowRight, Sparkles } from "lucide-react";
import { cloneElement, type ComponentProps, type CSSProperties, type ReactElement, type ReactNode } from "react";
import type { Link } from "@/i18n/navigation";

export type ProductMark = {
  accent: `--product-${string}`;
  icon: ReactElement;
};

export function accentStyle(accent: ProductMark["accent"]): CSSProperties & { "--product-accent": string } {
  return { "--product-accent": `var(${accent})` };
}

type ProductCardProps = ProductMark & {
  id: string;
  title: string;
  subtitle?: string;
  description: string;
  previewLabel: string;
  preview: ReactNode;
  usage?: string | number;
  usageFraction?: number;
  price?: string | number;
  action: ReactElement<ComponentProps<typeof Link>, typeof Link>;
  highlighted?: boolean;
};

export function ProductGrid({ children }: { children: ReactNode }) {
  return <div className="tools-grid">{children}</div>;
}

export function ProductCard({
  id, title, subtitle, description, accent, icon, previewLabel, preview,
  usage, usageFraction, price, action, highlighted = false
}: ProductCardProps) {
  const titleId = `${id}-title`;
  const hasUsage = usage != null && usage !== "";
  const hasPrice = price != null && price !== "";

  return (
    <article
      className="product-card"
      id={id}
      aria-labelledby={titleId}
      tabIndex={-1}
      style={accentStyle(accent)}
      data-highlighted={highlighted || undefined}
    >
      <div className="product-card-heading">
        <span className="product-mark" aria-hidden="true">{icon}</span>
        <div>
          <h3 id={titleId}>{title}</h3>
          {subtitle && <span>{subtitle}</span>}
        </div>
      </div>
      <p>{description}</p>
      <div className="product-example" aria-hidden="true">
        <span>{previewLabel}</span>
        <div className="product-card-preview" inert>
          <div>{preview}</div>
        </div>
      </div>
      <div className="product-card-footer">
        {(hasUsage || hasPrice) && (
          <div className="product-facts">
            {hasUsage && (
              <span className="product-usage">
                <Sparkles size={14} aria-hidden="true" />
                <span>{usage}</span>
              </span>
            )}
            {hasPrice && <span>{price}</span>}
            {hasUsage && usageFraction != null && (
              <progress aria-hidden="true" value={usageFraction} max={1} />
            )}
          </div>
        )}
        {cloneElement(
          action,
          { className: `ui-button btn-primary ${action.props.className ?? ""}`.trim() },
          <span>{action.props.children}</span>,
          <ArrowRight size={18} aria-hidden="true" />
        )}
      </div>
    </article>
  );
}

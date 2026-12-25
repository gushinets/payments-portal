import { DiscoveryIcon } from "./DiscoveryIcon";
import { Sparkles } from "lucide-react";
import { Children, cloneElement, type ComponentProps, type CSSProperties, type ReactElement, type ReactNode } from "react";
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
  workshop?: ReactNode;
  previewLabel: string;
  accessiblePreview?: boolean;
  preview: ReactNode;
  usage?: string | number;
  usageFraction?: number;
  price?: string | number;
  action: ReactElement<ComponentProps<typeof Link>, typeof Link>;
  highlighted?: boolean;
};

export function ProductGrid({ children }: { children: ReactNode }) {
  return (
    <ul className="product-grid">
      {Children.map(children, (child) => <li className="catalog-item">{child}</li>)}
    </ul>
  );
}

export function ProductCard({
  id, workshop, title, subtitle, description, accent, icon, previewLabel, accessiblePreview = false, preview,
  usage, usageFraction, price, action, highlighted = false
}: ProductCardProps) {
  const titleId = `${id}-title`;
  const hasUsage = usage != null && usage !== "";
  const hasPrice = price != null && price !== "";

  return (
    <>
      {workshop && <span className="catalog-item__workshop">{workshop}</span>}
      <article
        className="product-card"
        id={id}
        aria-labelledby={titleId}
        tabIndex={-1}
        style={accentStyle(accent)}
        data-highlighted={highlighted || undefined}
      >
        <div className="product-card__body">
          <div className="product-card__title-row">
            <span className="product-icon" aria-hidden="true">{icon}</span>
            <div className="product-card__names">
              <h3 className="product-card__name" id={titleId}>{title}</h3>
              {subtitle && <span className="product-card__subtitle">{subtitle}</span>}
            </div>
          </div>
          <p className="product-card__blurb">{description}</p>
          <div className="product-card__example"
            role={accessiblePreview ? "figure" : undefined}
            aria-label={accessiblePreview ? previewLabel : undefined}
            aria-hidden={!accessiblePreview}>
            <span className="product-card__example-label" aria-hidden="true">{previewLabel}</span>
            <div className="product-card__preview" inert={!accessiblePreview}>{preview}</div>
          </div>
          <div className="product-card__footer">
            {(hasUsage || hasPrice) && (
              <div className="product-card__access product-facts">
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
            <div className="product-card__actions">
              {cloneElement(
                action,
                { className: `ui-button btn-primary ${action.props.className ?? ""}`.trim() },
                <span>{action.props.children}</span>,
                <DiscoveryIcon name="arrowRight" />
              )}
            </div>
          </div>
        </div>
      </article>
    </>
  );
}

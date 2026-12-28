import { useTranslations } from "next-intl";
import type { CSSProperties } from "react";
import { Link } from "@/i18n/navigation";
import { accentStyle } from "@/shared/ui";
import { type WorkshopId, workshopTools } from "./presentation";

export function ToolCollection({ workshop }: { workshop: WorkshopId }) {
  const t = useTranslations("Welcome");
  const copy = useTranslations(workshop === "freelancer" ? "Welcome" : "Workshop.ai");
  const catalog = useTranslations("Catalog");
  const tools = workshopTools(workshop);
  const columns: CSSProperties & { "--steps": number } = { "--steps": tools.length };

  return (
    <div className="container section">
      <section className="collection" aria-labelledby="collection-heading">
        <div className="collection__head">
          <h2 id="collection-heading">{copy("collection")}</h2>
          <p>{copy("collectionLead")}</p>
        </div>
        <ol className="collection__steps" style={columns}>
          {tools.map(({ key, accent, id, Icon }, index) => (
            <li key={id} className="collection__step" style={accentStyle(accent)}>
              <span className="collection__step-num">{t("step", { n: index + 1 })}</span>
              <span className="collection__step-title">
                <span className="product-icon product-icon--sm"><Icon /></span>
                <Link href={`/products/${id}`}>{catalog(`products.${key}.name`)}</Link>
              </span>
              <p>{copy(`${key}.step`)}</p>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

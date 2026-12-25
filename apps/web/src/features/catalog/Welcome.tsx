import { getTranslations } from "next-intl/server";
import { Link } from "@/i18n/navigation";
import { accentStyle, DiscoveryIcon } from "@/shared/ui";
import { briefDecoder, tools } from "./presentation";
import { ToolExample } from "./ToolExample";

const projectTools = tools.filter((tool) => tool.workshop === "freelancer");

export async function Welcome() {
  const [t, catalog] = await Promise.all([getTranslations("Welcome"), getTranslations("Catalog")]);
  const action = (
    <Link className="ui-button btn-primary" href="/products">
      <span>{t("action")}</span><DiscoveryIcon name="arrowRight" />
    </Link>
  );
  return (
    <div className="welcome">
      <section className="container landing-hero">
        <h1 className="display">{t("heading")}</h1>
        <p className="showcase-intro__lead">{t("intro")}</p>
        <div className="landing-hero__cta">{action}<span className="muted">{t("note")}</span></div>
      </section>
      <section className="container section landing-split">
        <div>
          <h2>{t("audienceTitle")}</h2>
          <p className="muted">{t("audience")}</p>
          {(["freelancer", "ai"] as const).map((workshop) => (
            <div key={workshop}>
              <h3>{catalog(`workshops.${workshop}`)}</h3>
              <p className="muted">{t(workshop)}</p>
            </div>
          ))}
        </div>
        <div>
          <h2>{t("tasks")}</h2>
          <dl className="terms">
            {projectTools.map(({ key }) => (
              <div key={key}>
                <dt>{t(`${key}.title`)}</dt>
                <dd>{t(`${key}.text`)}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>
      <section className="container section">
        <div className="section-head"><h2>{t("workflow")}</h2></div>
        <ol className="landing-steps">
          {(["choose", "prepare", "review"] as const).map((key) => (
            <li key={key}>
              <strong>{t(`${key}Title`)}</strong>
              <span>{t(key)}</span>
            </li>
          ))}
        </ol>
      </section>
      <section className="container section">
        <div className="section-head"><h2>{t("demo")}</h2></div>
        <div className="io" style={accentStyle(briefDecoder.accent)}>
          <div className="io__block">
            <h3>{t("input")}</h3>
            <dl className="example__items"><dt>{t("briefLabel")}</dt><dd>{t("brief")}</dd></dl>
          </div>
          <div className="io__block io__block--out">
            <h3>{t("output")}</h3>
            <ToolExample tool={briefDecoder.key} standalone />
          </div>
        </div>
        <div className="landing-hero__cta">{action}</div>
      </section>
      <div className="container section">
        <section className="collection" aria-labelledby="collection-heading">
          <div className="collection__head">
            <h2 id="collection-heading">{t("collection")}</h2>
            <p>{t("collectionLead")}</p>
          </div>
          <ol className="collection__steps">
            {projectTools.map(({ key, accent, id, Icon }, index) => (
              <li key={id} className="collection__step" style={accentStyle(accent)}>
                <span className="collection__step-num">{t("step", { n: index + 1 })}</span>
                <span className="collection__step-title">
                  <span className="product-icon product-icon--sm"><Icon /></span>
                  <Link href={`/products/${id}`}>{catalog(`products.${key}.name`)}</Link>
                </span>
                <p>{t(`${key}.step`)}</p>
              </li>
            ))}
          </ol>
        </section>
      </div>
    </div>
  );
}

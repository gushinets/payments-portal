import { DiscoveryIcon } from "@/shared/ui";
import { useTranslations } from "next-intl";
import type { tools } from "./presentation";

type ToolKey = typeof tools[number]["key"];

const statusIcon = { ok: "check", warn: "alert", miss: "close" } as const;

function ResultRows({ rows }: {
  rows: [label: string, value: string, status: "ok" | "warn" | "miss", warning?: string][];
}) {
  return (
    <dl className="preview__rows">
      {rows.map(([label, value, status, warning]) => (
        <div className="preview__row" key={label}>
          <dt>{label}</dt>
          <dd>{value}{warning && <span className="visually-hidden"> {warning}</span>}</dd>
          <span className={`preview__status preview__status--${status}`} aria-hidden="true">
            <DiscoveryIcon name={statusIcon[status]} />
          </span>
        </div>
      ))}
    </dl>
  );
}

export function ToolExample({ tool, standalone = false }: { tool: ToolKey; standalone?: boolean }) {
  const t = useTranslations("Catalog");
  return (
    <div className={standalone ? "preview preview--standalone" : "preview"}
      role={standalone ? "figure" : undefined} aria-label={standalone ? t("example") : undefined}>
      <ExampleContent tool={tool} standalone={standalone} />
    </div>
  );
}

function ExampleContent({ tool, standalone }: { tool: ToolKey; standalone: boolean }) {
  const t = useTranslations("Catalog.products");
  const example = t(`${tool}.example`);
  switch (tool) {
    case "briefDecoder":
      return <>
        <div className="preview__bar"><span>{t("briefDecoder.bar")}</span></div>
        <ResultRows rows={[
          [t("briefDecoder.goal"), t("briefDecoder.goalValue"), "ok"],
          [t("briefDecoder.deadline"), t("briefDecoder.deadlineValue"), "warn", t("briefDecoder.deadlineWarning")],
          [t("briefDecoder.budget"), t("briefDecoder.budgetValue"), "miss"]
        ]} />
        <p className="preview__foot">{example}</p>
      </>;
    case "acceptanceBuilder":
      return <>
        <div className="preview__bar"><span>{t("acceptanceBuilder.bar")}</span></div>
        <ResultRows rows={[
          [t("acceptanceBuilder.scope"), t("acceptanceBuilder.scopeValue"), "ok"],
          [t("acceptanceBuilder.requirements"), t("acceptanceBuilder.requirementsValue"), "warn"],
          [t("acceptanceBuilder.completeness"), t("acceptanceBuilder.completenessValue"), "warn"]
        ]} />
        <p className="preview__foot">{example}</p>
      </>;
    case "proposalAi":
      return <>
        <div className="preview__bar"><span>{t("proposalAi.bar")}</span><span className="preview__meta">{t("proposalAi.tone")}</span></div>
        <p className="preview__letter">{example}</p>
      </>;
    case "clientUpdateWriter":
      return <>
        {standalone && <>
          <div className="preview__tabs">
            <span className="preview__tab">{t("clientUpdateWriter.update")}</span>
            <span className="preview__tab preview__tab--on">{t("clientUpdateWriter.replyDraft")}</span>
            <span className="preview__tab">{t("clientUpdateWriter.prepaidRequest")}</span>
          </div>
          <p className="preview__bubble">{t("clientUpdateWriter.incoming")}</p>
        </>}
        <p className="preview__bubble preview__bubble--out">{example}</p>
      </>;
    case "documentSummary":
      return <>
        <div className="preview__bar"><span>{t("documentSummary.bar")}</span></div>
        <p className="preview__letter preview__letter--short">{example}</p>
        <ul className="preview__points">
          <li>{t("documentSummary.update")}</li>
          <li>{t("documentSummary.decision")}</li>
        </ul>
        <p className="preview__foot">{t("documentSummary.summary")}</p>
      </>;
    case "promptOptimizer":
      return <>
        <div className="preview__bar"><span>{t("promptOptimizer.bar")}</span><span className="preview__meta">{t("promptOptimizer.changes")}</span></div>
        <div className="preview__code">
          <span>{example}</span>
          <span>{t("promptOptimizer.task")}</span>
          <span>{t("promptOptimizer.format")}</span>
        </div>
      </>;
  }
}

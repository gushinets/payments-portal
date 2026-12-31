"use client";

import { Copy } from "lucide-react";
import { useState } from "react";

import { SegmentedTabs } from "@/shared/ui";
import type messages from "@/messages/en.json";

type Guide = typeof messages.ProductGuide;
type Labels = Guide["labels"];
type ExampleId = keyof Guide["examples"];
type Example = {
  id: ExampleId;
  label: string;
  input: string;
  result: string;
  note?: string;
};

function ExamplePanel({ example, labels }: { example: Example; labels: Labels }) {
  const [status, setStatus] = useState<"idle" | "pending" | "copied" | "manual">("idle");

  async function copy() {
    try {
      if (!window.isSecureContext || !navigator.clipboard?.writeText) {
        setStatus("manual");
        return;
      }
      setStatus("pending");
      await navigator.clipboard.writeText(example.result);
      setStatus("copied");
    } catch {
      setStatus("manual");
    }
  }

  return (
    <div className="io">
      <div className="io__block">
        <h3>{labels.input}</h3>
        <p className="example-text">{example.input}</p>
      </div>
      <div className="io__block io__block--out">
        <div className="example-heading">
          <h3>{labels.output}</h3>
          <button type="button" className="ui-button btn-secondary" onClick={copy} disabled={status === "pending"}>
            <Copy aria-hidden="true" size={16} />{labels.copy}
          </button>
        </div>
        <p role="status" className="copy-feedback">
          {status === "copied" || status === "manual" ? labels[status] : null}
        </p>
        <p className="example-text example-result">{example.result}</p>
        {example.note && <p className="example-note">{example.note}</p>}
      </div>
    </div>
  );
}

export function ProductExamples({ examples, labels }: { examples: Example[]; labels: Labels }) {
  const [active, setActive] = useState(examples[0].id);
  return (
    <section className="product-examples" id="example" tabIndex={-1} aria-labelledby="example-heading">
      <div className="section-head">
        <h2 id="example-heading">{labels.what}</h2>
        <p>{labels.prepared}</p>
      </div>
      {examples.length === 1 ? <ExamplePanel key={examples[0].id} example={examples[0]} labels={labels} /> : (
        <SegmentedTabs
          label={labels.what}
          value={active}
          onChange={setActive}
          tabs={examples.map((example) => ({
            value: example.id,
            label: example.label,
            panel: <ExamplePanel key={example.id} example={example} labels={labels} />
          }))}
        />
      )}
    </section>
  );
}

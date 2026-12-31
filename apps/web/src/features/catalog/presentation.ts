import { products } from "@/shared/config/products";
import type messages from "@/messages/en.json";
import type { ComponentType } from "react";
import { AcceptanceIcon, BriefIcon, ProposalIcon, PromptIcon, SummaryIcon, UpdateIcon } from "./ToolIcons";

export const categories = ["all", "analysis", "client_texts", "documents", "prompts"] as const;

type Tool = {
  id: string;
  key: keyof typeof messages["Catalog"]["products"];
  workshop: keyof typeof messages["Catalog"]["workshops"];
  category: Exclude<typeof categories[number], "all">;
  accent: `--product-${string}`;
  Icon: ComponentType;
  commercial: boolean;
  next: (typeof products)[keyof typeof products]["id"];
  examples: readonly (keyof typeof messages.ProductGuide.examples)[];
  store?: string;
};

export const briefDecoder = {
  ...products.briefDecoder, key: "briefDecoder", workshop: "freelancer", category: "analysis",
  accent: "--product-brief-decoder", Icon: BriefIcon,
  next: products.proposalAi.id, examples: ["brief"]
} as const;

// These keys own Portal URLs. Only confirmed identities can enter billing.
export const tools = [
  briefDecoder,
  {
    ...products.proposalAi, key: "proposalAi", workshop: "freelancer", category: "client_texts",
    accent: "--product-proposal-ai", Icon: ProposalIcon,
    next: products.clientUpdateWriter.id, examples: ["proposal"]
  },
  {
    ...products.clientUpdateWriter, key: "clientUpdateWriter", workshop: "freelancer", category: "client_texts",
    accent: "--product-client-update-writer", Icon: UpdateIcon,
    next: products.acceptanceBuilder.id, examples: ["update", "reply", "advance"]
  },
  {
    ...products.acceptanceBuilder, key: "acceptanceBuilder", workshop: "freelancer", category: "analysis",
    accent: "--product-acceptance-builder", Icon: AcceptanceIcon,
    next: products.briefDecoder.id, examples: ["draft", "check"]
  },
  {
    ...products.documentSummary, key: "documentSummary", workshop: "ai", category: "documents",
    accent: "--product-document-summary", Icon: SummaryIcon,
    next: products.promptOptimizer.id, examples: ["summary"],
    store: "https://chromewebstore.google.com/detail/document-summary/ecjphjfehkdpkbppifhaacdeepcaglbk"
  },
  {
    ...products.promptOptimizer, key: "promptOptimizer", workshop: "ai", category: "prompts",
    accent: "--product-prompt-optimizer", Icon: PromptIcon,
    next: products.documentSummary.id, examples: ["prompt"],
    store: "https://chromewebstore.google.com/detail/promptoptimizer-%E2%80%93-ai-prom/fbageijibmjblopdbgpdcpkojhnjjbpe"
  }
] as const satisfies readonly Tool[];

export type WorkshopId = typeof tools[number]["workshop"];

export function workshopTools(workshop: WorkshopId) {
  return tools.filter((tool) => tool.workshop === workshop);
}

export function findTool(productId: string) {
  return tools.find(({ id }) => id === productId);
}

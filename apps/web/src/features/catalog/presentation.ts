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
};

export const briefDecoder = {
  id: "brief_decoder", key: "briefDecoder", workshop: "freelancer", category: "analysis",
  accent: "--product-brief-decoder", Icon: BriefIcon, commercial: true
} as const;

// These keys own Portal URLs. Only confirmed identities can enter billing.
export const tools = [
  briefDecoder,
  {
    id: "proposal_ai", key: "proposalAi", workshop: "freelancer", category: "client_texts",
    accent: "--product-proposal-ai", Icon: ProposalIcon, commercial: true
  },
  {
    id: "client_update_writer", key: "clientUpdateWriter", workshop: "freelancer", category: "client_texts",
    accent: "--product-client-update-writer", Icon: UpdateIcon, commercial: true
  },
  {
    id: "acceptance_builder", key: "acceptanceBuilder", workshop: "freelancer", category: "analysis",
    accent: "--product-acceptance-builder", Icon: AcceptanceIcon, commercial: true
  },
  {
    id: "document_summary", key: "documentSummary", workshop: "ai", category: "documents",
    accent: "--product-document-summary", Icon: SummaryIcon, commercial: false
  },
  {
    id: "prompt_optimizer", key: "promptOptimizer", workshop: "ai", category: "prompts",
    accent: "--product-prompt-optimizer", Icon: PromptIcon, commercial: true
  }
] as const satisfies readonly Tool[];

export type WorkshopId = typeof tools[number]["workshop"];

export function workshopTools(workshop: WorkshopId) {
  return tools.filter((tool) => tool.workshop === workshop);
}

export function findTool(productId: string) {
  return tools.find(({ id }) => id === productId);
}

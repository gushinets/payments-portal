export const products = {
  briefDecoder: { id: "brief_decoder", commercial: true },
  proposalAi: { id: "proposal_ai", commercial: true },
  clientUpdateWriter: { id: "client_update_writer", commercial: true },
  acceptanceBuilder: { id: "acceptance_builder", commercial: true },
  documentSummary: { id: "document_summary", commercial: false },
  promptOptimizer: { id: "prompt_optimizer", commercial: true }
} as const;

export function findProduct(productId: string) {
  return Object.values(products).find(({ id }) => id === productId);
}

// An enabled source can also publish opaque IDs outside the presentation registry.
export function isCommercialProduct(productId: string): boolean {
  return findProduct(productId)?.commercial !== false;
}

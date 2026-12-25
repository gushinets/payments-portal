import type { Metadata } from "next";
import { createWorkshopMetadata, Workshop } from "@/features/catalog";

export async function generateMetadata(): Promise<Metadata> {
  return createWorkshopMetadata("ai");
}

export default function AIWorkshopPage() {
  return <Workshop workshop="ai" />;
}

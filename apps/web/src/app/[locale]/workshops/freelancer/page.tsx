import type { Metadata } from "next";
import { createWorkshopMetadata, Workshop } from "@/features/catalog";

export async function generateMetadata(): Promise<Metadata> {
  return createWorkshopMetadata("freelancer");
}

export default function FreelancerWorkshopPage() {
  return <Workshop workshop="freelancer" />;
}

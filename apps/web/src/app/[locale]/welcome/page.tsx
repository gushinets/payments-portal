import type { Metadata } from "next";
import { Welcome } from "@/features/catalog";
import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";

export async function generateMetadata(): Promise<Metadata> {
  return createLocalizedMetadata(await getCurrentRouteLocale(), "/welcome");
}

export default function WelcomePage() {
  return <Welcome />;
}

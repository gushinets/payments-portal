import type { Metadata } from "next";
import { NextIntlClientProvider } from "next-intl";
import { getMessages } from "next-intl/server";

import { AccountClient, parseCheckout } from "@/features/account";
import { LANGUAGE_TAG_BY_ROUTE_LOCALE } from "@/generated/locales";
import { getCurrentRouteLocale } from "@/i18n/current-locale";
import { createLocalizedMetadata } from "@/i18n/metadata";

export async function generateMetadata(): Promise<Metadata> {
  return createLocalizedMetadata(await getCurrentRouteLocale(), "/account");
}

export default async function AccountPage({ searchParams }: {
  searchParams: Promise<{ product?: string | string[]; purchase?: string | string[]; purchaseUnavailable?: string | string[] }>;
}) {
  const [messages, locale, query] = await Promise.all([
    getMessages(),
    getCurrentRouteLocale(),
    searchParams
  ]);
  const target = parseCheckout(query);
  return (
    <NextIntlClientProvider
      messages={{
        Auth: messages.Auth,
        Account: messages.Account,
        Billing: messages.Billing,
        CatalogPreview: messages.CatalogPreview,
        Purchase: messages.Purchase,
        EmailVerification: messages.EmailVerification
      }}
    >
      <AccountClient key={JSON.stringify(target)} languageTag={LANGUAGE_TAG_BY_ROUTE_LOCALE[locale]} initialTarget={target} />
    </NextIntlClientProvider>
  );
}

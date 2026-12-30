import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { NextIntlClientProvider } from "next-intl";

import { CheckoutSessionProvider } from "@/features/billing";
import {
  paymentMethods,
  seller,
  supportEmail
} from "@/features/catalog";
import { legalLinks } from "@/features/legal";
import {
  LANGUAGE_TAG_BY_ROUTE_LOCALE,
  SUPPORTED_ROUTE_LOCALES,
  isRouteLocale
} from "@/generated/locales";
import { APP_METADATA_BASE } from "@/i18n/metadata";
import { SiteShell } from "@/shared/ui";

import { portalFontVariables } from "../fonts";

import "../account.css";
import "../catalog.css";
import "../globals.css";
import "../buttons.css";
import "../legal-and-footer.css";
import "../responsive.css";

type LocaleLayoutProps = Readonly<{
  children: React.ReactNode;
  params: Promise<{ locale: string }>;
}>;

export const metadata: Metadata = {
  metadataBase: APP_METADATA_BASE
};

// Permit source-backed product IDs that are unknown at build time. Locale
// membership remains enforced by isRouteLocale below.
export const dynamicParams = true;

export function generateStaticParams() {
  return SUPPORTED_ROUTE_LOCALES.map((locale) => ({ locale }));
}

export default async function LocaleLayout({
  children,
  params
}: LocaleLayoutProps) {
  const { locale } = await params;

  if (!isRouteLocale(locale)) {
    notFound();
  }

  return (
    <html
      lang={LANGUAGE_TAG_BY_ROUTE_LOCALE[locale]}
      className={portalFontVariables}
    >
      <body>
        <NextIntlClientProvider locale={locale} messages={null}>
          <SiteShell
            footer={{ seller, supportEmail, legalLinks, paymentMethods }}
            locale={locale}
          >
            <CheckoutSessionProvider>{children}</CheckoutSessionProvider>
          </SiteShell>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}

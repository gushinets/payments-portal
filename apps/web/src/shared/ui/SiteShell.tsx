import { Suspense } from "react";
import { NextIntlClientProvider } from "next-intl";
import { getMessages } from "next-intl/server";
import {
  LANGUAGE_TAG_BY_ROUTE_LOCALE,
  type RouteLocale
} from "@/generated/locales";
import { CookieBanner } from "./CookieBanner";
import { Footer, FooterContent } from "./Footer";
import { HeaderAccount } from "./HeaderAccount";
import { HeaderNavigation } from "./HeaderNavigation";
import { LocaleSwitcher } from "./LocaleSwitcher";
import { WorkshopEntryScroll } from "./WorkshopLink";

export async function SiteShell({
  children,
  footer,
  locale
}: {
  children: React.ReactNode;
  footer: FooterContent;
  locale: RouteLocale;
}) {
  const messages = await getMessages();

  return (
    <div className="site-shell">
      <a className="skip-link" href="#main">{messages.Navigation.skip}</a>
      <NextIntlClientProvider
        messages={{
          Navigation: messages.Navigation,
          Auth: messages.Auth,
          EmailVerification: messages.EmailVerification
        }}
      >
        <header className="top-nav site-header">
          <HeaderNavigation logo={messages.Footer.brand} workshops={messages.Catalog.workshops}>
            <Suspense fallback={null}>
              <LocaleSwitcher locale={locale} />
            </Suspense>
            <HeaderAccount languageTag={LANGUAGE_TAG_BY_ROUTE_LOCALE[locale]} />
          </HeaderNavigation>
        </header>
      </NextIntlClientProvider>
      <NextIntlClientProvider
        messages={{ CookieBanner: messages.CookieBanner }}
      >
        <CookieBanner />
      </NextIntlClientProvider>
      <main id="main" tabIndex={-1} className="site-main">{children}</main>
      <WorkshopEntryScroll />
      <Footer {...footer} />
    </div>
  );
}

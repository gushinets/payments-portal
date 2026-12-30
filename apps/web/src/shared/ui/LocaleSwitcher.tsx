"use client";

import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";
import { Suspense, useContext } from "react";

import {
  DISPLAY_NAME_BY_ROUTE_LOCALE,
  LANGUAGE_TAG_BY_ROUTE_LOCALE,
  SUPPORTED_ROUTE_LOCALES,
  type RouteLocale
} from "@/generated/locales";
import { Link, usePathname } from "@/i18n/navigation";
import {
  CANONICAL_LEGAL_LOCALE_PREFIX,
  CANONICAL_LEGAL_PATHS
} from "@/shared/config/legal-links";
import { LocaleSwitchBlocked } from "./locale-switching";

const localeSwitchingBlockedPathnames = new Set([
  "/reset-password",
  "/verify-email",
  ...CANONICAL_LEGAL_PATHS.map((pathname) =>
    pathname.slice(CANONICAL_LEGAL_LOCALE_PREFIX.length)
  )
]);

export function isLocaleSwitchingBlockedPathname(pathname: string): boolean {
  return localeSwitchingBlockedPathnames.has(pathname);
}

const displayOrder: Record<RouteLocale, number> = {
  ru: 0, en: 1, de: 2, fr: 3, es: 4, it: 5, pt: 6
};
const menuLocales = [...SUPPORTED_ROUTE_LOCALES].sort((a, b) => displayOrder[a] - displayOrder[b]);

export function LocaleSwitcher({ locale }: { locale: RouteLocale }) {
  const pathname = usePathname();
  if (useContext(LocaleSwitchBlocked) || isLocaleSwitchingBlockedPathname(pathname)) {
    return null;
  }

  // A fast redirect can change the route before the original menu hydrates.
  return (
    <Suspense key={pathname} fallback={null}>
      <LocaleMenu locale={locale} pathname={pathname} />
    </Suspense>
  );
}

function LocaleMenu({ locale, pathname }: { locale: RouteLocale; pathname: string }) {
  const t = useTranslations("Navigation.localeSwitcher");
  const searchParams = useSearchParams();
  const query = searchParams.toString();
  const billing = pathname === "/account" && (searchParams.has("product") || searchParams.has("purchase") || searchParams.has("purchaseUnavailable"));
  const destination = query ? `${pathname}?${query}${billing ? "#billing" : ""}` : pathname;

  return (
    <details
      className="lang-switch locale-switcher"
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !event.currentTarget.open) return;
        event.preventDefault();
        event.currentTarget.open = false;
        event.currentTarget.querySelector("summary")?.focus();
      }}
    >
      <summary
        className="locale-switcher-summary"
        aria-label={t("summaryAriaLabel", {
          language: DISPLAY_NAME_BY_ROUTE_LOCALE[locale]
        })}
      >
        <span>{DISPLAY_NAME_BY_ROUTE_LOCALE[locale]}</span>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor"
          strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m4 6 4 4 4-4" />
        </svg>
      </summary>
      <nav className="locale-switcher-menu" aria-label={t("menuAriaLabel")}>
        {menuLocales.map((routeLocale) => (
          <Link
            className="locale-switcher-link"
            href={destination}
            hrefLang={LANGUAGE_TAG_BY_ROUTE_LOCALE[routeLocale]}
            locale={routeLocale}
            aria-current={routeLocale === locale ? "page" : undefined}
            key={routeLocale}
          >
            <span lang={LANGUAGE_TAG_BY_ROUTE_LOCALE[routeLocale]}>
              {DISPLAY_NAME_BY_ROUTE_LOCALE[routeLocale]}
            </span>
          </Link>
        ))}
      </nav>
    </details>
  );
}

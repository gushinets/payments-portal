"use client";

import { useLocale } from "next-intl";
import { usePathname } from "next/navigation";
import { useLayoutEffect, type ReactNode } from "react";
import { getPathname, Link, usePathname as useLocalizedPathname } from "@/i18n/navigation";
import { workshopHeadingId, workshopPaths } from "./navigation-links";

let pendingWorkshopPath: string | null = null;

export function WorkshopEntryScroll() {
  const pathname = usePathname();

  useLayoutEffect(() => {
    // History traversal restores its own scroll position.
    function clearPendingEntry() {
      pendingWorkshopPath = null;
    }
    window.addEventListener("popstate", clearPendingEntry);
    return () => window.removeEventListener("popstate", clearPendingEntry);
  }, []);

  useLayoutEffect(() => {
    const destination = pendingWorkshopPath;
    pendingWorkshopPath = null;
    if (destination !== pathname) return;

    // A smooth task scroll can still be in progress when the route commits.
    const frame = requestAnimationFrame(() => {
      if (window.location.pathname === destination) {
        window.scrollTo({ top: 0, behavior: "instant" });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [pathname]);

  return null;
}

export function WorkshopLink({ workshop, children, className }: {
  workshop: keyof typeof workshopPaths;
  children: ReactNode;
  className?: string;
}) {
  const href = workshopPaths[workshop];
  const locale = useLocale();
  const current = useLocalizedPathname() === href;

  return (
    <Link href={href} className={className} aria-current={current ? "page" : undefined}
      onNavigate={(event) => {
        if (!current) {
          // Wait for the new route before scrolling so Back can restore the source.
          pendingWorkshopPath = getPathname({ href, locale });
          return;
        }
        if (!window.location.search && !window.location.hash) event.preventDefault();
        document.getElementById(workshopHeadingId)?.focus({ preventScroll: true });
        requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: "instant" }));
      }}
    >
      {children}
    </Link>
  );
}

"use client";

import type { ReactNode } from "react";
import { Link, usePathname } from "@/i18n/navigation";
import { workshopHeadingId, workshopPaths } from "./navigation-links";

export function WorkshopLink({ workshop, children, className }: {
  workshop: keyof typeof workshopPaths;
  children: ReactNode;
  className?: string;
}) {
  const href = workshopPaths[workshop];
  const current = usePathname() === href;

  return (
    <Link href={href} className={className} aria-current={current ? "page" : undefined}
      onNavigate={(event) => {
        if (current) {
          if (!window.location.search && !window.location.hash) event.preventDefault();
          document.getElementById(workshopHeadingId)?.focus({ preventScroll: true });
        }
        // A pending task scroll can outlive navigation to either workshop.
        requestAnimationFrame(() => window.scrollTo({ top: 0, behavior: "instant" }));
      }}
    >
      {children}
    </Link>
  );
}

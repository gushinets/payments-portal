"use client";

import { DiscoveryIcon } from "./DiscoveryIcon";
import { blogUrl, workshopHeadingId, type workshopPaths } from "./navigation-links";
import { WorkshopLink } from "./WorkshopLink";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link, usePathname } from "@/i18n/navigation";

export function HeaderNavigation({ logo, workshops, children }: {
  logo: string;
  workshops: Record<keyof typeof workshopPaths, string>;
  children: ReactNode;
}) {
  const t = useTranslations("Navigation");
  const pathname = usePathname();
  const [openPath, setOpenPath] = useState<string | null>(null);
  const open = openPath === pathname;
  const id = useId();
  const navigation = useRef<HTMLElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  if (openPath !== null && !open) setOpenPath(null);

  useEffect(() => {
    if (!open) return;
    function closeOnFocusExit(event: FocusEvent) {
      const target = event.target;
      // The account dialog is portalled outside the nav and restores focus here.
      if (!(target instanceof Element) || navigation.current?.contains(target) || target.closest("dialog")) return;
      // Task selection and workshop re-entry move focus even on touch devices.
      if (target.id !== workshopHeadingId && !target.matches(":focus-visible, .product-card")) return;
      close();
    }
    document.addEventListener("focusin", closeOnFocusExit);
    return () => document.removeEventListener("focusin", closeOnFocusExit);
  }, [open]);

  function close() {
    setOpenPath(null);
    menu.current?.querySelector("details")?.removeAttribute("open");
  }

  return (
    <nav ref={navigation} className="container site-header__bar" aria-label={t("mainAriaLabel")} onKeyDown={(event) => {
      if (open && event.key === "Escape" && !event.defaultPrevented) {
        close();
        button.current?.focus();
      }
    }} onClick={(event) => {
      const link = event.target instanceof Element ? event.target.closest("a") : null;
      if (!link) return;

      if (link === document.activeElement && link.getAttribute("aria-current") === "page") {
        const summary = link.closest("details")?.querySelector("summary");
        if (summary) {
          const toggle = button.current;
          // Move focus before closing the disclosure that contains the active link.
          (toggle?.getClientRects().length ? toggle : summary).focus();
        }
      }
      close();
    }}>
      <Link className="brand" href="/" aria-current={pathname === "/" ? "page" : undefined}>
        <span className="brand__mark" aria-hidden="true"><DiscoveryIcon name="spark" /></span>{logo}
      </Link>
      <button
        ref={button}
        type="button"
        className="menu-toggle menu-button"
        aria-controls={id}
        aria-expanded={open}
        aria-label={t(open ? "closeMenu" : "openMenu")}
        onClick={() => open ? close() : setOpenPath(pathname)}
      >
        <DiscoveryIcon name={open ? "close" : "menu"} />
      </button>
      <div id={id} ref={menu} className="mobile-menu" data-open={open}>
        <div className="site-nav">
          <WorkshopLink className="site-nav__link" workshop="freelancer">{workshops.freelancer}</WorkshopLink>
          <WorkshopLink className="site-nav__link" workshop="ai">{workshops.ai}</WorkshopLink>
          <a className="site-nav__link" href={blogUrl}>{t("blog")}</a>
        </div>
        <div className="site-header__actions" onBlur={({ target, relatedTarget }) => {
          // Collapsing the inline mobile list on pointer down would move the login button before click.
          if (button.current?.getClientRects().length) return;
          const languages = target.closest("details");
          if (languages && !languages.contains(relatedTarget)) languages.open = false;
        }}>
          {children}
        </div>
      </div>
    </nav>
  );
}

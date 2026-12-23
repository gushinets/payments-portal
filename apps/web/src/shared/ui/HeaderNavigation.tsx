"use client";

import { DiscoveryIcon } from "./DiscoveryIcon";
import { blogUrl } from "./navigation-links";
import { useTranslations } from "next-intl";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link, usePathname } from "@/i18n/navigation";

export function HeaderNavigation({ logo, children }: { logo: string; children: ReactNode }) {
  const t = useTranslations("Navigation");
  const pathname = usePathname();
  const [openPath, setOpenPath] = useState<string | null>(null);
  const open = openPath === pathname;
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  if (openPath !== null && !open) setOpenPath(null);

  useEffect(() => {
    if (!open) return;
    function escape(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      close();
      button.current?.focus();
    }
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [open]);

  function close() {
    setOpenPath(null);
    menu.current?.querySelector("details")?.removeAttribute("open");
  }

  return (
    <nav className="container site-header__bar" aria-label={t("mainAriaLabel")} onClick={(event) => {
      if (event.target instanceof Element && event.target.closest("a")) close();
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
          <a className="site-nav__link" href={blogUrl}>{t("blog")}</a>
        </div>
        <div className="site-header__actions">{children}</div>
      </div>
    </nav>
  );
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ArrowUpRight, Menu, Moon, Pause, Play, Sun } from "lucide-react";
import { useEffect, useRef } from "react";
import { useTheme } from "@/components/theme-provider";
import { VaultBrand } from "@/components/VaultBrand";
import { useSiteEffects } from "./SiteEffects";

const PRODUCT_LINKS = [
  { href: "/about", label: "About" },
  { href: "/features", label: "Features" },
  { href: "/workflow", label: "Workflow" },
  { href: "/security", label: "Security" },
] as const;

export function LandingNavbar({ workspaceLabel }: { workspaceLabel?: string }) {
  const { theme, toggleTheme } = useTheme();
  const effects = useSiteEffects();
  const pathname = usePathname();
  const menu = useRef<HTMLDetailsElement>(null);
  const header = useRef<HTMLElement>(null);
  const closeMenu = () => {
    if (menu.current) menu.current.open = false;
  };
  useEffect(() => {
    closeMenu();
    const compact = window.matchMedia("(max-width: 64rem)");
    const onResize = () => { if (!compact.matches) closeMenu(); };
    const onClick = (event: MouseEvent) => {
      if (event.target instanceof Node && !header.current?.contains(event.target)) closeMenu();
    };
    compact.addEventListener("change", onResize);
    document.addEventListener("click", onClick);
    return () => {
      compact.removeEventListener("change", onResize);
      document.removeEventListener("click", onClick);
    };
  }, [pathname]);

  return (
    <header className="site-header" ref={header}>
      <div className="site-wrap site-nav-inner">
        <Link href="/" className="site-wordmark" aria-label="VaultBI home" onClick={closeMenu}>
          <VaultBrand size={35} />
        </Link>
        <nav aria-label="Product" className="site-desktop-links">
          {PRODUCT_LINKS.map(({ href, label }) => <Link href={href} key={href} aria-current={pathname === href ? "page" : undefined}>{label}</Link>)}
        </nav>
        <details ref={menu} className="site-mobile-menu" onKeyDown={(event) => {
          if (event.key === "Escape" && menu.current?.open) {
            closeMenu();
            menu.current.querySelector("summary")?.focus();
          }
        }}>
          <summary className="site-icon-button"><Menu size={19} aria-hidden /><span className="sr-only">Site menu</span></summary>
          <nav aria-label="Mobile navigation" className="site-menu-panel">
            {PRODUCT_LINKS.map(({ href, label }) => (
              <Link href={href} key={href} aria-current={pathname === href ? "page" : undefined} onClick={closeMenu}>{label}</Link>
            ))}
            {workspaceLabel ? (
              <Link href="/workspace" onClick={closeMenu} className="site-button site-primary site-mobile-workspace">
                {workspaceLabel}<ArrowUpRight size={16} aria-hidden />
              </Link>
            ) : (
              <>
                <Link href="/demo" onClick={closeMenu}>Finance demo</Link>
                <Link href="/login" onClick={closeMenu}>Sign in</Link>
                <Link href="/admin/login" onClick={closeMenu}>Admin portal</Link>
                <Link href="/signup" onClick={closeMenu} className="site-button site-primary">Get started</Link>
              </>
            )}
          </nav>
        </details>
        <div className="site-nav-actions">
          <button type="button" className="site-icon-button" onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to dim light theme" : "Switch to Midnight theme"}>
            {theme === "dark" ? <Sun size={18} aria-hidden /> : <Moon size={18} aria-hidden />}
          </button>
          <button type="button" className="site-icon-button site-effects-button" onClick={effects.toggle}
            aria-label={effects.reduced ? "Effects paused by system preference" : effects.enabled ? "Pause effects" : "Resume effects"}
            disabled={effects.reduced}>
            {effects.enabled ? <Pause size={17} aria-hidden /> : <Play size={17} aria-hidden />}
            <span>{effects.reduced ? "Effects paused" : effects.enabled ? "Pause effects" : "Resume effects"}</span>
          </button>
          {workspaceLabel ? (
            <Link href="/workspace" className="site-button site-primary site-desktop-cta">
              {workspaceLabel}<ArrowUpRight size={16} aria-hidden />
            </Link>
          ) : (
            <>
              <Link href="/admin/login" className="site-sign-in">Admin portal</Link>
              <Link href="/login" className="site-sign-in">Sign in</Link>
              <Link href="/demo" className="site-button site-primary site-desktop-cta">Finance demo</Link>
            </>
          )}
        </div>
      </div>
    </header>
  );
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Menu, Moon, Sun } from "lucide-react";
import { useRef } from "react";
import { useTheme } from "@/components/theme-provider";
import { VaultBrand } from "@/components/VaultBrand";

const PRODUCT_LINKS = [
  { href: "/features", label: "Features" },
  { href: "/workflow", label: "Workflow" },
  { href: "/security", label: "Security" },
] as const;

export function LandingNavbar({
  userAuthenticated,
  adminAuthenticated,
}: {
  userAuthenticated: boolean;
  adminAuthenticated: boolean;
}) {
  const { theme, toggleTheme } = useTheme();
  const pathname = usePathname();
  const menu = useRef<HTMLDetailsElement>(null);
  const workspace = userAuthenticated ? "/workspace" : "/signup";
  const adminPortal = adminAuthenticated ? "/admin" : "/admin/login";
  const workspaceLabel = userAuthenticated ? "Open workspace" : "Get started";
  const closeMenu = () => {
    if (menu.current) menu.current.open = false;
  };

  return (
    <header className="site-header">
      <div className="site-wrap site-nav-inner">
        <Link href="/" className="site-wordmark" aria-label="VaultBI home" onClick={closeMenu}>
          <VaultBrand size={35} />
        </Link>
        <nav aria-label="Product" className="site-desktop-links">
          {PRODUCT_LINKS.map(({ href, label }) => <Link href={href} key={href} aria-current={pathname === href ? "page" : undefined}>{label}</Link>)}
        </nav>
        <div className="site-nav-actions">
          <button type="button" className="site-icon-button" onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to dim light theme" : "Switch to Midnight theme"}>
            {theme === "dark" ? <Sun size={18} aria-hidden /> : <Moon size={18} aria-hidden />}
          </button>
          <Link href={adminPortal} className="site-sign-in">Admin portal</Link>
          {!userAuthenticated && <Link href="/login" className="site-sign-in">Sign in</Link>}
          <Link href={workspace} className="site-button site-primary site-desktop-cta">{workspaceLabel}</Link>
          <details ref={menu} className="site-mobile-menu" onKeyDown={(event) => {
            if (event.key === "Escape" && menu.current?.open) {
              closeMenu();
              menu.current?.querySelector("summary")?.focus();
            }
          }}>
            <summary className="site-icon-button"><Menu size={19} aria-hidden /><span className="sr-only">Site menu</span></summary>
            <nav aria-label="Mobile navigation" className="site-menu-panel">
              {PRODUCT_LINKS.map(({ href, label }) => (
                <Link href={href} key={href} aria-current={pathname === href ? "page" : undefined} onClick={closeMenu}>{label}</Link>
              ))}
              {!userAuthenticated && <Link href="/login" onClick={closeMenu}>Sign in</Link>}
              <Link href={adminPortal} onClick={closeMenu}>Admin portal</Link>
              <Link href={workspace} onClick={closeMenu} className="site-button site-primary">{workspaceLabel}</Link>
            </nav>
          </details>
        </div>
      </div>
    </header>
  );
}

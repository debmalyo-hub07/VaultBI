"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { motion } from "motion/react";
import {
  Activity,
  Gauge,
  Bot,
  ChevronLeft,
  ChevronRight,
  Cpu,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  ShieldCheck,
  Sun,
  Users,
  X,
} from "lucide-react";
import { logoutAdminAccount } from "@/lib/api-client";
import { useTheme } from "@/components/theme-provider";
import { VaultBrand } from "@/components/VaultBrand";
import { SessionActivity } from "@/components/auth/SessionActivity";
import { ProfileLink } from "@/components/auth/ProfileLink";

interface AdminFrameProps {
  adminUser: {
    user_id: string;
    username: string;
    display_name?: string | null;
    email: string;
  };
  children: React.ReactNode;
}

const NAV_ITEMS = [
  { href: "/admin", label: "Command Overview", icon: LayoutDashboard, exact: true },
  { href: "/admin/copilot", label: "Admin AI Copilot", icon: Bot, exact: false },
  { href: "/admin/users", label: "Users & Access", icon: Users, exact: false },
  { href: "/admin/model-studio", label: "Model Studio", icon: Cpu, exact: false },
  { href: "/admin/diagnostics", label: "Diagnostics", icon: Gauge, exact: false },
  { href: "/admin/governance", label: "Governance & OTP", icon: ShieldCheck, exact: false },
];

export function AdminFrame({ adminUser, children }: AdminFrameProps) {
  const pathname = usePathname();
  const { theme, toggleTheme } = useTheme();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const menu = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const dialog = menu.current;
    if (!mobileOpen || !dialog) return;
    const desktop = window.matchMedia("(min-width: 48rem)");
    const closeOnDesktop = () => { if (desktop.matches) setMobileOpen(false); };
    dialog.showModal();
    dialog.querySelector("button")?.focus();
    desktop.addEventListener("change", closeOnDesktop);
    return () => {
      desktop.removeEventListener("change", closeOnDesktop);
      dialog.close();
      if (!desktop.matches) trigger.current?.focus();
    };
  }, [mobileOpen]);
  const [logoutError, setLogoutError] = useState("");

  const handleLogout = async () => {
    setLogoutError("");
    try {
      await logoutAdminAccount();
      window.location.replace("/");
    } catch {
      setLogoutError("Sign-out failed. Try again.");
    }
  };

  const renderNavLinks = (isMobile = false) => (
    <nav aria-label="Administration" className="flex-1 space-y-1 p-2.5">
      {NAV_ITEMS.map((item) => {
        const active = item.exact ? pathname === item.href : pathname.startsWith(item.href);
        const Icon = item.icon;
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            aria-label={collapsed && !isMobile ? item.label : undefined}
            onClick={() => isMobile && setMobileOpen(false)}
            title={collapsed && !isMobile ? item.label : undefined}
            className={`relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-xs font-medium transition ${
              active
                ? "text-[var(--text-primary)]"
                : "text-[var(--text-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
            }`}
          >
            {active && (
              <motion.span
                layoutId={isMobile ? "admin-rail-mobile-active" : "admin-rail-active"}
                transition={{ type: "spring", stiffness: 380, damping: 32 }}
                className="absolute inset-0 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-card)] shadow-sm"
              />
            )}
            <Icon
              className={`relative z-10 h-4 w-4 shrink-0 ${
                active ? "text-[var(--accent-primary)]" : ""
              }`}
            />
            {(!collapsed || isMobile) && <span className="relative z-10 truncate">{item.label}</span>}
          </Link>
        );
      })}
    </nav>
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <SessionActivity admin />
      {/* Desktop Left Feature Rail */}
      <aside
        className={`hidden md:flex shrink-0 flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] motion-safe:transition-[width] duration-200 ${
          collapsed ? "w-16" : "w-64"
        }`}
      >
        <div className="flex h-14 items-center justify-between border-b border-[var(--border-subtle)] px-3">
          {!collapsed && (
            <Link href="/admin" aria-label="VaultBI Command Overview" className="flex items-center gap-2">
              <VaultBrand />
              <span className="text-xs text-[var(--text-muted)]">Admin</span>
            </Link>
          )}
          <button
            type="button"
            aria-expanded={!collapsed}
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand navigation rail" : "Collapse navigation rail"}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            {collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronLeft className="h-3.5 w-3.5" />}
          </button>
        </div>

        {renderNavLinks(false)}
      </aside>

      {/* Mobile Drawer */}
      <dialog ref={menu} aria-label="Admin navigation"
        onCancel={(event) => { event.preventDefault(); setMobileOpen(false); }}
        onClick={(event) => { if (event.target === event.currentTarget) setMobileOpen(false); }}
        className="fixed inset-y-0 left-0 m-0 h-dvh max-h-none w-64 bg-[var(--bg-surface)] p-0 text-[var(--text-primary)] backdrop:bg-black/50">
        <div className="flex min-h-full flex-col">
          <div className="flex h-14 items-center justify-between border-b border-[var(--border-subtle)] px-4">
            <Link
              href="/admin"
              aria-label="VaultBI Command Overview"
              onClick={() => setMobileOpen(false)}
              className="flex items-center gap-2 text-sm"
            >
              <VaultBrand />
              <span className="text-xs text-[var(--text-muted)]">Admin</span>
            </Link>
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              aria-label="Close navigation"
              className="rounded-lg p-1 text-[var(--text-muted)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          {renderNavLinks(true)}
        </div>
      </dialog>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              ref={trigger}
              aria-haspopup="dialog"
              aria-expanded={mobileOpen}
              aria-label="Open admin menu"
              className="rounded-lg p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-card)] md:hidden cursor-pointer"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
              <Activity className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
              <span className="font-medium text-[var(--text-primary)]">
                {pathname === "/admin/profile" ? "Profile" : pathname === "/admin/invitations" ? "Admin Invitations"
                  : NAV_ITEMS.find((n) => (n.exact ? pathname === n.href : pathname.startsWith(n.href)))?.label ?? "Admin Console"}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <ProfileLink name={adminUser.display_name || adminUser.username} admin />
            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle theme"
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
            >
              {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>

            <button
              type="button"
              onClick={() => void handleLogout()}
              aria-label="Sign out"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] px-2.5 text-xs text-[var(--text-secondary)] hover:border-rose-500/40 hover:text-[var(--accent-danger)] cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Sign Out</span>
            </button>
          </div>
        </header>

        {logoutError && <p role="alert" className="px-5 py-2 text-xs text-[var(--accent-danger)]">{logoutError}</p>}
        <main className="aurora-surface flex-1 overflow-y-auto">{children}</main>
      </div>
    </div>
  );
}

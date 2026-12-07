"use client";

import React from "react";
import Link from "next/link";
import { motion } from "motion/react";
import { CheckCircle2, Moon, Sun } from "lucide-react";
import { useTheme } from "@/components/theme-provider";
import { VaultBrand } from "@/components/VaultBrand";

interface AuthPortalShellProps {
  mode: "login" | "signup" | "verify";
  title: string;
  subtitle: string;
  children: React.ReactNode;
}

export function AuthPortalShell({ mode, title, subtitle, children }: AuthPortalShellProps) {
  const { theme, toggleTheme } = useTheme();

  return (
    <div className="aurora-surface min-h-dvh grid grid-cols-1 lg:grid-cols-12 text-[var(--text-primary)]">
      {/* Left Institutional Showcase */}
      <div className="relative hidden lg:flex lg:col-span-6 flex-col justify-between border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] p-10 overflow-hidden grid-backdrop">
        <div
          aria-hidden
          className="pointer-events-none absolute -top-24 -left-24 h-80 w-80 rounded-full opacity-25 blur-3xl"
          style={{ background: "radial-gradient(circle, var(--accent-primary) 0%, transparent 70%)" }}
        />

        <div className="relative flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2.5">
            <VaultBrand size={36} />
          </Link>
        </div>

        <motion.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.45 }}
          className="relative max-w-md space-y-6"
        >
          <h2 className="text-3xl font-bold tracking-tight leading-tight">
            Trusted analytics built for financial governance.
          </h2>
          <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
            Workspace sessions use HttpOnly cookies and tenant-scoped access. Each completed analysis
            includes an audit receipt.
          </p>
          <div className="space-y-3 text-sm text-[var(--text-secondary)]">
            {[
              "Deterministic integer minor-unit calculations",
              "Real-time security checks on every natural-language query",
              "Interactive Vega-Lite visualizations & exportable data grids",
            ].map((item) => (
              <div key={item} className="flex items-center gap-2.5">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--accent-success)]" />
                <span>{item}</span>
              </div>
            ))}
          </div>
        </motion.div>

        <div className="relative text-xs text-[var(--text-muted)]">
          Protected Workspace Access · Session-Scoped Isolation
        </div>
      </div>

      {/* Right Auth Card */}
      <div className="lg:col-span-6 flex flex-col justify-between p-6 sm:p-10">
        <div className="flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2 lg:hidden">
            <VaultBrand />
          </Link>
          <div className="ml-auto flex items-center gap-2">
            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle color theme"
              className="flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] cursor-pointer"
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </div>

        <div className="mx-auto w-full max-w-md py-8">
          {mode !== "verify" && (
            <div className="mb-6 grid grid-cols-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1 text-sm">
              {[
                { key: "login", label: "Sign In", href: "/login" },
                { key: "signup", label: "Create Account", href: "/signup" },
              ].map((tab) => {
                const active = mode === tab.key;
                return (
                  <Link
                    key={tab.key}
                    href={tab.href}
                    aria-current={active ? "page" : undefined}
                    className={`relative rounded-lg py-2 text-center font-medium transition ${
                      active ? "text-[var(--text-primary)]" : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {active && (
                      <motion.span
                        layoutId="auth-mode-pill"
                        transition={{ type: "spring", stiffness: 420, damping: 32 }}
                        className="absolute inset-0 rounded-lg bg-[var(--bg-card)] border border-[var(--border-strong)] shadow-xs"
                      />
                    )}
                    <span className="relative z-10">{tab.label}</span>
                  </Link>
                );
              })}
            </div>
          )}

          <motion.div
            key={mode}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.25 }}
            className="surface-light rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-6 sm:p-7 shadow-xl"
          >
            <div className="mb-5">
              <h1 className="text-xl font-bold tracking-tight">{title}</h1>
              <p className="mt-1 text-sm text-[var(--text-muted)]">{subtitle}</p>
            </div>
            {children}
          </motion.div>
        </div>

        <div className="text-center text-xs text-[var(--text-muted)]">
          <Link href="/" className="hover:text-[var(--text-primary)]">
            &larr; Back to Product Overview
          </Link>
        </div>
      </div>
    </div>
  );
}

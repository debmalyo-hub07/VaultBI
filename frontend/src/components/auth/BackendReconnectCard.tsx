"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";

const retryDelays = [1500, 2500, 4000, 6000, 8000, 8000];

interface BackendReconnectCardProps {
  portalLabel: string;
  portal?: "user" | "admin";
  homeHref?: string;
  recoveryHref?: string;
}

export function BackendReconnectCard({ portalLabel, portal = "user", homeHref = "/", recoveryHref }: BackendReconnectCardProps) {
  const router = useRouter();
  const [checking, setChecking] = useState(false);
  const [autoRetrying, setAutoRetrying] = useState(true);
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    const endpoint = portal === "admin" ? "/api/admin/session" : "/api/session";
    let active = true;
    let attempt = 0;
    let timer: number;
    let pending: AbortController | undefined;

    async function checkConnection() {
      pending = new AbortController();
      const deadline = window.setTimeout(() => pending?.abort(), 4000);
      setChecking(true);
      let available = false;
      try {
        const response = await fetch(endpoint, { cache: "no-store", signal: pending.signal });
        if (response.ok || response.status === 401) {
          const session = await response.json();
          available = typeof session.authenticated === "boolean" && !session.backend_unavailable;
        }
      } catch {
        // Wait for the next attempt after a connection failure or timeout.
      } finally {
        window.clearTimeout(deadline);
        if (active) setChecking(false);
      }

      if (!active) return;
      if (available && recoveryHref) {
        window.location.replace(recoveryHref);
        return;
      }
      if (available) router.refresh();
      if (attempt < retryDelays.length) timer = window.setTimeout(checkConnection, retryDelays[attempt++]);
      else setAutoRetrying(false);
    }

    if (retryCount === 0) timer = window.setTimeout(checkConnection, retryDelays[attempt++]);
    else void checkConnection();
    return () => {
      active = false;
      window.clearTimeout(timer);
      pending?.abort();
    };
  }, [portal, recoveryHref, retryCount, router]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg-canvas)] px-4 text-[var(--text-primary)]">
      <div className="w-full max-w-md space-y-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-6 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-500/15 text-[var(--accent-warn)]">
            <RefreshCw className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-base font-bold tracking-tight">Reconnecting {portalLabel}</h1>
            <p role="status" className="text-xs text-[var(--text-muted)]">
              {autoRetrying ? "Waiting for VaultBI to respond and check your session. We’ll retry automatically."
                : "VaultBI is still unavailable. Select Retry connection to check again."}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2.5 pt-1">
          <button
            type="button"
            onClick={() => { setAutoRetrying(true); setRetryCount((count) => count + 1); }}
            disabled={checking}
            className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] px-4 py-2.5 text-xs font-semibold text-[var(--accent-primary-fg)] transition hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${checking ? "motion-safe:animate-spin" : ""}`} aria-hidden="true" />
            <span>{checking ? "Checking connection…" : "Retry connection"}</span>
          </button>
          {portal === "user" && <Link
            href={homeHref}
            className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-2.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            Home
          </Link>}
        </div>
      </div>
    </div>
  );
}

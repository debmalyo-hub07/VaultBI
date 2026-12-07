"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { RefreshCw, ServerCrash } from "lucide-react";

interface BackendReconnectCardProps {
  portalLabel: string;
  homeHref?: string;
}

export function BackendReconnectCard({ portalLabel, homeHref = "/" }: BackendReconnectCardProps) {
  const router = useRouter();
  const [retrying, setRetrying] = useState(false);

  const handleRetry = () => {
    setRetrying(true);
    router.refresh();
    window.setTimeout(() => setRetrying(false), 1200);
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--bg-canvas)] px-4 text-[var(--text-primary)]">
      <div className="w-full max-w-md space-y-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-6 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-500/15 text-[var(--accent-warn)]">
            <ServerCrash className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-bold tracking-tight">Reconnecting {portalLabel}</h1>
            <p className="text-xs text-[var(--text-muted)]">
              VaultBI couldn’t reach the backend to check your session. Retry in a moment.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2.5 pt-1">
          <button
            type="button"
            onClick={handleRetry}
            disabled={retrying}
            className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] px-4 py-2.5 text-xs font-semibold text-[var(--accent-primary-fg)] transition hover:bg-[var(--accent-primary-hover)] disabled:opacity-60 cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${retrying ? "motion-safe:animate-spin" : ""}`} />
            <span>{retrying ? "Reconnecting..." : "Retry Connection"}</span>
          </button>
          <Link
            href={homeHref}
            className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-2.5 text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
          >
            Home
          </Link>
        </div>
      </div>
    </div>
  );
}

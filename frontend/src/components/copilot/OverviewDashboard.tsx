"use client";

import { useState } from "react";
import { motion } from "motion/react";
import { ArrowUpRight, Sparkles } from "lucide-react";
import type { OverviewResponse } from "@/lib/types";
import { DataResultsTable } from "./DataResultsTable";
import { KpiBentoGrid } from "./KpiBentoGrid";
import { VegaChartCard } from "./VegaChartCard";

interface OverviewDashboardProps {
  overview: OverviewResponse | null;
  loading: boolean;
  onRetry: () => void;
  onRunPrompt: (prompt: string) => void;
}

export function OverviewDashboard({ overview, loading, onRetry, onRunPrompt }: OverviewDashboardProps) {
  const [tableVisible, setTableVisible] = useState(false);
  if (loading) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading financial overview">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-24 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] motion-safe:animate-pulse"
            />
          ))}
        </div>
        <div className="h-64 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] motion-safe:animate-pulse" />
      </div>
    );
  }

  if (!overview) return (
    <section className="surface-light rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-5">
      <h1 className="text-lg font-semibold">Financial overview unavailable</h1>
      <button type="button" onClick={onRetry} className="press-feedback mt-3 rounded-lg border border-[var(--border-strong)] px-3 py-1.5 text-sm">Retry overview</button>
    </section>
  );

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="space-y-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Financial overview</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Today and the preceding 29 calendar days
          </p>
        </div>
        <span className="font-mono text-xs text-[var(--text-muted)]">
          Snapshot in {overview.db_execution_ms} ms
        </span>
      </div>

      <KpiBentoGrid cards={overview.kpi_cards} />

      {overview.vega_lite_spec && (
        <button type="button" aria-pressed={tableVisible} onClick={() => setTableVisible((current) => !current)}
          className="press-feedback rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)] px-3 py-1.5 text-xs font-medium">
          Table view
        </button>
      )}
      {overview.vega_lite_spec && !tableVisible ? (
        <VegaChartCard spec={overview.vega_lite_spec} />
      ) : (
        <DataResultsTable columns={overview.columns} rows={overview.rows} />
      )}

      {overview.starter_prompts.length > 0 && (
        <div className="space-y-2.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
            <Sparkles className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
            <span>Recommended Analyses</span>
          </div>
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
            {overview.starter_prompts.map((prompt, idx) => (
              <motion.button
                key={prompt}
                type="button"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.2, delay: idx * 0.04 }}
                whileHover={{ y: -2 }}
                onClick={() => onRunPrompt(prompt)}
                className="group flex items-start justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 text-left text-xs font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent-primary)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                <span className="leading-relaxed">{prompt}</span>
                <ArrowUpRight className="h-4 w-4 shrink-0 text-[var(--text-muted)] transition group-hover:text-[var(--accent-primary)]" />
              </motion.button>
            ))}
          </div>
        </div>
      )}
    </motion.div>
  );
}

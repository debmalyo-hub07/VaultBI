"use client";

import { useMemo, useState } from "react";
import { PencilLine, Sparkles } from "lucide-react";
import type { OverviewResponse } from "@/lib/types";
import { DataResultsTable } from "./DataResultsTable";
import { KpiBentoGrid } from "./KpiBentoGrid";
import { VegaChartCard } from "./VegaChartCard";
import { settlementChart, settlementDays } from "./finance-settlements";

interface OverviewDashboardProps {
  overview: OverviewResponse | null;
  loading: boolean;
  onRetry: () => void;
  onSelectPrompt: (prompt: string) => void;
}

export function OverviewDashboard({ overview, loading, onRetry, onSelectPrompt }: OverviewDashboardProps) {
  const [tableVisible, setTableVisible] = useState(false);
  const [pickedCurrency, setPickedCurrency] = useState("");
  const [pickedTier, setPickedTier] = useState("");
  const preview = useMemo(() => {
    if (!overview?.columns.includes("gpv_minor") || !overview.columns.includes("kpi_date")) return null;
    const rows = overview.rows;
    const currencies = [...new Set(rows.map(({ currency }) => String(currency ?? "")).filter(Boolean))].sort();
    const currency = currencies.includes(pickedCurrency) ? pickedCurrency
      : currencies.includes("USD") ? "USD" : currencies[0] ?? "";
    const currencyRows = rows.filter((row) => row.currency === currency);
    const cohort = (row: Record<string, unknown>) => String(row.merchant_tier ?? "").trim() || "Unspecified";
    const tiers = overview.columns.includes("merchant_tier")
      ? [...new Set(currencyRows.map(cohort))].sort() : [];
    const tier = tiers.includes(pickedTier) ? pickedTier : tiers[0];
    const selectedRows = tier ? currencyRows.filter((row) => cohort(row) === tier) : currencyRows;
    const days = settlementDays(selectedRows, currency);
    if (!days.length) return null;
    return { chart: settlementChart(days, currency), currencies, currency, tiers, tier, dateCount: days.length };
  }, [overview, pickedCurrency, pickedTier]);
  const chart = preview?.chart ?? overview?.vega_lite_spec;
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
    <div className="space-y-5 motion-result">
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

      {chart && (
        <section aria-label="Payment volume preview" className="overview-chart-toolbar">
          {preview && (
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h2 className="mr-1 text-sm font-semibold">Daily settled volume</h2>
              <select value={preview.currency} aria-label="Preview currency" onChange={(event) => setPickedCurrency(event.target.value)}>
                {preview.currencies.map((currency) => <option key={currency}>{currency}</option>)}
              </select>
              {preview.tiers.length > 0 && (
                <select value={preview.tier} aria-label="Merchant tier" onChange={(event) => setPickedTier(event.target.value)}>
                  {preview.tiers.map((tier) => <option key={tier}>{tier}</option>)}
                </select>
              )}
              <p className="text-xs text-[var(--text-muted)]">{tableVisible ? "Table shows all preview rows."
                : `${preview.dateCount} ${preview.dateCount === 1 ? "day" : "days"} in preview`}</p>
            </div>
          )}
        <button type="button" onClick={() => setTableVisible((current) => !current)}
          className="press-feedback rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)] px-3 py-1.5 text-xs font-medium">
          {tableVisible ? "Chart view" : "Table view"}
        </button>
        </section>
      )}
      {chart && !tableVisible ? (
        <VegaChartCard spec={chart} />
      ) : (
        <DataResultsTable columns={overview.columns} rows={overview.rows} />
      )}

      {overview.starter_prompts.length > 0 && (
        <div className="space-y-2.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
            <Sparkles className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
            <span>Suggested questions</span>
          </div>
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
            {overview.starter_prompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => onSelectPrompt(prompt)}
                className="prompt-choice group flex items-start justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 text-left text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <span className="leading-relaxed">{prompt}</span>
                <PencilLine className="h-4 w-4 shrink-0 text-[var(--accent-primary)]" aria-hidden />
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

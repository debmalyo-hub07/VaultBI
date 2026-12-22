"use client";

import { useMemo, useState } from "react";
import { ArrowUpRight, CalendarDays, ChartNoAxesCombined, RefreshCw, Table2 } from "lucide-react";
import type { OverviewResponse } from "@/lib/types";
import { DataResultsTable } from "./DataResultsTable";
import { VegaChartCard } from "./VegaChartCard";
import { settlementChart, settlementColumns, settlementDays, settlementSorting, settlementTableRows } from "./finance-settlements";

interface ExecutiveDashboardProps {
  overview: OverviewResponse | null;
  loading: boolean;
  refreshFailed: boolean;
  onRefresh: () => void;
  onOpenCopilot: () => void;
}

const dateFormat = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeZone: "UTC" });
const cohort = (row: Record<string, unknown>) => String(row.merchant_tier ?? "").trim() || "Unspecified";

export function ExecutiveDashboard({ overview, loading, refreshFailed, onRefresh, onOpenCopilot }: ExecutiveDashboardProps) {
  const [pickedCurrency, setPickedCurrency] = useState("");
  const [pickedTier, setPickedTier] = useState("");
  const [view, setView] = useState<"chart" | "table">("chart");
  const preview = useMemo(() => {
    const rows = overview?.rows ?? [];
    const currencies = [...new Set(rows.map(({ currency }) => String(currency ?? "")).filter(Boolean))].sort();
    const currency = currencies.includes(pickedCurrency) ? pickedCurrency : currencies.includes("USD") ? "USD" : currencies[0] ?? "";
    const currencyRows = rows.filter((row) => row.currency === currency);
    const tiers = overview?.columns.includes("merchant_tier") ? [...new Set(currencyRows.map(cohort))].sort() : [];
    const tier = tiers.includes(pickedTier) ? pickedTier : tiers[0];
    const days = settlementDays(tier !== undefined ? currencyRows.filter((row) => cohort(row) === tier) : currencyRows, currency);
    const dates = [...new Set(days.map((day) => day.date))].sort().map((date) => new Date(date));
    const start = dates[0];
    const end = dates.at(-1);
    const dateRange = start && end && Number.isFinite(+start) && Number.isFinite(+end)
      ? dateFormat.formatRange(start, end) : null;
    return { currencies, currency, tiers, tier, days, dateRange, chart: settlementChart(days, currency), table: settlementTableRows(days, currency) };
  }, [overview, pickedCurrency, pickedTier]);

  const currencyTotals = Object.entries(overview?.currency_totals ?? {}).filter(([, amounts]) => amounts.gpv_major !== undefined);
  const transactions = overview?.kpi_cards.find(({ label }) => label === "Settled Txns")?.value;

  return (
    <section className="finance-dashboard" aria-labelledby="executive-overview-title">
      <header className="finance-heading">
        <div>
          <p className="finance-period"><CalendarDays size={15} aria-hidden /> Today and the preceding 29 calendar days</p>
          <h1 id="executive-overview-title">Executive overview</h1>
          <p>Review settled payments across eligible merchant cohorts.</p>
        </div>
        <div className="finance-heading-actions">
          <button className="finance-control press-feedback" type="button" onClick={onRefresh} disabled={loading}>
            <RefreshCw size={16} aria-hidden /> {loading ? "Refreshing" : "Refresh"}
          </button>
          <button className="finance-control finance-primary press-feedback" type="button" onClick={onOpenCopilot}>
            Ask Copilot <ArrowUpRight size={17} aria-hidden />
          </button>
        </div>
      </header>

      <p className="finance-snapshot" role="status">
        {refreshFailed ? (overview ? "Refresh failed. Showing the last loaded report." : "Executive report unavailable.")
          : loading ? "Loading executive report…" : "30-day totals across eligible cohorts"}
      </p>

      {overview && overview.rows.length > 0 ? (
        <>
          <div className="grid gap-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]" aria-label="30-day executive totals">
            <article className="finance-card finance-lead-metric">
              <h2 className="font-semibold">Settled gross volume by currency</h2>
              <dl className="mt-2 flex flex-wrap gap-x-8 gap-y-2">
                {currencyTotals.map(([code, amounts]) => (
                  <div key={code}><dt className="finance-panel-note">{code}</dt><dd className="finance-metric-value">{amounts.gpv_major}</dd></div>
                ))}
              </dl>
            </article>
            <article className="finance-card">
              <h2 className="font-semibold">Settled transactions</h2>
              <p className="finance-metric-value mt-2">{transactions ?? "—"}</p>
            </article>
          </div>

          <section className="finance-card mt-3" aria-labelledby="executive-trend-title">
            <header className="finance-panel-heading flex-wrap">
              <div>
                <h2 id="executive-trend-title">Daily settled volume</h2>
                <p>{preview.dateRange ? `Preview · ${preview.dateRange}` : "Select a currency and merchant tier to explore the available days."}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <select className="finance-control finance-currency-select" aria-label="Preview currency" value={preview.currency} onChange={(event) => setPickedCurrency(event.target.value)}>
                  {preview.currencies.map((currency) => <option key={currency}>{currency}</option>)}
                </select>
                {preview.tiers.length > 0 && (
                  <select className="finance-control" aria-label="Merchant tier" value={preview.tier} onChange={(event) => setPickedTier(event.target.value)}>
                    {preview.tiers.map((tier) => <option key={tier} value={tier}>{tier === "smb" ? "SMB" : tier.charAt(0).toUpperCase() + tier.slice(1)}</option>)}
                  </select>
                )}
              </div>
            </header>
            {preview.days.length > 0 ? (
              <>
                <div className="finance-trend-toolbar">
                  <div className="finance-view-toggle" role="group" aria-label="Executive report view">
                    <button type="button" aria-pressed={view === "chart"} onClick={() => setView("chart")}><ChartNoAxesCombined size={15} aria-hidden /> Chart</button>
                    <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}><Table2 size={15} aria-hidden /> Table</button>
                  </div>
                  <span>{preview.currency} · {preview.days.length} {preview.days.length === 1 ? "day" : "days"}</span>
                </div>
                {view === "chart" ? <VegaChartCard spec={preview.chart} /> : (
                  <DataResultsTable key={`${preview.currency}:${preview.tier ?? ""}`} columns={settlementColumns} rows={preview.table} columnSorting={settlementSorting} showSearch={false} />
                )}
              </>
            ) : <p className="finance-panel-note">No settlement days are available for this selection.</p>}
          </section>
        </>
      ) : overview && <p className="finance-panel-note">There are no eligible settlement cohorts for this period.</p>}
    </section>
  );
}

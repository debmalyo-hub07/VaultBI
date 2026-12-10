"use client";

import { useMemo, useState } from "react";
import { ArrowRight, ArrowUpRight, CalendarDays, ChartNoAxesCombined, CircleDollarSign, Layers3, RefreshCw, Table2 } from "lucide-react";
import type { SortingFn } from "@tanstack/react-table";
import type { OverviewResponse } from "@/lib/types";
import { DataResultsTable } from "./DataResultsTable";
import { VegaChartCard } from "./VegaChartCard";
import { settlementChart, settlementDays } from "./finance-settlements";

interface FinanceDashboardProps {
  overview: OverviewResponse | null;
  loading: boolean;
  lastLoaded: Date | null;
  refreshFailed: boolean;
  onRefresh: () => void;
  onOpenCopilot: () => void;
}

const settlementColumns = ["settlement_date", "settled_transactions", "settled_gross_volume", "currency"];
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
const compareSettlements: SortingFn<Record<string, unknown>> = (left, right, column) => {
  const key = column === "settled_gross_volume" ? "minorUnits" : column;
  const integer = (value: unknown) => /^-?\d+$/.test(String(value)) ? BigInt(String(value)) : null;
  const a = integer(left.original[key]);
  const b = integer(right.original[key]);
  if (a === null) return b === null ? 0 : 1;
  if (b === null) return -1;
  return a < b ? -1 : a > b ? 1 : 0;
};
const settlementSorting = {
  settled_gross_volume: compareSettlements,
  settled_transactions: compareSettlements,
};

export function FinanceDashboard({
  overview, loading, lastLoaded, refreshFailed, onRefresh, onOpenCopilot,
}: FinanceDashboardProps) {
  const [pickedCurrency, setPickedCurrency] = useState("");
  const [view, setView] = useState<"chart" | "table">("chart");
  const currencies = useMemo(() => Object.entries(overview?.currency_totals ?? {})
    .filter(([code, totals]) => /^[A-Z]{3}$/.test(code) && typeof totals.gpv_major === "string")
    .sort(([left], [right]) => left.localeCompare(right)), [overview]);
  const currency = currencies.some(([code]) => code === pickedCurrency)
    ? pickedCurrency : currencies.find(([code]) => code === "USD")?.[0] ?? currencies[0]?.[0] ?? "";
  const days = useMemo(() => settlementDays(overview?.rows ?? [], currency), [overview, currency]);
  const chart = useMemo(() => settlementChart(days, currency), [days, currency]);
  const table = useMemo(() => days.map((row) => ({
    settlement_date: row.date,
    settled_transactions: row.settledCount,
    settled_gross_volume: row.amount,
    minorUnits: row.minorUnits,
    currency,
  })), [days, currency]);
  const total = overview?.kpi_cards.find(({ label }) => label === "Gross Amount Usd")?.value;
  const transactions = overview?.kpi_cards.find(({ label }) => label === "Settled Txns")?.value;
  const rowCount = overview?.kpi_cards.find(({ label }) => label === "Rows Returned")?.value;

  return (
    <section className="finance-dashboard" aria-labelledby="finance-overview-title">
      <header className="finance-heading">
        <div>
          <p className="finance-period"><CalendarDays size={15} aria-hidden /> Today and the preceding 29 calendar days</p>
          <h1 id="finance-overview-title">Settlement overview</h1>
          <p>Review settled payments by currency or investigate a result in Copilot.</p>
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

      <div className="finance-snapshot" role="status">
        <span className={`finance-status-dot${refreshFailed ? " finance-status-warning" : ""}`} aria-hidden />
        {loading ? (overview ? "Refreshing settlement snapshot…" : "Loading settlement data…")
          : refreshFailed ? (overview ? "Refresh failed. Showing the last loaded snapshot." : "Settlement data unavailable.")
          : lastLoaded ? "Snapshot loaded" : "Settlement snapshot"}
        {lastLoaded && <time dateTime={lastLoaded.toISOString()} title={lastLoaded.toLocaleString()}>{timeFormat.format(lastLoaded)}</time>}
      </div>

      {overview && overview.rows.length > 0 ? (
        <>
          <div className="finance-metrics" aria-label="30-day settlement totals">
            <article className="finance-card finance-lead-metric">
              <span className="finance-metric-icon"><CircleDollarSign size={18} aria-hidden /></span>
              <h2>Settled gross volume</h2>
              <p className="finance-metric-value">{total ?? "—"}</p>
              <p className="finance-metric-note">USD equivalent where a rate is available</p>
            </article>
            <article className="finance-card">
              <span className="finance-metric-icon"><Layers3 size={18} aria-hidden /></span>
              <h2>Settled transactions</h2>
              <p className="finance-metric-value">{transactions ?? "—"}</p>
              <p className="finance-metric-note">Sales and captures</p>
            </article>
            <article className="finance-card">
              <span className="finance-metric-icon"><ChartNoAxesCombined size={18} aria-hidden /></span>
              <h2>Currencies</h2>
              <p className="finance-metric-value">{currencies.length}</p>
              <p className="finance-metric-note">Original currencies</p>
            </article>
          </div>

          <div className="finance-detail-grid">
            <section className="finance-card finance-trend" aria-labelledby="finance-trend-title">
              <header className="finance-panel-heading">
                <div>
                  <h2 id="finance-trend-title">Daily settled volume</h2>
                  <p>Recent detail · {overview.rows.length}{rowCount ? ` of ${rowCount}` : ""} date-and-currency rows</p>
                </div>
                {currencies.length > 0 && (
                  <select className="finance-control finance-currency-select" aria-label="Trend currency"
                    value={currency} onChange={(event) => setPickedCurrency(event.target.value)}>
                    {currencies.map(([code]) => <option key={code}>{code}</option>)}
                  </select>
                )}
              </header>
              {days.length ? (
                <>
                  <div className="finance-trend-toolbar">
                    <div className="finance-view-toggle" role="group" aria-label="Settlement detail view">
                      <button type="button" aria-pressed={view === "chart"} onClick={() => setView("chart")}><ChartNoAxesCombined size={15} aria-hidden /> Chart</button>
                      <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}><Table2 size={15} aria-hidden /> Table</button>
                    </div>
                    <span>{currency} · {days.length} {days.length === 1 ? "day" : "days"} in preview</span>
                  </div>
                  {view === "chart" ? <VegaChartCard spec={chart} /> : (
                    <DataResultsTable key={currency} columns={settlementColumns} rows={table} columnSorting={settlementSorting} />
                  )}
                </>
              ) : (
                <p className="finance-panel-note">{currency
                  ? `No ${currency} rows appear in this preview. The full-period total is shown in the currency list.`
                  : "Currency detail is unavailable for this snapshot."}</p>
              )}
            </section>

            <section className="finance-card finance-currencies" aria-labelledby="finance-currency-title">
              <header className="finance-panel-heading">
                <div>
                  <h2 id="finance-currency-title">Volume by currency</h2>
                  <p>Full 30-day totals</p>
                </div>
              </header>
              {currencies.length ? (
                <ul>
                  {currencies.map(([code, amounts]) => (
                    <li key={code}>
                      <button type="button" aria-pressed={code === currency} onClick={() => setPickedCurrency(code)}>
                        <span className="finance-currency-code">{code}</span>
                        <span className="finance-currency-amount">{amounts.gpv_major}</span>
                        <ArrowRight size={15} aria-hidden />
                      </button>
                    </li>
                  ))}
                </ul>
              ) : <p className="finance-panel-note">No currency totals are available.</p>}
              <p className="finance-currency-note">Select a currency to change the daily chart and table.</p>
            </section>
          </div>
        </>
      ) : (
        <div className="finance-card finance-empty">
          <span className="finance-metric-icon"><ChartNoAxesCombined size={19} aria-hidden /></span>
          <h2>{overview ? "No settlement rows" : loading ? "Loading overview" : "Unable to load the overview"}</h2>
          <p>{overview ? "No date-and-currency rows were returned for this reporting window."
            : loading ? "Fetching the current settlement snapshot."
            : "Use Refresh to try again, or open a saved analysis from Conversations."}</p>
        </div>
      )}
    </section>
  );
}

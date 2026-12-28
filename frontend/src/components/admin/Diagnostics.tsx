"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Database, RefreshCw, TriangleAlert } from "lucide-react";
import { ApiClientError, fetchOperationalMetrics } from "@/lib/api-client";
import { advisories, isSnapshot, services, type Series, type Snapshot } from "@/lib/operational-metrics";

const panel = "min-w-0 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-5";
const muted = "text-sm text-[var(--text-muted)]";
const control = "rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-2 text-sm";
const percent = (n: number | null) => n === null ? "—" : new Intl.NumberFormat(undefined, {
  style: "percent", maximumSignificantDigits: 3,
}).format(n);
const ms = (n: number | null) => n === null ? "—" : n.toLocaleString() + " ms";
function duration(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  if (!minutes) return Math.floor(seconds) + "s";
  if (minutes < 60) return minutes + "m";
  return Math.floor(minutes / 60) + "h " + minutes % 60 + "m";
}

function useDiagnostics() {
  const [view, setView] = useState<{ data: Snapshot; time: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [interval, setIntervalSeconds] = useState(0);
  const current = useRef<AbortController | null>(null);
  const refresh = useCallback(async () => {
    if (current.current || document.hidden) return;
    const controller = new AbortController();
    current.current = controller;
    setBusy(true);
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const data = await fetchOperationalMetrics(controller.signal);
      if (current.current !== controller) return;
      if (controller.signal.aborted || !isSnapshot(data)) throw new Error();
      setView({ data, time: new Date().toLocaleTimeString() });
      setError("");
    } catch (err) {
      if (current.current !== controller) return;
      setView(null);
      const status = err instanceof ApiClientError ? err.status : 0;
      if ([401, 403, 429].includes(status)) setIntervalSeconds(0);
      setError(status === 401 ? "Session expired. Sign in again." :
        status === 403 ? "Diagnostics require administrator access to the default workspace." :
        status === 429 ? "Refresh paused. Try again later." :
        "Snapshot unavailable. Check the service and retry.");
    } finally {
      window.clearTimeout(timeout);
      if (current.current === controller) {
        current.current = null;
        setBusy(false);
      }
    }
  }, []);

  useEffect(() => {
    const firstVisible = () => {
      if (document.hidden) return;
      document.removeEventListener("visibilitychange", firstVisible);
      void refresh();
    };
    document.addEventListener("visibilitychange", firstVisible);
    firstVisible();
    return () => {
      document.removeEventListener("visibilitychange", firstVisible);
      current.current?.abort();
      current.current = null;
    };
  }, [refresh]);

  useEffect(() => {
    if (!interval) return;
    const timer = window.setInterval(refresh, interval * 1000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [refresh, interval]);
  return { view, error, busy, interval, setIntervalSeconds, refresh };
}

function Breakdown({ series }: { series: Series }) {
  return <>
    <dl className="mt-4 grid grid-cols-2 gap-3 text-sm tabular-nums">
      {Object.entries({
        Attempts: series.total, Successful: series.counts.success,
        Failures: series.counts.failure, Timeouts: series.counts.timeout,
        Rejected: series.counts.rejected, "Rate limited": series.counts.rate_limited,
        Cancelled: series.counts.cancelled, P95: ms(series.latency_ms.p95),
      }).map(([label, value]) => <div key={label}>
        <dt className={muted}>{label}</dt><dd className="font-semibold">{value.toLocaleString()}</dd>
      </div>)}
    </dl>
    <p className={muted + " mt-4 border-t border-[var(--border-subtle)] pt-3"}>
      {series.last_outcome ? "Last " + series.last_outcome.replace("_", " ") + " · " +
        duration(series.last_observation_age_s!) + " before snapshot" : "No observations"}
    </p>
  </>;
}

function Report({ data }: { data: Snapshot }) {
  const { api, pool, database_checkout: checkout } = data;
  const warnings = advisories(data);
  return <>
    <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {Object.entries({
        "Worker uptime": duration(data.uptime_s), "API requests": data.api.total.toLocaleString(),
        "Failure rate": percent(api.rates.failure), "API timeouts": api.counts.timeout,
      }).map(([label, value]) => <div key={label} className={panel}>
        <dt className={muted}>{label}</dt>
        <dd className="mt-2 text-2xl font-semibold tabular-nums">{value}</dd>
      </div>)}
    </dl>
    {!!warnings.length && <section className={panel + " text-[var(--accent-warn)]"}>
      <h2 className="flex items-center gap-2 font-semibold"><TriangleAlert size={18}/>Review these signals</h2>
      <ul className="mt-2 list-disc pl-5 text-sm">{warnings.map(message => <li key={message}>{message}</li>)}</ul>
    </section>}
    <div className="grid gap-4 xl:grid-cols-2">
      <section className={panel}>
        <h2 className="flex items-center gap-2 font-semibold"><Activity size={18}/>API latency</h2>
        <p className={muted + " mt-1"}>{api.samples ? api.samples.toLocaleString() + (api.samples === 1 ? " recent request" : " recent requests") : "No observations"}</p>
        <dl className="my-5 space-y-4">
          {(["p50", "p95", "p99"] as const).map(key => <div key={key} className="flex items-center gap-3 text-sm">
            <dt>{key.toUpperCase()}</dt>
            <dd className="flex flex-1 items-center gap-3 tabular-nums">
              <div aria-hidden="true" className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--border-subtle)]">
                <div className="h-full rounded-full bg-[var(--accent-primary)]"
                  style={{ width: 100 * (api.latency_ms[key] ?? 0) / (api.latency_ms.p99 || 1) + "%" }}/>
              </div>
              <span className="min-w-24 text-right">{ms(api.latency_ms[key])}</span>
            </dd>
          </div>)}
        </dl>
        <p className={muted}>Streaming and background work count toward latency. The failure rate includes timeouts.</p>
      </section>
      <section className={panel}>
        <h2 className="flex items-center gap-2 font-semibold"><Database size={18}/>Database pool</h2>
        {pool ? <>
          <p className="mt-4 text-2xl font-semibold">{percent(pool.utilization)} <span className={muted}>of maximum capacity</span></p>
          <div role="meter" aria-label="Pool utilization" aria-valuenow={pool.utilization * 100}
            aria-valuetext={percent(pool.utilization)} aria-valuemin={0} aria-valuemax={100}
            className="my-3 h-2 overflow-hidden rounded-full bg-[var(--border-subtle)]">
            <div className="h-full" style={{
              width: pool.utilization * 100 + "%",
              backgroundColor: pool.utilization >= 0.9 || pool.waiting ? "var(--accent-warn)" : "var(--accent-primary)",
            }}/>
          </div>
          <p className={muted}>{pool.unavailable} unavailable · {pool.available} free · {pool.waiting} waiting</p>
          <p className={muted}>{pool.size} connections · {pool.capacity} maximum</p>
        </> : <p className={muted + " mt-3"}>Pool unavailable</p>}
        <p className="mt-4 text-sm">Checkout P95 · {ms(checkout.latency_ms.p95)} · {checkout.counts.timeout} {checkout.counts.timeout === 1 ? "timeout" : "timeouts"}</p>
      </section>
    </div>
    <section>
      <h2 className="text-lg font-semibold">Provider activity</h2>
      <p className={muted}>Groq success measures HTTP completion. Email success confirms submission only. Each outcome is counted once.</p>
      <div className="mt-3 grid gap-4 lg:grid-cols-3">
        {(["groq", "brevo", "gmail"] as const).map(key => <section key={key} className={panel}>
          <h3 className="font-semibold text-[var(--accent-info)]">{services[key]}</h3>
          <Breakdown series={data[key]}/>
        </section>)}
      </div>
    </section>
    <p className={muted}>Totals reset on worker restart. Percentiles use up to {data.window.toLocaleString()} recent observations per service.
      A dash means no measurement. Refreshes may reach different workers.</p>
  </>;
}

export function Diagnostics() {
  const { view, busy, error, interval, setIntervalSeconds, refresh } = useDiagnostics();
  return <div className="mx-auto max-w-7xl space-y-5 p-4 text-[var(--text-primary)] sm:p-7">
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-bold">Operational diagnostics</h1>
        <p className={muted + " mt-1"}>One API worker · All workspaces</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <select className={control} aria-label="Automatic refresh" value={interval}
          onChange={event => setIntervalSeconds(Number(event.target.value))}>
          <option value={0}>Manual</option>
          {[15, 30, 60].map(n => <option key={n} value={n}>Every {n}s</option>)}
        </select>
        <button type="button" disabled={busy} onClick={refresh}
          className={control + " flex items-center gap-2 disabled:opacity-60"}>
          <RefreshCw size={16} className={busy ? "motion-safe:animate-spin" : ""}/>Refresh
        </button>
      </div>
    </header>
    <p role="status" className={muted}>{busy ? "Updating snapshot…" : view ? "Updated at " + view.time : ""}</p>
    {error && <p role="alert" className={panel + " text-[var(--accent-danger)]"}>{error}</p>}
    {view && <Report data={view.data}/>}
  </div>;
}

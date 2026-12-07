"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowDown, ArrowRight, CheckCircle2, ReceiptText } from "lucide-react";

const SAMPLES = [
  {
    id: "weekly",
    question: "How much settled each full week in November?",
    date: "Nov 2–29, 2026",
    rows: [
      { week: "Nov 2–8", minor: 10942050 },
      { week: "Nov 9–15", minor: 11880025 },
      { week: "Nov 16–22", minor: 12434000 },
      { week: "Nov 23–29", minor: 13421050 },
    ],
  },
  {
    id: "latest",
    question: "Show the latest settled week.",
    date: "Nov 23–29, 2026",
    rows: [{ week: "Nov 23–29", minor: 13421050 }],
  },
] as const;

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export function HeroSection() {
  const [sampleIndex, setSampleIndex] = useState(0);
  const sample = SAMPLES[sampleIndex];
  const total = money.format(sample.rows.reduce<number>((sum, row) => sum + row.minor, 0) / 100);

  return (
    <section className="site-hero">
      <div className="site-atmosphere" aria-hidden>
        <span className="site-orbit site-orbit-one" /><span className="site-orbit site-orbit-two" />
        <span className="site-orbit site-orbit-three" /><span className="site-nodes" />
      </div>
      <div className="site-wrap site-hero-grid">
        <div className="site-hero-copy">
          <h1 className="site-display">
            Payment intelligence <em>you can trace.</em>
          </h1>
          <p>
            Ask about settlements, approvals, and risk in plain English. Follow each result back to its data source and execution receipt.
          </p>
          <div className="site-hero-actions">
            <Link href="/features" className="site-button site-primary">Explore features <ArrowRight size={17} aria-hidden /></Link>
            <a href="#sample-analysis" className="site-button site-secondary">Try the sample <ArrowDown size={16} aria-hidden /></a>
          </div>
        </div>

        <section id="sample-analysis" aria-labelledby="sample-copilot-title" className="site-showcase surface-light">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-2.5">
            <div>
              <p className="site-sample-label">Synthetic sample</p>
              <h2 id="sample-copilot-title" className="mt-0.5 text-base font-semibold">Settlement explorer</h2>
            </div>
            <div role="group" aria-label="Sample analyses" className="inline-flex flex-wrap gap-1 text-xs">
              {["Weekly trend", "Latest week"].map((label, index) => (
                <button
                  key={label}
                  type="button"
                  aria-pressed={index === sampleIndex}
                  onClick={() => setSampleIndex(index)}
                  className="press-feedback rounded-lg border border-transparent px-2 py-1.5 text-[var(--text-secondary)] aria-pressed:border-[var(--border-strong)] aria-pressed:bg-[var(--bg-elevated)] aria-pressed:text-[var(--text-primary)]"
                >{label}</button>
              ))}
            </div>
          </div>

          <div key={sample.id} className="motion-result space-y-3 pt-3">
            <p className="rounded-lg bg-[var(--bg-elevated)] px-3 py-2 text-sm font-medium">{sample.question}</p>
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <p className="text-xs text-[var(--text-muted)]">Settled gross volume · USD</p>
                <p className="text-3xl font-bold tracking-tight tabular-nums">{total}</p>
              </div>
              <span className="status-success inline-flex items-center gap-1.5 rounded-full px-2 py-1 text-xs">
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden /> Sample receipt ready
              </span>
            </div>
            <ul aria-label="Weekly settled volume, US dollars" className="space-y-2">
              {sample.rows.map((row) => (
                <li key={row.week} className="grid grid-cols-[5.4rem_minmax(18px,1fr)_auto] items-center gap-2 text-xs sm:gap-3">
                  <span className="text-[var(--text-muted)]">{row.week}</span>
                  <span aria-hidden className="h-2 overflow-hidden rounded-full bg-[var(--bg-elevated)]">
                    <span className="motion-sample-bar block h-full rounded-full bg-linear-to-r from-[var(--series-1)] to-[var(--series-2)]" style={{ width: `${row.minor / 150000}%` }} />
                  </span>
                  <span className="font-mono tabular-nums">{money.format(row.minor / 100)}</span>
                </li>
              ))}
            </ul>
            <details className="border-t border-[var(--border-subtle)] pt-2 text-xs text-[var(--text-secondary)]">
              <summary className="site-receipt-summary">
                <ReceiptText className="h-4 w-4" aria-hidden />
                Inspect sample receipt
              </summary>
              <dl className="motion-result grid gap-2 pb-1">
                <div><dt className="font-semibold">Reporting window</dt><dd>{sample.date} · USD</dd></div>
                <div><dt className="font-semibold">Definition</dt><dd>Gross amounts for settled captures and sales.</dd></div>
                <div><dt className="font-semibold">Source view</dt><dd className="break-words font-mono">bi_views.v_bi_txn_summary</dd></div>
              </dl>
            </details>
          </div>
        </section>
      </div>
    </section>
  );
}

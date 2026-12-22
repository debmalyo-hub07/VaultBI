"use client";

import { useState } from "react";
import { motion } from "motion/react";
import { BarChart2, Clock, FileSearch, ShieldAlert, Table2 } from "lucide-react";
import type { ChatTurn, ProvenanceData } from "@/lib/types";
import { ClarificationChips } from "./ClarificationChips";
import { DataResultsTable } from "./DataResultsTable";
import { KpiBentoGrid } from "./KpiBentoGrid";
import { PipelineStepper } from "./PipelineStepper";
import { VegaChartCard } from "./VegaChartCard";

interface AssistantTurnCardProps {
  turn: ChatTurn;
  isLatest: boolean;
  onSelectChip: (chipText: string) => void;
  onInspectProvenance: (prov: ProvenanceData) => void;
}

export function AssistantTurnCard({
  turn,
  isLatest,
  onSelectChip,
  onInspectProvenance,
}: AssistantTurnCardProps) {
  const blocked = turn.status === "blocked" || (turn.safetyGate?.passed === false && turn.safetyGate.level !== "LLM_ROUTER");
  const hasChart = !blocked && Boolean(turn.visualization?.vega_lite_spec);
  const [preferredView, setViewMode] = useState<"chart" | "table">("chart");
  const viewMode = hasChart ? preferredView : "table";

  if (turn.role === "user") {
    return (
      <motion.div
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.2 }}
        className="flex justify-end"
      >
        <div className="max-w-2xl rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] px-4 py-3 text-sm text-[var(--text-primary)] shadow-xs">
          {turn.content}
        </div>
      </motion.div>
    );
  }

  const isStreaming = turn.status === "streaming";
  const hasRows = !blocked && Boolean(turn.visualization?.rows?.length);
  const narration = turn.content || (turn.status === "error" ? turn.safetyGate?.reason : undefined);

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25 }}
      className="surface-light space-y-3 rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-card)] p-3 sm:p-5"
    >
      <PipelineStepper
        stages={turn.stages}
        isStreaming={isStreaming}
        status={turn.status}
        hasReceipt={Boolean(turn.provenance?.audit_id)}
        reviewStatus={turn.hitl?.status}
        safetyGate={turn.safetyGate}
        executionMs={turn.provenance?.db_execution_ms}
      />

      {/* Safety Block Card */}
      {blocked && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3.5 text-xs text-[var(--accent-danger)]">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
          <div className="space-y-1">
            <div className="font-semibold">Execution Guardrail Triggered</div>
            <div>{turn.safetyGate?.reason || turn.content || "This request was blocked by workspace policy."}</div>
          </div>
        </div>
      )}

      {/* Governance Pause Banner (Neutral Least-Disclosure copy) */}
      {turn.hitl && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-[var(--accent-warn)]">
          <div className="flex items-center justify-between gap-2 font-mono font-semibold">
            <span className="inline-flex items-center gap-1.5">
              <Clock className="h-3.5 w-3.5" />
              {turn.hitl.status === "pending" ? "Governance review pending" : `Governance review ${turn.hitl.status}`}
            </span>
            <span>Cost: {turn.hitl.explain_total_cost.toLocaleString()}</span>
          </div>
          <p className="mt-1.5 text-[var(--text-secondary)]">
            {turn.hitl.trigger_reason}
          </p>
          <div className="mt-2 font-mono text-[11px] opacity-80">
            Reference Hash: {turn.hitl.sql_hash_sha256.slice(0, 16)}...
          </div>
        </div>
      )}

      {/* Streamed Analyst Narration */}
      {narration && !blocked && (
        <div className="text-sm leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap">
          {narration}
          {isStreaming && (
            <span className="ml-1 inline-block h-4 w-1.5 rounded-xs bg-[var(--accent-primary)] align-middle motion-safe:animate-pulse" aria-hidden />
          )}
        </div>
      )}

      {/* Clarification Chips */}
      {turn.clarification && (
        <ClarificationChips
          chips={turn.clarification.clarification_chips}
          disabled={!isLatest || isStreaming}
          onSelect={onSelectChip}
        />
      )}

      {/* KPI Bento Strip */}
      {!blocked && turn.visualization?.kpi_cards?.length ? (
        <KpiBentoGrid cards={turn.visualization.kpi_cards} />
      ) : null}

      {/* Inline Chart / Table Switcher */}
      {(hasChart || hasRows) && turn.visualization && (
        <div className="space-y-3 pt-1">
          <div className="flex items-center justify-between gap-2">
            <div className="inline-flex rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1 text-xs">
              {hasChart && (
                <button
                  type="button"
                  aria-pressed={viewMode === "chart"}
                  onClick={() => setViewMode("chart")}
                  className="relative inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium cursor-pointer"
                >
                  {viewMode === "chart" && (
                    <motion.span
                      layoutId={`view-switch-${turn.id}`}
                      transition={{ type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-lg bg-[var(--bg-card)] border border-[var(--border-strong)]"
                    />
                  )}
                  <BarChart2 className="relative z-10 h-3.5 w-3.5" />
                  <span className="relative z-10">Chart</span>
                </button>
              )}
              {hasRows && (
                <button
                  type="button"
                  aria-pressed={viewMode === "table"}
                  onClick={() => setViewMode("table")}
                  className="relative inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium cursor-pointer"
                >
                  {viewMode === "table" && (
                    <motion.span
                      layoutId={`view-switch-${turn.id}`}
                      transition={{ type: "spring", stiffness: 420, damping: 32 }}
                      className="absolute inset-0 rounded-lg bg-[var(--bg-card)] border border-[var(--border-strong)]"
                    />
                  )}
                  <Table2 className="relative z-10 h-3.5 w-3.5" />
                  <span className="relative z-10">Table</span>
                </button>
              )}
            </div>
          </div>

          {viewMode === "chart" && turn.visualization.vega_lite_spec ? (
            <VegaChartCard spec={turn.visualization.vega_lite_spec} />
          ) : (
            <div className="motion-result">
              <DataResultsTable columns={turn.visualization.columns} rows={turn.visualization.rows} />
            </div>
          )}
        </div>
      )}

      {/* Provenance Receipt Footer */}
      {turn.provenance && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-3 text-xs">
          <div className="flex flex-wrap items-center gap-3 font-mono text-[var(--text-muted)]">
            <span>{turn.provenance.row_count} {turn.provenance.row_count === 1 ? "row" : "rows"}</span>
            {turn.provenance.model && <span className="break-all">{turn.provenance.model}</span>}
            <span>{turn.provenance.db_execution_ms} ms</span>
          </div>
          <button
            type="button"
            onClick={() => onInspectProvenance(turn.provenance!)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 py-1.5 font-medium text-[var(--text-secondary)] transition hover:border-[var(--accent-primary)] hover:text-[var(--text-primary)] cursor-pointer"
          >
            <FileSearch className="h-3.5 w-3.5 text-[var(--accent-primary)]" />
            <span>View receipt</span>
          </button>
        </div>
      )}
    </motion.div>
  );
}

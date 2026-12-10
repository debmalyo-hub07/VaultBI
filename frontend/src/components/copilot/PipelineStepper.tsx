"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { CheckCircle2, ChevronDown, Loader2, ShieldAlert, ShieldCheck } from "lucide-react";
import type { ChatTurn, SafetyGateData, StageStep } from "@/lib/types";

interface PipelineStepperProps {
  stages: StageStep[];
  isStreaming: boolean;
  status: ChatTurn["status"];
  hasReceipt: boolean;
  reviewStatus?: string;
  safetyGate?: SafetyGateData;
  executionMs?: number;
}

const ORDERED_STAGES = [
  { key: "screening", label: "Ingress Screening" },
  { key: "planning", label: "Semantic Planning" },
  { key: "validating", label: "Cost & Safety Validation" },
  { key: "executing", label: "Isolated Query Run" },
  { key: "narrating", label: "Metric Verification" },
];

const STATE_LABELS: Record<ChatTurn["status"], string> = {
  streaming: "Checking request…",
  completed: "Completed",
  clarification_required: "Clarification needed",
  hitl_pending: "Awaiting review",
  blocked: "Blocked by execution guardrail",
  error: "Analysis failed",
  interrupted: "Analysis interrupted",
};

export function PipelineStepper({ stages, isStreaming, status, hasReceipt, reviewStatus, safetyGate, executionMs }: PipelineStepperProps) {
  const [expanded, setExpanded] = useState(false);
  const seenKeys = new Set(stages.map((s) => s.stage));
  const blocked = status === "blocked" || (safetyGate && !safetyGate.passed && safetyGate.level !== "LLM_ROUTER");
  const verified = status === "completed" && hasReceipt && !blocked;
  const activeStage = stages[stages.length - 1]?.stage;

  return (
    <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-2 text-xs cursor-pointer"
      >
        <div className="flex items-center gap-2">
          {isStreaming ? (
            <Loader2 className="h-3.5 w-3.5 text-[var(--accent-primary)] motion-safe:animate-spin" />
          ) : blocked ? (
            <ShieldAlert className="h-3.5 w-3.5 text-[var(--accent-danger)]" />
          ) : verified ? (
            <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent-success)]" />
          ) : (
            <span className="h-2 w-2 rounded-full bg-[var(--text-muted)]" />
          )}
          <span className={verified ? "font-semibold text-[var(--accent-success)]" : "font-medium text-[var(--text-secondary)]"} role="status">
            {isStreaming
              ? stages[stages.length - 1]?.label ?? STATE_LABELS.streaming
              : verified
                ? `Verified${executionMs !== undefined ? ` in ${executionMs} ms` : ""}`
                : status === "hitl_pending" && reviewStatus && reviewStatus !== "pending"
                  ? `Review ${reviewStatus}`
                  : STATE_LABELS[status]}
          </span>
        </div>
        <ChevronDown
          className={`h-3.5 w-3.5 text-[var(--text-muted)] transition-transform ${
            expanded ? "rotate-180" : ""
          }`}
        />
      </button>

      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden"
          >
            <div className="mt-2.5 flex flex-wrap gap-2 border-t border-[var(--border-subtle)] pt-2.5">
              {ORDERED_STAGES.map((step) => {
                const reached = seenKeys.has(step.key) || verified;
                const active = isStreaming && activeStage === step.key;
                return (
                  <div
                    key={step.key}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-mono transition ${
                      active
                        ? "border-[var(--accent-primary)] bg-[var(--bg-elevated)] text-[var(--accent-primary)]"
                        : reached
                          ? "border-[var(--border-strong)] bg-[var(--bg-card)] text-[var(--text-secondary)]"
                          : "border-[var(--border-subtle)] text-[var(--text-muted)] opacity-55"
                    }`}
                  >
                    {active ? (
                      <Loader2 className="h-3 w-3 motion-safe:animate-spin" />
                    ) : reached ? (
                      <CheckCircle2 className="h-3 w-3 text-[var(--accent-success)]" />
                    ) : (
                      <span className="h-2 w-2 rounded-full bg-current opacity-40" />
                    )}
                    <span>{step.label}</span>
                  </div>
                );
              })}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

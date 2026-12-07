"use client";

import { motion } from "motion/react";
import type { KpiCard } from "@/lib/types";

export function KpiBentoGrid({ cards }: { cards: KpiCard[] }) {
  if (!cards.length) return null;

  return (
    <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {cards.map((card, idx) => (
        <motion.div
          key={`${card.label}-${idx}`}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.25, delay: idx * 0.04 }}
          whileHover={{ y: -2 }}
          className="surface-light min-w-0 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-card)] p-4 transition hover:border-[var(--border-strong)]"
        >
          <div className="text-xs font-medium text-[var(--text-muted)]">{card.label}</div>
          <div className="mt-1.5 break-words text-xl font-bold tracking-tight tabular-nums text-[var(--text-primary)]">
            {card.value}
          </div>
        </motion.div>
      ))}
    </div>
  );
}

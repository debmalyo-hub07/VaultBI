"use client";

import { motion } from "motion/react";
import { Sparkles } from "lucide-react";

interface ClarificationChipsProps {
  chips: string[];
  disabled?: boolean;
  onSelect: (chip: string) => void;
}

export function ClarificationChips({ chips, disabled, onSelect }: ClarificationChipsProps) {
  if (!chips.length) return null;

  return (
    <div className="flex flex-wrap gap-2 pt-1">
      {chips.map((chip, idx) => (
        <motion.button
          key={chip}
          type="button"
          disabled={disabled}
          initial={{ opacity: 0, scale: 0.94 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.2, delay: idx * 0.04 }}
          whileHover={disabled ? undefined : { y: -2 }}
          whileTap={disabled ? undefined : { scale: 0.97 }}
          onClick={() => onSelect(chip)}
          className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 py-1.5 text-xs font-medium text-[var(--accent-info)] transition hover:border-[var(--accent-primary)] disabled:opacity-50 cursor-pointer"
        >
          <Sparkles className="h-3 w-3" />
          <span>{chip}</span>
        </motion.button>
      ))}
    </div>
  );
}

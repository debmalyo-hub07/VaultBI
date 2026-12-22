"use client";

import React, { useEffect, useRef, useState } from "react";
import { motion } from "motion/react";

interface OtpSixDigitInputProps {
  value: string;
  onChange: (val: string) => void;
  disabled?: boolean;
  hasError?: boolean;
}

export function OtpSixDigitInput({ value, onChange, disabled, hasError }: OtpSixDigitInputProps) {
  const inputsRef = useRef<Array<HTMLInputElement | null>>([]);
  const [focusedIdx, setFocusedIdx] = useState<number | null>(null);

  const digits = Array.from({ length: 6 }, (_, i) => value[i]?.trim() ?? "");

  useEffect(() => {
    inputsRef.current[0]?.focus();
  }, []);

  const updateDigit = (index: number, char: string) => {
    const clean = char.replace(/\D/g, "");
    if (char && !clean) return;
    if (clean.length === 6) {
      onChange(clean);
      inputsRef.current[5]?.focus();
      return;
    }
    // Preserve empty positions when editing the middle of a code.
    const next = [...digits];
    next[index] = clean.slice(-1);
    onChange(next.map((digit) => digit || " ").join("").trimEnd());
    if (clean) inputsRef.current[index + 1]?.focus();
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    const pasted = e.clipboardData.getData("text").replace(/\D/g, "").slice(0, 6);
    e.preventDefault();
    if (!pasted) return;
    onChange(pasted);
    const nextFocus = Math.min(5, pasted.length);
    inputsRef.current[nextFocus]?.focus();
  };

  const handleKeyDown = (index: number, e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Backspace" && !digits[index] && index > 0) {
      inputsRef.current[index - 1]?.focus();
    } else if (e.key === "ArrowLeft" && index > 0) {
      inputsRef.current[index - 1]?.focus();
    } else if (e.key === "ArrowRight" && index < 5) {
      inputsRef.current[index + 1]?.focus();
    }
  };

  return (
    <motion.div
      animate={hasError ? { x: [-6, 6, -4, 4, 0] } : { x: 0 }}
      transition={{ duration: 0.3 }}
      className="grid grid-cols-6 gap-2 sm:gap-3"
    >
      {digits.map((digit, idx) => (
        <input
          key={idx}
          ref={(el) => {
            inputsRef.current[idx] = el;
          }}
          type="text"
          inputMode="numeric"
          autoComplete={idx === 0 ? "one-time-code" : "off"}
          maxLength={6}
          disabled={disabled}
          value={digit}
          aria-label={`Verification digit ${idx + 1}`}
          aria-invalid={hasError || undefined}
          onFocus={(event) => { setFocusedIdx(idx); event.currentTarget.select(); }}
          onBlur={() => setFocusedIdx(null)}
          onChange={(e) => updateDigit(idx, e.target.value)}
          onPaste={handlePaste}
          onKeyDown={(e) => handleKeyDown(idx, e)}
          className={`h-12 w-full rounded-xl border text-center font-mono text-lg font-bold tabular-nums outline-none transition ${
            hasError
              ? "border-[var(--accent-danger)] bg-rose-500/10 text-[var(--accent-danger)]"
              : focusedIdx === idx
                ? "border-[var(--accent-primary)] bg-[var(--bg-elevated)] ring-2 ring-[var(--border-strong)]"
                : "border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--text-primary)]"
          }`}
        />
      ))}
    </motion.div>
  );
}

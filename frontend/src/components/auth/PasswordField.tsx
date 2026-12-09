"use client";

import { useState, type ComponentPropsWithoutRef } from "react";
import { Eye, EyeOff } from "lucide-react";

export function PasswordField(input: Omit<ComponentPropsWithoutRef<"input">, "type">) {
  const [visible, setVisible] = useState(false);
  const Icon = visible ? EyeOff : Eye;
  return (
    <div className="relative">
      <input {...input} type={visible ? "text" : "password"}
        className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] py-2.5 pl-3.5 pr-12 text-sm outline-none transition focus:border-[var(--accent-primary)]" />
      <button type="button" aria-label={visible ? "Hide password" : "Show password"} aria-controls={input.id}
        onClick={() => setVisible((current) => !current)}
        className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-r-xl text-[var(--text-secondary)] hover:text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--accent-primary)]">
        <Icon size={17} aria-hidden="true" />
      </button>
    </div>
  );
}

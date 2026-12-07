"use client";

import { MessageSquare, Plus } from "lucide-react";
import type { ThreadSummary } from "@/lib/types";

interface ThreadSidebarProps {
  threads: ThreadSummary[];
  activeThreadId: string | null;
  onSelectThread: (threadId: string) => void;
  onNewThread: () => void;
}

export function ThreadSidebar({
  threads,
  activeThreadId,
  onSelectThread,
  onNewThread,
}: ThreadSidebarProps) {
  return (
    <aside className="flex h-full w-full flex-col border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4">
      <button
        type="button"
        onClick={onNewThread}
        className="press-feedback flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent-primary)] px-3.5 py-2.5 text-xs font-semibold text-[var(--accent-primary-fg)] hover:bg-[var(--accent-primary-hover)] cursor-pointer"
      >
        <Plus className="h-4 w-4" />
        <span>New Analysis</span>
      </button>

      <div className="mt-6 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
        Recent Conversations
      </div>

      <div className="mt-2.5 flex-1 space-y-1 overflow-y-auto pr-1">
        {threads.length === 0 ? (
          <p className="rounded-lg px-2.5 py-3 text-xs text-[var(--text-muted)]">
            No saved queries yet. Start from the 30-day overview or ask a question below.
          </p>
        ) : (
          threads.map((thread) => {
            const active = thread.thread_id === activeThreadId;
            return (
              <button
                key={thread.thread_id}
                type="button"
                aria-current={active ? "true" : undefined}
                onClick={() => onSelectThread(thread.thread_id)}
                className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-left text-xs transition cursor-pointer ${
                  active
                    ? "border border-[var(--border-strong)] bg-[var(--bg-card)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-card)]"
                }`}
              >
                <MessageSquare className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                <span className="truncate">{thread.title}</span>
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}

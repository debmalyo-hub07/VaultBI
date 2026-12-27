"use client";

import { useCallback, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { AccessHistory } from "./AccessHistory";
import { History, LayoutDashboard, Users } from "lucide-react";
import type { AdminUserRecord } from "@/lib/types";
import { TeamAccessPanel } from "@/components/governance/TeamAccessPanel";
import { UserDashboardInspector } from "./UserDashboardInspector";
import { MemberInvitationsPanel } from "./MemberInvitationsPanel";

interface AdminUsersConsoleProps {
  adminUserId: string;
}

export function AdminUsersConsole({ adminUserId }: AdminUsersConsoleProps) {
  const [view, setView] = useState<"directory" | "dashboards" | "history">("directory");
  const [users, setUsers] = useState<AdminUserRecord[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);

  const handleInspect = (userId: string) => {
    setSelectedUserId(userId);
    setView("dashboards");
  };
  const handleUsersLoaded = useCallback((list: AdminUserRecord[]) => {
    list = list.filter(user => user.is_active && user.is_verified && (user.membership ?? "approved") === "approved");
    setUsers(list);
    setSelectedUserId((prev) => list.some((user) => user.user_id === prev) ? prev : list[0]?.user_id ?? null);
  }, []);

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex flex-wrap rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1">
          <button
            type="button"
            aria-pressed={view === "directory"}
            onClick={() => setView("directory")}
            className={`relative inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition cursor-pointer ${
              view === "directory" ? "text-[var(--text-primary)]" : "text-[var(--text-muted)]"
            }`}
          >
            {view === "directory" && (
              <motion.span
                layoutId="admin-users-subtab"
                className="absolute inset-0 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)]"
              />
            )}
            <Users className="relative z-10 h-3.5 w-3.5" />
            <span className="relative z-10">Team Access & Roles</span>
          </button>

          <button
            type="button"
            aria-pressed={view === "dashboards"}
            onClick={() => setView("dashboards")}
            className={`relative inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium transition cursor-pointer ${
              view === "dashboards" ? "text-[var(--text-primary)]" : "text-[var(--text-muted)]"
            }`}
          >
            {view === "dashboards" && (
              <motion.span
                layoutId="admin-users-subtab"
                className="absolute inset-0 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-card)]"
              />
            )}
            <LayoutDashboard className="relative z-10 h-3.5 w-3.5" />
            <span className="relative z-10">User-Wise BI Dashboards</span>
          </button>
          <button type="button" onClick={() => setView("history")} aria-pressed={view === "history"}
            className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium text-[var(--text-muted)] aria-pressed:bg-[var(--bg-card)] aria-pressed:text-[var(--text-primary)]">
            <History className="h-3.5 w-3.5" /> Access history
          </button>
        </div>
        <Link href="/admin/invitations"
          className="rounded-xl border border-[var(--border-strong)] px-3 py-2 text-xs text-[var(--accent-primary)]">
          Admin Invitations
        </Link>
      </div>

      {view === "directory" && <MemberInvitationsPanel />}
      <AnimatePresence mode="wait">
        {view === "history" ? <AccessHistory key="history" /> : view === "directory" ? (
          <motion.div
            key="dir"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2 }}
          >
            <TeamAccessPanel
              currentAdminUserId={adminUserId}
              onInspectUser={handleInspect}
              onUsersLoaded={handleUsersLoaded}
            />
          </motion.div>
        ) : (
          <motion.div
            key="dash"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2 }}
          >
            <UserDashboardInspector
              users={users}
              selectedUserId={selectedUserId}
              onSelectUser={setSelectedUserId}
            />
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

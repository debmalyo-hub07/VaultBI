import type { AdminUserRecord } from "./types";

export const roleNames: Record<AdminUserRecord["role"], string> = {
  admin: "Administrator",
  compliance_officer: "Compliance Officer",
  executive_viewer: "Executive Viewer",
  finance_analyst: "Finance Analyst",
};

const workspaceLabels: Partial<Record<string, string>> = {
  compliance_officer: "Compliance workspace",
  executive_viewer: "Executive workspace",
  finance_analyst: "Finance workspace",
};

export function workspaceLinkLabel(role: string) {
  return workspaceLabels[role] ?? "Open workspace";
}

export function accountInitials(name: string) {
  return name.trim().split(/\s+/).slice(0, 2)
    .map((part) => Array.from(part)[0] ?? "").join("").toLocaleUpperCase();
}

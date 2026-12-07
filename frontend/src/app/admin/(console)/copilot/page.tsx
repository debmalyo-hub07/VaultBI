import { redirect } from "next/navigation";
import { WorkspaceShell } from "@/components/layout/WorkspaceShell";
import { resolvePortalSession } from "@/lib/server-session";

export const dynamic = "force-dynamic";

export default async function AdminCopilotPage() {
  const session = await resolvePortalSession("admin");
  if (session.status === "unauthenticated" && session.refresh_available) redirect("/api/session/restore?page=/admin/copilot");
  if (session.status !== "authenticated") {
    redirect("/admin/login");
  }

  return (
    <WorkspaceShell
      username={session.user.username}
      capabilities={{ canExportCsv: true, canReviewApprovals: false }}
      apiBase="/api/admin"
      embedded
    />
  );
}

import { redirect } from "next/navigation";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";
import { WorkspaceShell } from "@/components/layout/WorkspaceShell";
import { redirectActivePortal, resolvePortalSession } from "@/lib/server-session";
import "@/components/layout/finance-workspace.css";
import "@/components/auth/account-link.css";

export const dynamic = "force-dynamic";

export default async function WorkspacePage() {
  await redirectActivePortal("admin");
  const session = await resolvePortalSession("user");

  if (session.status === "backend_unavailable") {
    return <BackendReconnectCard portalLabel="User Workspace" homeHref="/" />;
  }

  if (session.status === "unauthenticated") {
    if (session.refresh_available) redirect("/api/session/restore?page=/workspace");
    redirect("/login");
  }

  return (
    <WorkspaceShell
      username={session.user.username}
      displayName={session.user.display_name}
      role={session.user.role}
      capabilities={session.capabilities}
      apiBase="/api/proxy"
    />
  );
}

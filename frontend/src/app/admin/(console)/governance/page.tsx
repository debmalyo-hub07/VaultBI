import { redirect } from "next/navigation";
import { GovernanceAuditPanel } from "@/components/admin/GovernanceAuditPanel";
import { resolvePortalSession } from "@/lib/server-session";

export const dynamic = "force-dynamic";

export default async function AdminGovernancePage() {
  const session = await resolvePortalSession("admin");
  if (session.status === "unauthenticated" && session.refresh_available) redirect("/api/session/restore?page=/admin/governance");
  if (session.status !== "authenticated") {
    redirect("/admin/login");
  }

  return <GovernanceAuditPanel defaultEmail={session.user.email} />;
}

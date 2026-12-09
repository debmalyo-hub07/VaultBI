import { redirect } from "next/navigation";
import { AdminInvitations } from "@/components/admin/AdminInvitations";
import { resolvePortalSession } from "@/lib/server-session";

export default async function AdminInvitationsPage() {
  const session = await resolvePortalSession("admin");
  if (session.status === "unauthenticated" && session.refresh_available) {
    redirect("/api/session/restore?page=/admin/invitations");
  }
  if (session.status !== "authenticated") redirect("/admin/login");
  return <AdminInvitations adminUserId={session.user.user_id} />;
}

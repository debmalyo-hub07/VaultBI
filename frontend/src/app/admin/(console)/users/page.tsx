import { redirect } from "next/navigation";
import { AdminUsersConsole } from "@/components/admin/AdminUsersConsole";
import { resolvePortalSession } from "@/lib/server-session";

export const dynamic = "force-dynamic";

export default async function AdminUsersPage() {
  const session = await resolvePortalSession("admin");
  if (session.status === "unauthenticated" && session.refresh_available) redirect("/api/session/restore?page=/admin/users");
  if (session.status !== "authenticated") {
    redirect("/admin/login");
  }

  return <AdminUsersConsole adminUserId={session.user.user_id} />;
}

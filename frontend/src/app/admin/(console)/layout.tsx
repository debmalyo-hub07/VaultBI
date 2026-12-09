import React from "react";
import { redirect } from "next/navigation";
import { AdminFrame } from "@/components/admin/AdminFrame";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";
import { redirectActivePortal, resolvePortalSession } from "@/lib/server-session";

export const dynamic = "force-dynamic";

export default async function AdminConsoleLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const session = await resolvePortalSession("admin");

  if (session.status === "backend_unavailable") {
    return <BackendReconnectCard portalLabel="Admin Console" homeHref="/" />;
  }

  if (session.status === "unauthenticated") {
    if (session.refresh_available) redirect("/api/session/restore?page=/admin");
    await redirectActivePortal("user");
    redirect(session.admin_exists === false ? "/admin/setup" : "/admin/login");
  }

  return <AdminFrame adminUser={session.user}>{children}</AdminFrame>;
}

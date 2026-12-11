import React from "react";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { AdminFrame } from "@/components/admin/AdminFrame";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";
import { redirectActivePortal, resolvePortalSession } from "@/lib/server-session";
import { sessionNavigationParams, sessionPortal } from "@/lib/session-navigation";
import "@/components/auth/account-link.css";

export const dynamic = "force-dynamic";

export default async function AdminConsoleLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const session = await resolvePortalSession("admin");

  if (session.status === "backend_unavailable") {
    return <BackendReconnectCard portal="admin" portalLabel="Admin Console" />;
  }

  if (session.status === "unauthenticated") {
    if (session.refresh_available) {
      const path = (await headers()).get("x-vaultbi-page") ?? "/admin";
      const page = sessionPortal(path) === "admin" ? path : "/admin";
      redirect(`/api/session/restore?${sessionNavigationParams(page, null)}`);
    }
    await redirectActivePortal("user");
    redirect(session.admin_exists === false ? "/admin/setup" : "/admin/login");
  }

  return <AdminFrame adminUser={session.user}>{children}</AdminFrame>;
}

import { redirect } from "next/navigation";
import { AccountProfile } from "@/components/auth/AccountProfile";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";
import { redirectActivePortal, resolvePortalSession } from "@/lib/server-session";
import "@/components/auth/profile.css";

export default async function ProfilePage() {
  await redirectActivePortal("admin");
  const session = await resolvePortalSession("user");
  if (session.status === "backend_unavailable") return <BackendReconnectCard portalLabel="Profile" homeHref="/workspace" />;
  if (session.status === "unauthenticated") {
    if (session.refresh_available) redirect("/api/session/restore?page=/profile");
    redirect("/login");
  }
  return <AccountProfile />;
}

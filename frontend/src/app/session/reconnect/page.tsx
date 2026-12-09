import { redirect } from "next/navigation";
import { BackendReconnectCard } from "@/components/auth/BackendReconnectCard";
import { sessionNavigationParams, sessionPortal } from "@/lib/session-navigation";

export default async function SessionReconnectPage({ searchParams }: {
  searchParams: Promise<{ page?: string | string[]; from?: string | string[] }>;
}) {
  const { page, from } = await searchParams;
  const destination = typeof page === "string" ? page : "";
  const portal = sessionPortal(destination);
  if (!portal) redirect("/login");

  const params = sessionNavigationParams(destination, typeof from === "string" ? from : null);
  return (
    <BackendReconnectCard portal={portal} portalLabel={portal === "admin" ? "Admin Console" : "Workspace"}
      recoveryHref={`/api/session/restore?${params}`} />
  );
}

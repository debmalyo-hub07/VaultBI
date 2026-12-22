import type { ReactNode } from "react";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { LandingNavbar } from "@/components/landing/LandingNavbar";
import { SiteFooter } from "@/components/landing/SiteFooter";
import { SiteEffects } from "@/components/landing/SiteEffects";
import { redirectActivePortal, resolvePortalSession } from "@/lib/server-session";
import { workspaceLinkLabel } from "@/lib/account-identity";
import { isPublicSitePage, sessionNavigationParams } from "@/lib/session-navigation";
import "./site.css";

export default async function SiteLayout({ children }: { children: ReactNode }) {
  await redirectActivePortal("admin");
  const user = await resolvePortalSession("user");
  if (user.status === "unauthenticated" && user.refresh_available) {
    const path = (await headers()).get("x-vaultbi-page") ?? "/";
    if (isPublicSitePage(path)) redirect(`/api/session/restore?${sessionNavigationParams(path, path)}`);
  }

  const workspaceLabel = user.status === "authenticated" ? workspaceLinkLabel(user.user.role)
    : user.status === "backend_unavailable" ? "Open workspace" : undefined;
  return (
    <SiteEffects>
      <a href="#main-content" className="site-skip">Skip to content</a>
      <LandingNavbar workspaceLabel={workspaceLabel} />
      <main id="main-content" tabIndex={-1}>{children}</main>
      <SiteFooter workspaceLabel={workspaceLabel} />
    </SiteEffects>
  );
}

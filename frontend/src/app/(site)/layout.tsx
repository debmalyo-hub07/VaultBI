import type { ReactNode } from "react";
import { LandingNavbar } from "@/components/landing/LandingNavbar";
import { SiteFooter } from "@/components/landing/SiteFooter";
import { resolvePortalSession } from "@/lib/server-session";
import "./site.css";

export default async function SiteLayout({ children }: { children: ReactNode }) {
  const [user, admin] = await Promise.all([
    resolvePortalSession("user"), resolvePortalSession("admin"),
  ]);
  return (
    <div className="vault-site">
      <a href="#main-content" className="site-skip">Skip to content</a>
      <LandingNavbar userAuthenticated={user.status === "authenticated"} adminAuthenticated={admin.status === "authenticated"} />
      <main id="main-content">{children}</main>
      <SiteFooter />
    </div>
  );
}

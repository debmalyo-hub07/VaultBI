import type { ReactNode } from "react";
import { LandingNavbar } from "@/components/landing/LandingNavbar";
import { SiteFooter } from "@/components/landing/SiteFooter";
import { SiteEffects } from "@/components/landing/SiteEffects";
import { redirectActivePortal, resolvePortalSession } from "@/lib/server-session";
import "./site.css";

export default async function SiteLayout({ children }: { children: ReactNode }) {
  await redirectActivePortal("admin");
  const user = await resolvePortalSession("user");
  return (
    <SiteEffects>
      <a href="#main-content" className="site-skip">Skip to content</a>
      <LandingNavbar userAuthenticated={user.status === "authenticated"} adminAuthenticated={false} />
      <main id="main-content">{children}</main>
      <SiteFooter />
    </SiteEffects>
  );
}

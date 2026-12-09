import { AcceptAdminInvitation } from "@/components/auth/AcceptAdminInvitation";
import { redirectActivePortal } from "@/lib/server-session";

export const metadata = { robots: { index: false, follow: false }, referrer: "no-referrer" as const };

export default async function AcceptAdminInvitationPage() {
  await redirectActivePortal("admin");
  return <AcceptAdminInvitation />;
}

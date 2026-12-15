import { AcceptAdminInvitation } from "@/components/auth/AcceptAdminInvitation";
import { redirectActivePortal } from "@/lib/server-session";

export default async function AcceptAdminInvitationPage() {
  await redirectActivePortal("admin");
  return <AcceptAdminInvitation />;
}

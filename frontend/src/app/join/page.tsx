import type { Metadata } from "next";
import { AcceptAdminInvitation } from "@/components/auth/AcceptAdminInvitation";

export const metadata: Metadata = {
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function JoinPage() {
  return <AcceptAdminInvitation />;
}

import type { ReactNode } from "react";
import { redirectActivePortal } from "@/lib/server-session";

export default async function AuthLayout({ children }: { children: ReactNode }) {
  await redirectActivePortal("admin");
  return children;
}

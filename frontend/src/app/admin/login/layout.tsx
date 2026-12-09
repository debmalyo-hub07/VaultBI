import type { ReactNode } from "react";
import { redirectActivePortal } from "@/lib/server-session";

export default async function AdminLoginLayout({ children }: { children: ReactNode }) {
  await redirectActivePortal("admin");
  await redirectActivePortal("user");
  return children;
}

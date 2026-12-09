import Link from "next/link";
import { redirectActivePortal } from "@/lib/server-session";

export default async function AdminSetupPage() {
  await redirectActivePortal("admin");
  await redirectActivePortal("user");
  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-4 px-6">
      <h1 className="text-2xl font-bold">Administrator setup</h1>
      <p className="text-sm text-[var(--text-secondary)]">
        Ask the deployment operator to create your administrator account. When it is ready, sign in to the admin portal.
      </p>
      <Link href="/admin/login" className="w-fit rounded-xl bg-[var(--accent-primary)] px-4 py-2 font-semibold text-[var(--accent-primary-fg)]">
        Go to admin sign-in
      </Link>
    </main>
  );
}

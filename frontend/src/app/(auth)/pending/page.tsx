import Link from "next/link";
import { CheckCircle2, Clock3, LogIn } from "lucide-react";
import { AuthPortalShell } from "@/components/auth/AuthPortalShell";

export default function PendingPage() {
  return <AuthPortalShell mode="verify" title="Waiting for workspace approval"
    subtitle="After verification, your workspace organizer reviews your access request. You can close this page.">
    <ol className="space-y-5 text-sm">
      {[
        { icon: CheckCircle2, title: "Verify your identity", text: "Once verified, you don’t need to sign up again." },
        { icon: Clock3, title: "Watch your inbox", text: "Look for a decision from VaultBI. If it hasn’t arrived, check spam or contact your organizer." },
        { icon: LogIn, title: "Sign in after approval", text: "Use your original method. Start in Overview, then open Copilot to ask about a trend." },
      ].map(({ icon: Icon, title, text }) => <li key={title} className="flex gap-3">
        <Icon size={19} aria-hidden className="mt-0.5 shrink-0 text-[var(--accent-primary)]" />
        <div><strong>{title}</strong><p className="mt-1 text-[var(--text-secondary)]">{text}</p></div>
      </li>)}
    </ol>
    <Link href="/login" className="mt-6 block rounded-xl bg-[var(--accent-primary)] p-3 text-center text-sm font-semibold text-[var(--accent-primary-fg)]">Back to sign in</Link>
  </AuthPortalShell>;
}

"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight, UserRound } from "lucide-react";
import { accountInitials } from "@/lib/account-identity";

export function ProfileLink({ name, admin = false }: { name: string; admin?: boolean }) {
  const href = admin ? "/admin/profile" : "/profile";
  const current = usePathname() === href;
  const initials = accountInitials(name);

  return (
    <Link href={href} aria-label={`Profile for ${name}`} aria-current={current ? "page" : undefined} className="account-link">
      <span className="account-link-avatar" aria-hidden>{initials || <UserRound size={16} />}</span>
      <span className="account-link-text"><strong>{name}</strong><span>Profile</span></span>
      <ChevronRight className="account-link-arrow" size={14} aria-hidden />
    </Link>
  );
}

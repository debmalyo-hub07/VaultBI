import Image from "next/image";

export function VaultBrand({ size = 32 }: { size?: number }) {
  return (
    <span className="inline-flex shrink-0 items-center gap-2 font-bold tracking-tight">
      <Image src="/vaultbi-mark.png" alt="" width={size} height={size} unoptimized className="brand-mark shrink-0" />
      <span>Vault<span className="text-[var(--accent-primary)]">BI</span></span>
    </span>
  );
}

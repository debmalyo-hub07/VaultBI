import type { ReactNode } from "react";
import Link from "next/link";

export function ProductIntro({ title, description, children }: { title: string; description: string; children?: ReactNode }) {
  return (
    <header className="site-product-intro">
      <div className="site-atmosphere" aria-hidden>
        <span className="site-orbit site-orbit-one" /><span className="site-orbit site-orbit-three" /><span className="site-nodes" />
      </div>
      <div className="site-wrap site-product-copy">
        <Link href="/" className="site-back-link">VaultBI overview</Link>
        <h1 className="site-display">{title}</h1>
        <p>{description}</p>
        {children}
      </div>
    </header>
  );
}

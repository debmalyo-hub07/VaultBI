import type { ReactNode } from "react";
import Link from "next/link";
import { SiteScene, type SiteChapter } from "./SiteScene";

export function ProductIntro({ title, description, children, chapter = "network" }: {
  title: string; description: string; children?: ReactNode; chapter?: SiteChapter;
}) {
  return (
    <SiteScene as="header" chapter={chapter} className="site-product-intro">
      <div className="site-wrap site-product-copy">
        <Link href="/" className="site-back-link">VaultBI overview</Link>
        <h1 className="site-display">{title}</h1>
        <p>{description}</p>
        {children}
      </div>
    </SiteScene>
  );
}

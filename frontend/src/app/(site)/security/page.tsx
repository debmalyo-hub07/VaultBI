import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, DatabaseZap, KeyRound, ScanLine, ShieldCheck } from "lucide-react";
import { ProductIntro } from "@/components/landing/ProductIntro";
import { SiteScene } from "@/components/landing/SiteScene";

export const metadata: Metadata = {
  title: "Security & governance | VaultBI",
  description: "Read how VaultBI scopes access, checks queries, and handles model connections during the synthetic-data pilot.",
};

const CONTROLS = [
  { title: "Identity and workspace scope", icon: KeyRound, detail: "User and admin portals have separate sessions. Server-side checks scope access to the tenant and role. When permissions change, stored conversations and pending reviews are checked against the current role." },
  { title: "Read-only analytics", icon: DatabaseZap, detail: "Queries run against curated PostgreSQL views with read-only roles. SQL validation and estimated-cost checks run before execution. Selected queries can pause for a reviewer." },
  { title: "Prompt and model controls", icon: ScanLine, detail: "Prompts pass local screening and redaction. Remote planning is off by default and can be enabled for explicitly listed synthetic tenants. Figures are calculated from query results in the application." },
  { title: "Auditable results", icon: ShieldCheck, detail: "Completed executions record a query fingerprint, source information, and timing. When CSV export is available, the file comes from the saved execution result." },
];

export default function SecurityPage() {
  return (
    <>
      <ProductIntro title="Security & governance" description="How VaultBI scopes access, checks a query, and keeps a record of its result." chapter="quiet" />
      <SiteScene chapter="quiet" className="site-chapter-section">
        <div className="site-wrap site-section site-detail-stack">
          <div className="site-info-grid">
            {CONTROLS.map(({ title, icon: Icon, detail }) => (
              <article key={title} className="site-reveal"><Icon size={25} aria-hidden /><h2>{title}</h2><p>{detail}</p></article>
            ))}
          </div>
          <section className="site-trust-panel site-reveal">
            <div className="site-section-heading">
              <h2>Synthetic-data pilot</h2>
              <p>Use generated examples to evaluate workflows. Keep real payment records, credentials, and confidential business information out of pilot prompts and datasets.</p>
            </div>
            <Link href="/legal/privacy" className="site-button site-secondary">Privacy &amp; cookies <ArrowRight size={17} aria-hidden /></Link>
          </section>
        </div>
      </SiteScene>
    </>
  );
}

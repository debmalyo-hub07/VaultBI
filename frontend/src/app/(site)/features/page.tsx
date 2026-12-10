import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, ChartNoAxesCombined, ReceiptText, Sparkles } from "lucide-react";
import { ProductIntro } from "@/components/landing/ProductIntro";
import { SiteScene } from "@/components/landing/SiteScene";

export const metadata: Metadata = {
  title: "Features | VaultBI",
  description: "Explore the payment Copilot, result charts, execution receipts, and role-based workspaces.",
};

const ROLES = [
  ["Finance analyst", "Explore settlements and ledger activity, reconcile figures, and export permitted result snapshots."],
  ["Compliance officer", "Inspect permitted dispute and risk views and decide which pending analyses can run."],
  ["Executive viewer", "See eligible aggregated KPI cohorts. Row-level CSV exports are unavailable in this workspace."],
  ["Administrator", "Manage roles, inspect audit activity, and check model availability and planning examples in Model Studio."],
];

export default function FeaturesPage() {
  return (
    <>
      <ProductIntro title="Explore VaultBI" description="See how the Copilot, result views, and role-based workspaces support day-to-day payment analysis.">
        <nav aria-label="On this page" className="site-jump-links">
          <a href="#copilot">Copilot</a><a href="#verification">Charts and receipts</a><a href="#workspaces">Workspaces</a>
        </nav>
      </ProductIntro>
      <SiteScene chapter="network" id="copilot" className="site-chapter-section">
        <div className="site-wrap site-section site-detail-grid site-reveal">
          <div className="site-section-heading">
            <Sparkles size={25} aria-hidden />
            <h2>Ask follow-up questions in context</h2>
            <p>Copilot keeps a bounded summary of the current metric, date range, currency, and filters. The composer shows this context and lets you clear it. The model picker shows the planning models enabled for your workspace.</p>
          </div>
          <div className="site-example-panel">
            <h3>Example follow-up</h3>
            <p>“Show weekly settled volume in USD for November.”</p>
            <p>“Same period, by merchant.”</p>
            <dl><div><dt>Metric</dt><dd>Settled volume</dd></div><div><dt>Currency</dt><dd>USD</dd></div></dl>
          </div>
        </div>
      </SiteScene>
      <SiteScene chapter="analysis" id="verification" className="site-chapter-section">
        <div className="site-wrap site-section site-detail-grid site-reveal">
          <div className="site-section-heading">
            <ReceiptText size={25} aria-hidden />
            <h2>Inspect the result and its receipt</h2>
            <p>Use charts to spot patterns and tables to inspect exact figures. An execution receipt shows the run time, source views, and a fingerprint. Permitted exports use the stored snapshot of the run.</p>
          </div>
          <ul className="site-check-list">
            <li>Amounts are calculated from integer minor units.</li>
            <li>Result tables show the data returned for the selected scope.</li>
            <li>CSV availability depends on your role and the run.</li>
          </ul>
        </div>
      </SiteScene>
      <SiteScene chapter="receipt" id="workspaces" className="site-chapter-section">
        <div className="site-wrap site-section site-reveal">
          <div className="site-section-heading"><ChartNoAxesCombined size={25} aria-hidden /><h2>Four roles, four sets of permissions</h2></div>
          <div className="site-info-grid">
            {ROLES.map(([role, detail]) => <article key={role}><h3>{role}</h3><p>{detail}</p></article>)}
          </div>
          <Link className="site-text-link mt-4" href="/workflow">Follow an analysis through the workflow <ArrowRight size={17} aria-hidden /></Link>
        </div>
      </SiteScene>
    </>
  );
}

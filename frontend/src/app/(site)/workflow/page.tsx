import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, Check, CircleHelp, Clock3 } from "lucide-react";
import { WORKFLOW } from "@/components/landing/HomeSections";
import { ProductIntro } from "@/components/landing/ProductIntro";
import { SiteScene } from "@/components/landing/SiteScene";

export const metadata: Metadata = {
  title: "Analysis workflow | VaultBI",
  description: "Follow a VaultBI question from screening and query planning through review, execution, and a receipt.",
};

const OUTCOMES = [
  { name: "Clarification needed", detail: "Choose a metric or reporting window when the question leaves it open.", icon: CircleHelp },
  { name: "Awaiting review", detail: "A permitted reviewer can approve or reject a query flagged for its estimated cost.", icon: Clock3 },
  { name: "Completed", detail: "Inspect the results and the execution receipt. Export the saved CSV when your role permits it.", icon: Check },
];

export default function WorkflowPage() {
  return (
    <>
      <ProductIntro title="Follow a question through VaultBI" description="See what happens between the question you type and the result you inspect.">
        <nav className="site-jump-links" aria-label="On this page">
          <a href="#query-stages">Question and validation</a><a href="#query-review">Review and results</a>
        </nav>
      </ProductIntro>
      <SiteScene chapter="analysis" id="query-stages" className="site-chapter-section">
        <div className="site-wrap site-section site-detail-grid">
          <div className="site-section-heading site-reveal">
            <h2>What happens during a run</h2>
            <p>Try the synthetic settlement example to see a result and its source information.</p>
            <Link href="/#sample-analysis" className="site-text-link">Try the settlement example <ArrowRight size={17} aria-hidden /></Link>
          </div>
          <ol className="site-stage-list">
            {WORKFLOW.map(({ name, detail, icon: Icon }) => <li className="site-reveal" key={name}><Icon aria-hidden /><div><h3>{name}</h3><p>{detail}</p></div></li>)}
          </ol>
        </div>
      </SiteScene>
      <SiteScene chapter="receipt" id="query-review" className="site-chapter-section">
        <div className="site-wrap site-section site-reveal">
          <div className="site-section-heading"><h2>What you may see next</h2></div>
          <div className="site-info-grid site-info-three">
            {OUTCOMES.map(({ name, detail, icon: Icon }) => <article key={name}><Icon size={21} aria-hidden /><h3>{name}</h3><p>{detail}</p></article>)}
          </div>
        </div>
      </SiteScene>
    </>
  );
}

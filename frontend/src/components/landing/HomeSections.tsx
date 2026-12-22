import Link from "next/link";
import { ArrowRight, ClipboardCheck, Database, ScanLine, ShieldCheck } from "lucide-react";
import { SiteScene } from "./SiteScene";

export const WORKFLOW = [
  { name: "Screen the question", detail: "Check the prompt for sensitive payment information before planning starts.", icon: ScanLine },
  { name: "Plan within scope", detail: "Build a query from approved views and the context your role can use.", icon: Database },
  { name: "Validate or request review", detail: "Check SQL and estimated cost. Expensive runs can pause for a decision.", icon: ShieldCheck },
  { name: "Return a receipt", detail: "Run the allowed query and tie the result to its source, scope, and execution time.", icon: ClipboardCheck },
] as const;

export function HomeSections() {
  return (
    <>
      <SiteScene chapter="receipt" className="site-workflow" id="site-workflow">
        <div className="site-wrap site-section site-workflow-grid">
          <div className="site-section-heading site-reveal">
            <h2>From question to receipt</h2>
            <p>See why an analysis ran, paused for review, or needed more detail.</p>
            <Link href="/workflow" className="site-text-link">Walk through a query <ArrowRight size={17} aria-hidden /></Link>
          </div>
          <ol className="site-stage-list">
            {WORKFLOW.map(({ name, detail, icon: Icon }) => (
              <li key={name} className="site-reveal"><Icon aria-hidden /><div><h3>{name}</h3><p>{detail}</p></div></li>
            ))}
          </ol>
        </div>
      </SiteScene>
      <SiteScene chapter="quiet" className="site-chapter-section">
        <div className="site-wrap site-section">
          <div className="site-trust-panel site-reveal">
            <div className="site-section-heading">
              <ShieldCheck size={32} aria-hidden />
              <h2>Access follows the role</h2>
              <p>Workspace permissions control what can be queried, reviewed, and exported. The pilot runs on synthetic transaction data.</p>
            </div>
            <Link href="/security" className="site-button site-secondary">Explore security <ArrowRight size={17} aria-hidden /></Link>
          </div>
        </div>
      </SiteScene>
    </>
  );
}

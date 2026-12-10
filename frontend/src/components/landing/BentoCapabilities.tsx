import Link from "next/link";
import { ArrowUpRight, Check, Database, Layers3, ReceiptText, Sparkles } from "lucide-react";
import { SiteScene } from "./SiteScene";

export function BentoCapabilities() {
  return (
    <SiteScene chapter="analysis" className="site-chapter-section" labelledBy="capabilities">
      <div className="site-wrap site-section">
        <div className="site-section-heading site-reveal">
          <h2 id="capabilities">The work behind the answer</h2>
          <p>Ask in plain English, check the numbers, and see what was allowed to run.</p>
        </div>
        <div className="site-bento">
          <Link href="/features#copilot" className="site-feature site-feature-query site-reveal">
            <div className="site-feature-top"><Sparkles aria-hidden /><ArrowUpRight size={20} aria-hidden /></div>
            <h3>Copilot</h3>
            <p>Follow up on a metric, reporting period, or currency without starting the analysis over.</p>
            <div className="site-query-visual" aria-hidden>
              <div><Sparkles size={17} /> Show settled USD by week</div>
              <span>Settled volume</span><span>USD</span><span>Weekly</span>
              <div className="site-mini-chart"><i /><i /><i /><i /><i /></div>
            </div>
          </Link>
          <Link href="/features#verification" className="site-feature site-feature-receipt site-reveal">
            <div className="site-feature-top"><ReceiptText aria-hidden /><ArrowUpRight size={20} aria-hidden /></div>
            <h3>Execution receipts</h3>
            <p>See the sources, reporting window, execution time, and fingerprint behind a result.</p>
            <span className="site-visual-receipt" aria-hidden><Check size={15} /> Source and result recorded</span>
          </Link>
          <Link href="/features#workspaces" className="site-feature site-feature-roles site-reveal">
            <div className="site-feature-top"><Layers3 aria-hidden /><ArrowUpRight size={20} aria-hidden /></div>
            <h3>Role-based workspaces</h3>
            <p>Give finance, compliance, executives, and admins the views and controls their work requires.</p>
            <span className="site-role-lines" aria-hidden><Database size={16} /><i /><i /><i /></span>
          </Link>
        </div>
      </div>
    </SiteScene>
  );
}

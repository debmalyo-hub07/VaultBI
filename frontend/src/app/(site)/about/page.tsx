import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, ChartNoAxesCombined, ReceiptText, ShieldCheck } from "lucide-react";
import { ProductIntro } from "@/components/landing/ProductIntro";
import { SiteScene } from "@/components/landing/SiteScene";

export const metadata: Metadata = {
  title: "About VaultBI",
  description: "How VaultBI’s synthetic-data pilot supports finance reconciliation, compliance review, and executive reporting.",
};

const USE_CASES = [
  {
    id: "reconciliation", role: "Finance", title: "Reconcile a reporting week.",
    detail: "Compare settled captures and sales in one currency. Check the result rows and use the receipt to record the scope of the result you share.",
    href: "/#sample-analysis", link: "Explore the settlement sample", chapter: "analysis", icon: ReceiptText,
  },
  {
    id: "review", role: "Compliance", title: "Review exceptions with context.",
    detail: "Inspect permitted dispute and risk views. When an analysis needs review, an authorized reviewer can decide whether the request can run.",
    href: "/workflow#query-review", link: "See how review fits into the workflow", chapter: "receipt", icon: ShieldCheck,
  },
  {
    id: "reporting", role: "Executive reporting", title: "Compare eligible payment trends.",
    detail: "Review aggregate payment indicators within the role’s permitted views. Use the reporting periods and currencies to make the comparison clear.",
    href: "/features#workspaces", link: "Explore the four roles", chapter: "quiet", icon: ChartNoAxesCombined,
  },
] as const;

export default function AboutPage() {
  return (
    <>
      <ProductIntro title="Payment activity people can explain."
        description="VaultBI helps teams trace payment analysis to a source, reporting period, and exact figures. The private pilot lets teams evaluate that workflow with synthetic data.">
        <nav aria-label="On this page" className="site-jump-links">
          {USE_CASES.map(({ id, role }) => <a href={`#${id}`} key={id}>{role}</a>)}
        </nav>
      </ProductIntro>
      {USE_CASES.map(({ id, role, title, detail, href, link, chapter, icon: Icon }) => (
        <SiteScene key={id} id={id} chapter={chapter} className="site-chapter-section" labelledBy={`${id}-title`}>
          <div className="site-wrap site-section">
            <article className="site-about-card site-reveal">
              <div className="site-section-heading">
                <p className="site-sample-label">{role}</p>
                <h2 id={`${id}-title`}>{title}</h2>
                <p>{detail}</p>
                <Link className="site-text-link" href={href}>{link} <ArrowRight size={17} aria-hidden /></Link>
              </div>
              <div className="site-about-symbol" aria-hidden="true"><Icon size={44} strokeWidth={1.4} /></div>
            </article>
          </div>
        </SiteScene>
      ))}
    </>
  );
}

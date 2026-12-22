import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { SettlementSample } from "@/components/landing/SettlementSample";
import { SiteScene } from "@/components/landing/SiteScene";

export const metadata: Metadata = {
  title: "Finance demo | VaultBI",
  description: "Explore a synthetic settlement analysis from question to chart, result table, and sample execution receipt.",
};

export default function DemoPage() {
  return (
    <SiteScene chapter="analysis" className="site-sample-section" labelledBy="demo-title">
      <div className="site-wrap site-section site-detail-grid">
        <div className="site-section-heading">
          <h1 id="demo-title" className="text-4xl font-bold tracking-tight sm:text-5xl">Finance demo</h1>
          <p>Choose a settlement question, compare the chart with the exact amounts in the table, and open the sample receipt to check the reporting window and source.</p>
          <Link href="/workflow" className="site-text-link">See how a live analysis works <ArrowRight size={17} aria-hidden /></Link>
        </div>
        <SettlementSample showTable />
      </div>
    </SiteScene>
  );
}

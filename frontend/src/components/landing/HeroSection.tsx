"use client";

import Link from "next/link";
import { ArrowDown, ArrowRight } from "lucide-react";
import { HeroArtwork } from "./HeroArtwork";
import { SiteScene } from "./SiteScene";
import { latestSettlementSampleAmount, SettlementSample } from "./SettlementSample";

export function HeroSection() {
  return (
    <>
      <SiteScene className="site-hero" chapter="network" labelledBy="site-headline">
        <div className="site-wrap site-hero-grid">
          <div className="site-hero-copy">
            <span className="site-pilot-chip">Synthetic-data pilot</span>
            <h1 className="site-display" id="site-headline">
              <span>Payment</span>{" intelligence "}<em>you can trace.</em>
            </h1>
            <p>
              Ask about payment activity. See the figures, the data behind them, and what the execution receipt records.
            </p>
            <div className="site-hero-actions">
              <a href="#sample-analysis" className="site-button site-primary">Explore an analysis <ArrowRight size={17} aria-hidden /></a>
              <a href="#site-workflow" className="site-button site-secondary">See how it works <ArrowDown size={16} aria-hidden /></a>
            </div>
          </div>
          <HeroArtwork amount={latestSettlementSampleAmount} />
        </div>
      </SiteScene>
      <SiteScene chapter="analysis" id="sample-analysis" className="site-sample-section" labelledBy="sample-copilot-title">
        <div className="site-wrap site-section site-detail-grid">
          <div className="site-section-heading site-reveal">
            <h2 id="sample-copilot-title">Settlement explorer</h2>
            <p>Compare full November reporting weeks, then check the exact amounts and the sample receipt.</p>
            <Link href="/features#verification" className="site-text-link">See what a receipt records <ArrowRight size={17} aria-hidden /></Link>
          </div>
          <SettlementSample />
        </div>
      </SiteScene>
    </>
  );
}

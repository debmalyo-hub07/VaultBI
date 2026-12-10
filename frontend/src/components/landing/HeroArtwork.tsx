"use client";

import Image from "next/image";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { useSiteEffects } from "./SiteEffects";

const VaultCanvas = dynamic(() => import("./VaultCanvas"), { ssr: false });

export function HeroArtwork({ amount }: { amount: string }) {
  const { enabled } = useSiteEffects();
  const [posterLoaded, setPosterLoaded] = useState(false);
  const [canAnimate, setCanAnimate] = useState(false);

  useEffect(() => {
    if (!enabled || !posterLoaded) return;
    if (!("requestIdleCallback" in window)) {
      const timer = setTimeout(() => setCanAnimate(true), 200);
      return () => clearTimeout(timer);
    }
    const idle = window.requestIdleCallback(() => setCanAnimate(true));
    return () => window.cancelIdleCallback(idle);
  }, [enabled, posterLoaded]);

  return (
    <div className="site-artwork">
      <picture>
        <source media="(max-width: 38rem)" srcSet="/vaultbi-emblem-mobile.webp" />
        <Image
          className="site-artwork-still"
          src="/vaultbi-emblem.webp"
          alt=""
          width={616}
          height={483}
          loading="eager"
          fetchPriority="high"
          unoptimized
          onLoad={() => setPosterLoaded(true)}
          onError={() => setPosterLoaded(true)}
        />
      </picture>
      {enabled && canAnimate && <VaultCanvas />}
      <div className="site-artwork-note">
        <p>Settled volume · Latest full week</p>
        <strong className="font-mono tabular-nums">{amount}</strong>
        <p>Week ending Nov 29 · USD</p>
      </div>
    </div>
  );
}

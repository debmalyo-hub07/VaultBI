"use client";

import { useEffect, useRef } from "react";
import { useSiteEffects } from "./SiteEffects";
import { drawVaultEmblem } from "./vault-emblem";

export default function VaultCanvas() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const { enabled } = useSiteEffects();

  useEffect(() => {
    const canvas = canvasRef.current;
    const stage = canvas?.parentElement;
    if (!canvas || !stage || !enabled || !("ResizeObserver" in window) || !("IntersectionObserver" in window)) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const fine = window.matchMedia("(hover: hover) and (pointer: fine)");
    let width = 0;
    let height = 0;
    let frame = 0;
    let last = 0;
    let visible = false;
    let aimX = 0;
    let aimY = 0;
    let yaw = -.34;
    let pitch = .2;

    function tick(time: number) {
      if (!visible || document.hidden) { frame = 0; return; }
      if (time - last >= 1000 / 30) {
        last = time;
        yaw += (-.34 + aimX * .32 + Math.sin(time / 3200) * .075 - yaw) * .09;
        pitch += (.19 - aimY * .23 - pitch) * .10;
        drawVaultEmblem(context!, width, height, yaw, pitch, Math.sin(time / 1800) * 4);
        stage!.setAttribute("data-canvas-ready", "");
      }
      frame = requestAnimationFrame(tick);
    }
    function sync() {
      if (visible && !document.hidden && width && height) {
        if (!frame) frame = requestAnimationFrame(tick);
      } else if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
    }
    const size = new ResizeObserver(([entry]) => {
      ({ width, height } = entry.contentRect);
      if (!width || !height) return;
      const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      sync();
    });
    const viewport = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; sync(); });
    function point(event: PointerEvent) {
      if (!fine.matches || event.pointerType === "touch" || !visible) return;
      const bounds = stage!.getBoundingClientRect();
      aimX = (event.clientX - bounds.left) / bounds.width * 2 - 1;
      aimY = (event.clientY - bounds.top) / bounds.height * 2 - 1;
    }
    function clear() { aimX = 0; aimY = 0; }
    size.observe(stage);
    viewport.observe(stage);
    stage.addEventListener("pointermove", point, { passive: true });
    stage.addEventListener("pointerleave", clear);
    document.addEventListener("visibilitychange", sync);
    return () => {
      cancelAnimationFrame(frame);
      size.disconnect();
      viewport.disconnect();
      stage.removeAttribute("data-canvas-ready");
      stage.removeEventListener("pointermove", point);
      stage.removeEventListener("pointerleave", clear);
      document.removeEventListener("visibilitychange", sync);
    };
  }, [enabled]);

  return <canvas ref={canvasRef} className="site-artwork-canvas" aria-hidden="true" />;
}

"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useReducedMotion } from "motion/react";
import { usePathname } from "next/navigation";

const preferenceKey = "vaultbi-site-effects";
const SiteEffectsContext = createContext({ enabled: false, reduced: false, toggle: () => {} });
const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

export function useSiteEffects() {
  return useContext(SiteEffectsContext);
}

export function SiteEffects({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const pathname = usePathname();
  const prefersReducedMotion = useReducedMotion();
  const [paused, setPaused] = useState<boolean | null>(null);
  const reduced = paused !== null && Boolean(prefersReducedMotion);
  const enabled = paused === false && !reduced;
  const legal = pathname.startsWith("/legal/");

  useEffect(() => {
    try { setPaused(window.localStorage.getItem(preferenceKey) === "paused"); }
    catch { setPaused(false); }
  }, []);

  function toggle() {
    if (reduced) return;
    const next = enabled;
    setPaused(next);
    try { window.localStorage.setItem(preferenceKey, next ? "paused" : "active"); }
    catch { /* The current page can still use the chosen setting. */ }
  }

  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
    const scenes = Array.from(root.querySelectorAll<HTMLElement>("[data-site-chapter]"));
    const legalCopy = root.querySelector<HTMLElement>("[data-policy-copy]");
    const progressLine = root.querySelector<HTMLElement>("[data-policy-progress]");
    const legalSections = Array.from(legalCopy?.querySelectorAll<HTMLElement>("section[id]") ?? []);
    const legalLinks = root.querySelectorAll<HTMLAnchorElement>("[data-policy-toc] a");
    const chapterLinks = root.querySelectorAll<HTMLAnchorElement>(".site-jump-links a");
    let pointer: { x: number; y: number } | null = null;
    let lit: HTMLElement | null = null;
    let chapter: HTMLElement | null = null;
    let frame = 0;

    function clearLight() {
      if (!lit) return;
      for (const property of ["--light-on", "--drift-x", "--drift-y"]) lit.style.removeProperty(property);
      lit = null;
    }

    function paint() {
      frame = 0;
      if (document.hidden) return;
      const height = window.innerHeight;
      const line = height * .45;
      const next = scenes.find((scene) => {
        const rect = scene.getBoundingClientRect();
        return rect.top <= line && rect.bottom > line;
      }) ?? null;
      if (chapter !== next) {
        chapter?.removeAttribute("data-site-current");
        next?.setAttribute("data-site-current", "");
        chapter = next;
        for (const link of chapterLinks) {
          if (next?.id && link.hash === "#" + next.id) link.setAttribute("aria-current", "location");
          else link.removeAttribute("aria-current");
        }
      }

      if (legalCopy && progressLine) {
        const rect = legalCopy.getBoundingClientRect();
        const readable = Math.max(1, rect.height - height + 118);
        const progress = rect.top >= 92 ? 0 : rect.bottom <= height - 26 ? 1 : clamp((92 - rect.top) / readable, 0, 1);
        progressLine.style.setProperty("--policy-progress", progress.toFixed(3));
        let sectionId = legalSections[0]?.id;
        for (const section of legalSections) {
          if (section.getBoundingClientRect().top <= 126) sectionId = section.id;
        }
        for (const link of legalLinks) {
          if (link.hash === "#" + sectionId) link.setAttribute("aria-current", "location");
          else link.removeAttribute("aria-current");
        }
      }

      if (!enabled || !pointer || !finePointer.matches) {
        clearLight();
        return;
      }
      const hit = document.elementFromPoint(pointer.x, pointer.y);
      const scene = hit?.closest<HTMLElement>("[data-site-chapter]");
      if (!scene || hit?.closest("[data-policy-copy]") || (legal && scene.matches("footer"))) {
        clearLight();
        return;
      }
      if (lit !== scene) clearLight();
      const bounds = scene.getBoundingClientRect();
      const x = pointer.x - bounds.left;
      const y = pointer.y - bounds.top;
      scene.style.setProperty("--light-x", x + "px");
      scene.style.setProperty("--light-y", y + "px");
      scene.style.setProperty("--drift-x", clamp((x / bounds.width - .5) * 16, -8, 8) + "px");
      scene.style.setProperty("--drift-y", clamp((y / bounds.height - .5) * 16, -8, 8) + "px");
      scene.style.setProperty("--light-on", "1");
      lit = scene;
    }

    function requestPaint() {
      if (!frame && !document.hidden) frame = window.requestAnimationFrame(paint);
    }
    function onPointer(event: PointerEvent) {
      if (!enabled || !finePointer.matches || event.pointerType === "touch") return;
      pointer = { x: event.clientX, y: event.clientY };
      requestPaint();
    }
    function clearPointer() { pointer = null; clearLight(); }
    function onKey(event: KeyboardEvent) { if (event.key === "Tab") clearPointer(); }
    function onVisibility() {
      if (document.hidden) {
        clearPointer();
        window.cancelAnimationFrame(frame);
        frame = 0;
      } else requestPaint();
    }

    const reveal = enabled && "IntersectionObserver" in window
      ? new IntersectionObserver((entries, observer) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            entry.target.setAttribute("data-site-revealed", "");
            observer.unobserve(entry.target);
          }
        }, { rootMargin: "0px 0px -24px" })
      : null;
    if (reveal) {
      for (const element of root.querySelectorAll(".site-reveal:not([data-site-revealed])")) {
        if (legal && element.closest("footer")) continue;
        if (element.getBoundingClientRect().top < window.innerHeight * .82) {
          element.setAttribute("data-site-revealed", "initial");
        } else reveal.observe(element);
      }
    }
    requestPaint();
    window.addEventListener("scroll", requestPaint, { passive: true });
    window.addEventListener("resize", requestPaint);
    window.addEventListener("pointermove", onPointer, { passive: true });
    window.addEventListener("blur", clearPointer);
    window.addEventListener("keydown", onKey);
    document.documentElement.addEventListener("pointerleave", clearPointer);
    document.addEventListener("visibilitychange", onVisibility);
    finePointer.addEventListener("change", clearPointer);
    return () => {
      window.cancelAnimationFrame(frame);
      reveal?.disconnect();
      clearLight();
      chapter?.removeAttribute("data-site-current");
      window.removeEventListener("scroll", requestPaint);
      window.removeEventListener("resize", requestPaint);
      window.removeEventListener("pointermove", onPointer);
      window.removeEventListener("blur", clearPointer);
      window.removeEventListener("keydown", onKey);
      document.documentElement.removeEventListener("pointerleave", clearPointer);
      document.removeEventListener("visibilitychange", onVisibility);
      finePointer.removeEventListener("change", clearPointer);
    };
  }, [enabled, legal, pathname]);

  return (
    <SiteEffectsContext.Provider value={{ enabled, reduced, toggle }}>
      <div ref={ref} className="vault-site" data-site-effects={enabled ? "active" : "paused"}
        data-site-legal={legal ? "" : undefined}>
        {children}
      </div>
    </SiteEffectsContext.Provider>
  );
}

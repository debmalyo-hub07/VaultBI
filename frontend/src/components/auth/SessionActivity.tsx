"use client";

import { useEffect } from "react";
import { reloadSession } from "@/lib/auth-navigation";

export function SessionActivity({ admin = false, expectedRole }: { admin?: boolean; expectedRole?: string }) {
  useEffect(() => {
    let lastActivity = 0;
    let lastCheck = 0;
    let checkInFlight = false;
    const controller = new AbortController();
    const path = admin ? "/api/admin/auth/admin/activity" : "/api/proxy/auth/activity";
    const record = (event: Event) => {
      if (!event.isTrusted || document.visibilityState !== "visible" || Date.now() - lastActivity < 5 * 60_000) return;
      lastActivity = Date.now();
      void fetch(path, { method: "POST", cache: "no-store" })
        .then((response) => {
          if (controller.signal.aborted) return;
          if (response.status === 401 || response.status === 403) reloadSession();
          else if (!response.ok) lastActivity = 0;
        })
        .catch(() => { lastActivity = 0; });
    };
    // Reads alone do not count as activity or extend the idle window.
    const checkAccess = async () => {
      if (document.visibilityState !== "visible" || checkInFlight || Date.now() - lastCheck < 3000) return;
      checkInFlight = true;
      lastCheck = Date.now();
      try {
        const response = await fetch("/api/session", { cache: "no-store", signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 401 || response.status === 403) reloadSession();
        if (!response.ok) return;
        const { user, authenticated } = (await response.json()) as { authenticated?: boolean; user?: { role?: string } };
        if (controller.signal.aborted) return;
        if (authenticated === false || (expectedRole && user?.role && user.role !== expectedRole)) reloadSession();
      } catch {
        // Keep the current view during a transient backend or network outage.
      } finally {
        checkInFlight = false;
      }
    };
    const interval = admin ? undefined : window.setInterval(() => void checkAccess(), 30_000);
    if (!admin) {
      window.addEventListener("focus", checkAccess);
      document.addEventListener("visibilitychange", checkAccess);
    }
    window.addEventListener("pointerdown", record, { passive: true });
    window.addEventListener("keydown", record);
    window.addEventListener("wheel", record, { passive: true });
    return () => {
      window.removeEventListener("pointerdown", record);
      window.removeEventListener("keydown", record);
      window.removeEventListener("wheel", record);
      window.removeEventListener("focus", checkAccess);
      document.removeEventListener("visibilitychange", checkAccess);
      window.clearInterval(interval);
      controller.abort();
    };
  }, [admin, expectedRole]);
  return null;
}

export function RestorePageSession() {
  useEffect(() => {
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) reloadSession();
    };
    window.addEventListener("pageshow", restore);
    return () => window.removeEventListener("pageshow", restore);
  }, []);
  return null;
}

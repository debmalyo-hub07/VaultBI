"use client";

import { useEffect } from "react";

export function SessionActivity({ admin = false }: { admin?: boolean }) {
  useEffect(() => {
    let lastActivity = 0;
    const path = admin ? "/api/admin/auth/admin/activity" : "/api/proxy/auth/activity";
    const record = (event: Event) => {
      if (!event.isTrusted || document.visibilityState !== "visible" || Date.now() - lastActivity < 5 * 60_000) return;
      lastActivity = Date.now();
      void fetch(path, { method: "POST", cache: "no-store" })
        .then((response) => {
          if (response.status === 401 || response.status === 403) window.location.reload();
          else if (!response.ok) lastActivity = 0;
        })
        .catch(() => { lastActivity = 0; });
    };
    window.addEventListener("pointerdown", record, { passive: true });
    window.addEventListener("keydown", record);
    window.addEventListener("wheel", record, { passive: true });
    return () => {
      window.removeEventListener("pointerdown", record);
      window.removeEventListener("keydown", record);
      window.removeEventListener("wheel", record);
    };
  }, [admin]);
  return null;
}

export function RestorePageSession() {
  useEffect(() => {
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) window.location.reload();
    };
    window.addEventListener("pageshow", restore);
    return () => window.removeEventListener("pageshow", restore);
  }, []);
  return null;
}

"use client";

import { useEffect } from "react";

/**
 * Registers the lightweight RadioPilot AI service worker for PWA installability
 * and static shell caching while leaving live API, WebSocket, and audio streams untouched.
 */
export default function PwaRegistrar() {
  useEffect(() => {
    if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
    if (process.env.NODE_ENV !== "production") return;

    const register = () => {
      navigator.serviceWorker
        .register("/sw.js", { scope: "/" })
        .catch(() => {
          // Non-blocking fallback when service workers are disabled or unavailable
        });
    };

    if (document.readyState === "complete") {
      register();
      return;
    }
    window.addEventListener("load", register, { once: true });
    return () => window.removeEventListener("load", register);
  }, []);

  return null;
}

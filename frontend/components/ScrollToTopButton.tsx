"use client";

import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ArrowUp } from "lucide-react";

const SHOW_SCROLL_THRESHOLD_PX = 240;
const RING_RADIUS = 21;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

/**
 * Automatic floating scroll-to-top button matching RadioPilot AI's 3D liquid glass chrome.
 * Appears automatically when the user scrolls down any page and smoothly returns to the top.
 */
export default function ScrollToTopButton() {
  const pathname = usePathname();
  const [visible, setVisible] = useState(false);
  const [progress, setProgress] = useState(0);

  const syncScrollState = useCallback(() => {
    if (typeof window === "undefined") return;
    const scrollY = window.scrollY || document.documentElement.scrollTop || 0;
    const maxScroll = Math.max(
      0,
      document.documentElement.scrollHeight - window.innerHeight,
    );
    setVisible(scrollY > SHOW_SCROLL_THRESHOLD_PX);
    setProgress(maxScroll > 0 ? Math.min(1, Math.max(0, scrollY / maxScroll)) : 0);
  }, []);

  useEffect(() => {
    syncScrollState();
    let frameId: number | null = null;
    const onScrollOrResize = () => {
      if (frameId !== null) return;
      frameId = window.requestAnimationFrame(() => {
        frameId = null;
        syncScrollState();
      });
    };

    window.addEventListener("scroll", onScrollOrResize, { passive: true });
    window.addEventListener("resize", onScrollOrResize, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScrollOrResize);
      window.removeEventListener("resize", onScrollOrResize);
      if (frameId !== null) {
        window.cancelAnimationFrame(frameId);
      }
    };
  }, [pathname, syncScrollState]);

  const scrollToTop = () => {
    if (typeof window === "undefined") return;
    const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({
      top: 0,
      behavior: prefersReducedMotion ? "auto" : "smooth",
    });
  };

  const strokeOffset = RING_CIRCUMFERENCE * (1 - progress);

  return (
    <div
      className={`fixed bottom-6 right-6 z-40 transition-all duration-300 print:hidden ${
        visible
          ? "translate-y-0 scale-100 opacity-100 pointer-events-auto"
          : "translate-y-4 scale-90 opacity-0 pointer-events-none"
      }`}
    >
      <button
        type="button"
        onClick={scrollToTop}
        aria-label="Scroll back to top"
        title="Back to top"
        aria-hidden={!visible}
        tabIndex={visible ? 0 : -1}
        className="glass-capsule-bar liquid-shimmer group relative grid h-12 w-12 place-items-center rounded-full text-slate-100 hover:border-[#00CEC8]/65 hover:text-[#00CEC8] hover:shadow-[0_0_26px_rgba(0,206,200,0.38)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/85"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 48 48"
          className="pointer-events-none absolute inset-0 h-full w-full -rotate-90"
        >
          <circle
            cx="24"
            cy="24"
            r={RING_RADIUS}
            fill="none"
            stroke="rgba(255, 255, 255, 0.14)"
            strokeWidth="2"
          />
          <circle
            cx="24"
            cy="24"
            r={RING_RADIUS}
            fill="none"
            stroke="#00CEC8"
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeDasharray={RING_CIRCUMFERENCE}
            strokeDashoffset={strokeOffset}
            className="transition-[stroke-dashoffset] duration-150 ease-out"
          />
        </svg>
        <ArrowUp
          size={18}
          aria-hidden="true"
          className="relative z-10 transition-transform duration-200 group-hover:-translate-y-0.5"
        />
      </button>
    </div>
  );
}

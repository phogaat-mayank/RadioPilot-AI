"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  ArrowUpRight,
  CalendarClock,
  FileText,
  Github,
  Headphones,
  Info,
  Linkedin,
  ListMusic,
  Mail,
  MessageSquarePlus,
  Music2,
  Radio,
  ShieldCheck,
  Sparkles,
  UserCheck,
  UserPlus,
  X,
  type LucideIcon,
} from "lucide-react";

export type RadioPilotView = "auth" | "listener" | "operator";
export type RadioPilotNavTarget =
  | "dashboard"
  | "queries"
  | "library"
  | "playlists"
  | "scheduler"
  | "ai"
  | "login"
  | "register"
  | "listener-live"
  | "listener-request"
  | "listener-queries";

type ModalTopic = "features";

const PENDING_NAV_STORAGE_KEY = "radiopilot_pending_nav";

type FooterNavEntry =
  | {
      kind: "route";
      label: string;
      href: string;
      navTarget: RadioPilotNavTarget;
      hashId?: string;
      icon: LucideIcon;
      title?: string;
    }
  | {
      kind: "page";
      label: string;
      href: string;
      icon: LucideIcon;
      title: string;
    }
  | {
      kind: "external";
      label: string;
      href: string;
      external?: boolean;
      icon: LucideIcon;
      title: string;
    }
  | {
      kind: "group";
      label: string;
      icon: LucideIcon;
      links: readonly {
        label: string;
        href: string;
        title: string;
      }[];
    }
  | {
      kind: "modal";
      label: string;
      modal: ModalTopic;
      icon: LucideIcon;
      title: string;
    };

export const RADIOPILOT_NAVIGATE_EVENT = "radiopilot-navigate";
export const RADIOPILOT_VIEW_EVENT = "radiopilot-view-change";

const GITHUB_REPO_URL = "https://github.com/phogaat-mayank/RadioPilot-AI";
const CONTACT_EMAIL = "radiopilotai@gmail.com";
const CONTACT_MAILTO = `mailto:${CONTACT_EMAIL}`;
const MAYANK_LINKEDIN_URL = "https://www.linkedin.com/in/mayankphogaat/";
const AMAN_LINKEDIN_URL = "https://www.linkedin.com/in/amanchauhan1/";

const PLATFORM_BY_VIEW: Record<RadioPilotView, { heading: string; items: readonly FooterNavEntry[] }> = {
  operator: {
    heading: "Platform",
    items: [
      {
        kind: "route",
        label: "Studio Console",
        href: "/",
        navTarget: "dashboard",
        icon: Radio,
        title: "Return to Studio Console overview",
      },
      {
        kind: "route",
        label: "AI Autopilot",
        href: "/#ai-console-section",
        navTarget: "ai",
        hashId: "ai-console-section",
        icon: Sparkles,
        title: "Jump to NOVA AI & Autopilot console",
      },
      {
        kind: "route",
        label: "Music Library",
        href: "/#operations-section",
        navTarget: "library",
        hashId: "operations-section",
        icon: Music2,
        title: "Open Music Library tab",
      },
      {
        kind: "route",
        label: "Broadcast Scheduler",
        href: "/#operations-section",
        navTarget: "scheduler",
        hashId: "operations-section",
        icon: CalendarClock,
        title: "Open Broadcast Scheduler tab",
      },
    ],
  },
  listener: {
    heading: "Listener Lounge",
    items: [
      {
        kind: "route",
        label: "Live Broadcast",
        href: "/#listener-live-section",
        navTarget: "listener-live",
        hashId: "listener-live-section",
        icon: Headphones,
        title: "Jump to live broadcast stream player",
      },
      {
        kind: "route",
        label: "NOVA AI Host",
        href: "/#ai-console-section",
        navTarget: "ai",
        hashId: "ai-console-section",
        icon: Sparkles,
        title: "Chat with NOVA AI host",
      },
      {
        kind: "route",
        label: "Song Request",
        href: "/#listener-request-section",
        navTarget: "listener-request",
        hashId: "listener-request-section",
        icon: MessageSquarePlus,
        title: "Send a song request or query to the studio",
      },
      {
        kind: "route",
        label: "My Queries",
        href: "/#listener-queries-section",
        navTarget: "listener-queries",
        hashId: "listener-queries-section",
        icon: ListMusic,
        title: "View your queries and studio admin replies",
      },
    ],
  },
  auth: {
    heading: "Platform",
    items: [
      {
        kind: "route",
        label: "Sign In",
        href: "/#auth-panel",
        navTarget: "login",
        hashId: "auth-panel",
        icon: UserCheck,
        title: "Open station sign-in form",
      },
      {
        kind: "route",
        label: "Create Account",
        href: "/#auth-panel",
        navTarget: "register",
        hashId: "auth-panel",
        icon: UserPlus,
        title: "Create a listener account",
      },
      {
        kind: "modal",
        label: "Broadcast Features",
        modal: "features",
        icon: Sparkles,
        title: "Explore Autopilot, NOVA AI & live broadcasting features",
      },
      {
        kind: "page",
        label: "About RadioPilot",
        href: "/about",
        icon: Radio,
        title: "Learn how RadioPilot AI automates broadcasting",
      },
    ],
  },
};

const RESOURCE_ITEMS: readonly FooterNavEntry[] = [
  {
    kind: "page",
    label: "About RadioPilot",
    href: "/about",
    icon: Info,
    title: "About the RadioPilot AI broadcast platform",
  },
  {
    kind: "page",
    label: "Music Library",
    href: "/library",
    icon: Music2,
    title: "Browse the live read-only station music library",
  },
  {
    kind: "page",
    label: "Privacy Policy",
    href: "/privacy",
    icon: ShieldCheck,
    title: "Read the RadioPilot AI Privacy Policy",
  },
  {
    kind: "page",
    label: "Terms & Conditions",
    href: "/terms",
    icon: FileText,
    title: "Read the RadioPilot AI Terms & Conditions",
  },
];

const CONNECT_ITEMS: readonly FooterNavEntry[] = [
  {
    kind: "external",
    label: "GitHub",
    href: GITHUB_REPO_URL,
    external: true,
    icon: Github,
    title: "RadioPilot AI on GitHub",
  },
  {
    kind: "group",
    label: "LinkedIn",
    icon: Linkedin,
    links: [
      {
        label: "Mayank Phogaat",
        href: MAYANK_LINKEDIN_URL,
        title: "Mayank Phogaat on LinkedIn",
      },
      {
        label: "Aman Chauhan",
        href: AMAN_LINKEDIN_URL,
        title: "Aman Chauhan on LinkedIn",
      },
    ],
  },
  {
    kind: "external",
    label: CONTACT_EMAIL,
    href: CONTACT_MAILTO,
    external: false,
    icon: Mail,
    title: `Send email to ${CONTACT_EMAIL}`,
  },
];

const MODAL_CONTENT: Record<
  ModalTopic,
  { title: string; subtitle: string; icon: LucideIcon; points: readonly string[] }
> = {
  features: {
    title: "Broadcast Features",
    subtitle: "Intelligent automation built for continuous air",
    icon: Sparkles,
    points: [
      "Continuous Live Sync & Autopilot: Keeps music flowing seamlessly with instant manual/autopilot transitions and zero dead-air gaps.",
      "Bilingual NOVA RJ Co-Host: Conversational AI host fluent in English and natural conversational Hindi, paired with studio voice playback.",
      "Live Listener Interaction: Real-time request queue linking Listener Lounge song requests straight to the Station Admin dashboard.",
    ],
  },
};

function SectionHeading({ title }: { title: string }) {
  return (
    <div className="mb-3.5 flex items-center gap-2">
      <span
        aria-hidden="true"
        className="h-1.5 w-3.5 rounded-full bg-gradient-to-r from-[#00CEC8] to-sky-400 shadow-[0_0_10px_rgba(0,206,200,0.6)]"
      />
      <h2 className="text-[11px] font-bold uppercase tracking-[0.14em] text-slate-200">{title}</h2>
    </div>
  );
}

/**
 * Role-aware broadcast studio footer matching RadioPilot AI's frosted-glass aesthetic.
 * Automatically aligns quick navigation links to the active workspace view (Operator, Listener,
 * or Sign-In) and links directly to dedicated About, Music Library, Privacy Policy, and Terms & Conditions pages.
 */
export default function SiteFooter() {
  const pathname = usePathname();
  const [view, setView] = useState<RadioPilotView>("auth");
  const [activeModal, setActiveModal] = useState<ModalTopic | null>(null);

  const scrollToTarget = useCallback((navTarget: RadioPilotNavTarget, hashId?: string) => {
    if (typeof window === "undefined") return;
    window.dispatchEvent(new CustomEvent(RADIOPILOT_NAVIGATE_EVENT, { detail: navTarget }));

    if (navTarget === "dashboard" && !hashId) {
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }

    if (hashId) {
      window.requestAnimationFrame(() => {
        const el = document.getElementById(hashId);
        if (el) {
          el.scrollIntoView({ behavior: "smooth", block: "start" });
        } else {
          window.scrollTo({ top: 0, behavior: "smooth" });
        }
      });
    }
  }, []);

  useEffect(() => {
    const consumePendingNav = (activeView: RadioPilotView) => {
      if (typeof window === "undefined" || pathname !== "/") return;
      const rawPending = window.sessionStorage.getItem(PENDING_NAV_STORAGE_KEY);
      if (!rawPending) return;
      try {
        const pending = JSON.parse(rawPending) as {
          navTarget: RadioPilotNavTarget;
          hashId?: string;
        };
        const isAuthTarget = pending.navTarget === "login" || pending.navTarget === "register";
        // Wait until page.tsx hydrates out of initial "auth" state before jumping to operator/listener tabs
        if (!isAuthTarget && activeView === "auth") {
          return;
        }
        window.sessionStorage.removeItem(PENDING_NAV_STORAGE_KEY);
        window.setTimeout(() => {
          scrollToTarget(pending.navTarget, pending.hashId);
        }, 40);
      } catch {
        window.sessionStorage.removeItem(PENDING_NAV_STORAGE_KEY);
      }
    };

    const syncViewFromDom = () => {
      const domView = document.documentElement.dataset.radiopilotView;
      if (domView === "operator" || domView === "listener" || domView === "auth") {
        setView(domView);
        consumePendingNav(domView);
      }
    };

    const handleViewChange = (event: Event) => {
      const nextView = (event as CustomEvent<RadioPilotView>).detail;
      if (nextView === "operator" || nextView === "listener" || nextView === "auth") {
        setView(nextView);
        consumePendingNav(nextView);
      }
    };

    syncViewFromDom();
    window.addEventListener(RADIOPILOT_VIEW_EVENT, handleViewChange);
    return () => {
      window.removeEventListener(RADIOPILOT_VIEW_EVENT, handleViewChange);
    };
  }, [pathname, scrollToTarget]);

  useEffect(() => {
    if (!activeModal) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setActiveModal(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeModal]);

  const renderEntry = (item: FooterNavEntry) => {
    const Icon = item.icon;
    const rowClasses =
      "group flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 -mx-2.5 text-left text-sm text-slate-300 transition-all duration-200 hover:!translate-y-0 hover:bg-white/[0.06] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80";
    const iconBoxClasses =
      "grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-white/10 bg-white/[0.04] text-slate-300 transition-all duration-200 group-hover:border-[#00CEC8]/45 group-hover:bg-[#00CEC8]/15 group-hover:text-[#00CEC8] group-hover:shadow-[0_0_12px_rgba(0,206,200,0.22)]";

    if (item.kind === "route") {
      return (
        <Link
          href={item.href}
          title={item.title}
          onClick={(event) => {
            if (typeof window !== "undefined") {
              if (pathname === "/") {
                event.preventDefault();
                scrollToTarget(item.navTarget, item.hashId);
              } else {
                window.sessionStorage.setItem(
                  PENDING_NAV_STORAGE_KEY,
                  JSON.stringify({ navTarget: item.navTarget, hashId: item.hashId }),
                );
              }
            }
          }}
          className={rowClasses}
        >
          <span className="flex min-w-0 items-center gap-2.5">
            <span className={iconBoxClasses}>
              <Icon size={14} />
            </span>
            <span className="truncate font-medium transition-transform duration-200 group-hover:translate-x-0.5">
              {item.label}
            </span>
          </span>
          <ArrowUpRight
            size={13}
            aria-hidden="true"
            className="shrink-0 text-[#00CEC8] opacity-0 -translate-x-1 transition-all duration-200 group-hover:translate-x-0 group-hover:opacity-100"
          />
        </Link>
      );
    }

    if (item.kind === "page") {
      const active = pathname === item.href;
      return (
        <Link
          href={item.href}
          title={item.title}
          aria-current={active ? "page" : undefined}
          className={
            active
              ? `${rowClasses} bg-white/[0.07] text-[#00CEC8]`
              : rowClasses
          }
        >
          <span className="flex min-w-0 items-center gap-2.5">
            <span
              className={
                active
                  ? "grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-[#00CEC8]/50 bg-[#00CEC8]/15 text-[#00CEC8]"
                  : iconBoxClasses
              }
            >
              <Icon size={14} />
            </span>
            <span className="truncate font-medium transition-transform duration-200 group-hover:translate-x-0.5">
              {item.label}
            </span>
          </span>
          <ArrowUpRight
            size={13}
            aria-hidden="true"
            className={
              active
                ? "shrink-0 text-[#00CEC8] opacity-100"
                : "shrink-0 text-[#00CEC8] opacity-0 -translate-x-1 transition-all duration-200 group-hover:translate-x-0 group-hover:opacity-100"
            }
          />
        </Link>
      );
    }

    if (item.kind === "modal") {
      return (
        <button
          type="button"
          title={item.title}
          onClick={() => setActiveModal(item.modal)}
          className={rowClasses}
        >
          <span className="flex min-w-0 items-center gap-2.5">
            <span className={iconBoxClasses}>
              <Icon size={14} />
            </span>
            <span className="truncate font-medium transition-transform duration-200 group-hover:translate-x-0.5">
              {item.label}
            </span>
          </span>
          <ArrowUpRight
            size={13}
            aria-hidden="true"
            className="shrink-0 text-[#00CEC8] opacity-0 -translate-x-1 transition-all duration-200 group-hover:translate-x-0 group-hover:opacity-100"
          />
        </button>
      );
    }

    if (item.kind === "group") {
      return (
        <div className="-mx-2.5 rounded-xl border border-white/10 bg-white/[0.03] px-2.5 py-2">
          <div className="flex items-center gap-2.5 text-sm font-medium text-slate-200">
            <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-[#00CEC8]/35 bg-[#00CEC8]/12 text-[#00CEC8]">
              <Icon size={14} />
            </span>
            <span>{item.label}</span>
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5 pl-[38px]">
            {item.links.map((profile) => (
              <a
                key={profile.href}
                href={profile.href}
                target="_blank"
                rel="noopener noreferrer"
                title={profile.title}
                className="group/chip inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-300 transition-all duration-200 hover:border-[#00CEC8]/50 hover:bg-[#00CEC8]/15 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80"
              >
                <span>{profile.label}</span>
                <ArrowUpRight
                  size={11}
                  aria-hidden="true"
                  className="text-[#00CEC8] opacity-70 transition-transform duration-200 group-hover/chip:-translate-y-0.5 group-hover/chip:translate-x-0.5 group-hover/chip:opacity-100"
                />
              </a>
            ))}
          </div>
        </div>
      );
    }

    return (
      <a
        href={item.href}
        target={item.external ? "_blank" : undefined}
        rel={item.external ? "noopener noreferrer" : undefined}
        title={item.title}
        className={rowClasses}
      >
        <span className="flex min-w-0 items-center gap-2.5">
          <span className={iconBoxClasses}>
            <Icon size={14} />
          </span>
          <span className="truncate font-medium transition-transform duration-200 group-hover:translate-x-0.5">
            {item.label}
          </span>
        </span>
        <ArrowUpRight
          size={13}
          aria-hidden="true"
          className="shrink-0 text-[#00CEC8] opacity-55 transition-all duration-200 group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:opacity-100"
        />
      </a>
    );
  };

  const platformConfig = PLATFORM_BY_VIEW[view];
  const modalDetails = activeModal ? MODAL_CONTENT[activeModal] : null;
  const ModalIcon = modalDetails?.icon;

  return (
    <>
      <footer
        aria-label="RadioPilot AI site footer"
        className="relative z-10 w-full px-4 pb-6 pt-1 md:px-8 md:pb-8"
      >
        <div className="panel relative mx-auto max-w-7xl overflow-hidden px-6 py-7 md:px-9 md:py-9">
          {/* Signature RadioPilot Broadcast Accent Strip & Subtle Studio Glow */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-transparent via-[#00CEC8]/85 via-55% to-[#FF9C5F]/65 opacity-80"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -left-24 -top-24 h-64 w-64 rounded-full bg-[#00CEC8]/[0.13] blur-3xl"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-24 -right-24 h-64 w-64 rounded-full bg-sky-400/[0.11] blur-3xl"
          />

          {/* Main Asymmetric Grid: Rich Brand Identity + 3 Harmonized Link Columns */}
          <div className="relative grid grid-cols-1 gap-8 sm:grid-cols-2 lg:grid-cols-[1.45fr_1fr_1fr_1.05fr]">
            {/* Brand Identity */}
            <div className="flex flex-col justify-between gap-5">
              <div className="space-y-3.5">
                <div className="flex flex-wrap items-center gap-3">
                  <Link
                    href="/"
                    onClick={(event) => {
                      if (typeof window !== "undefined" && pathname === "/") {
                        event.preventDefault();
                        scrollToTarget(view === "listener" ? "listener-live" : "dashboard");
                      }
                    }}
                    className="group inline-flex items-center gap-3 rounded-2xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80 focus-visible:ring-offset-2 focus-visible:ring-offset-[#06080d]"
                  >
                    <span className="grid h-11 w-11 shrink-0 place-items-center rounded-2xl border border-[#00CEC8]/45 bg-[#00CEC8]/15 text-[#00CEC8] shadow-[0_0_24px_rgba(0,206,200,0.28)] transition-transform duration-300 group-hover:scale-105">
                      <Radio size={21} />
                    </span>
                    <span className="text-lg font-extrabold tracking-tight text-white transition-colors group-hover:text-[#00CEC8]">
                      RadioPilot AI
                    </span>
                  </Link>

                  <span className="inline-flex items-center gap-1.5 rounded-full border border-[#00CEC8]/30 bg-[#00CEC8]/10 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-[#00CEC8]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#00CEC8] shadow-[0_0_8px_#00CEC8] motion-safe:animate-pulse" />
                    On Air Studio
                  </span>
                </div>

                <div className="space-y-1.5">
                  <p className="text-sm font-semibold tracking-wide text-[#00CEC8]">
                    Autonomous Radio. Intelligent Broadcasting.
                  </p>
                  <p className="max-w-sm text-xs leading-relaxed text-slate-300/90">
                    Your station. Your sound. Powered by intelligent automation.
                  </p>
                </div>
              </div>

              {/* Compact Frosted Signal Bar / Quick Reach */}
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <a
                  href={GITHUB_REPO_URL}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="glass-capsule inline-flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-semibold text-slate-200 transition hover:border-[#00CEC8]/45 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80"
                >
                  <Github size={13} className="text-[#00CEC8]" />
                  <span>GitHub</span>
                </a>
                <a
                  href={CONTACT_MAILTO}
                  className="glass-capsule inline-flex items-center gap-1.5 px-3 py-1.5 text-[11px] font-semibold text-slate-200 transition hover:border-[#00CEC8]/45 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80"
                >
                  <Mail size={13} className="text-[#FF9C5F]" />
                  <span>{CONTACT_EMAIL}</span>
                </a>
              </div>
            </div>

            {/* Platform / Role-Aware Station Quick Jump */}
            <nav aria-label={`${platformConfig.heading} navigation`}>
              <SectionHeading title={platformConfig.heading} />
              <ul className="space-y-1.5">
                {platformConfig.items.map((item) => (
                  <li key={item.label}>{renderEntry(item)}</li>
                ))}
              </ul>
            </nav>

            {/* Resources */}
            <nav aria-label="Resources navigation">
              <SectionHeading title="Resources" />
              <ul className="space-y-1.5">
                {RESOURCE_ITEMS.map((item) => (
                  <li key={item.label}>{renderEntry(item)}</li>
                ))}
              </ul>
            </nav>

            {/* Social Links / Connect */}
            <nav aria-label="Social links">
              <SectionHeading title="Social Links" />
              <ul className="space-y-1.5">
                {CONNECT_ITEMS.map((item) => (
                  <li key={item.label}>{renderEntry(item)}</li>
                ))}
              </ul>
            </nav>
          </div>

          {/* Bottom Legal & Copyright Bar */}
          <div className="relative mt-7 flex flex-col gap-3 border-t border-white/10 pt-5 text-xs text-slate-400 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <p className="font-medium text-slate-300">Copyright &copy; 2026 RadioPilot AI.</p>
              <span aria-hidden="true" className="hidden text-slate-600 sm:inline">
                &bull;
              </span>
              <span className="text-[11px] text-slate-400">
                Hybrid FM Broadcast &amp; NOVA AI Automation
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-5">
              <Link
                href="/about"
                aria-current={pathname === "/about" ? "page" : undefined}
                className={`inline-flex items-center gap-1.5 rounded-md px-1 py-0.5 text-xs font-medium transition-colors hover:!translate-y-0 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80 ${
                  pathname === "/about" ? "text-[#00CEC8]" : "text-slate-300"
                }`}
              >
                <Info size={13} aria-hidden="true" className="text-[#00CEC8]/80" />
                <span>About</span>
              </Link>
              <Link
                href="/library"
                aria-current={pathname === "/library" ? "page" : undefined}
                className={`inline-flex items-center gap-1.5 rounded-md px-1 py-0.5 text-xs font-medium transition-colors hover:!translate-y-0 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80 ${
                  pathname === "/library" ? "text-[#00CEC8]" : "text-slate-300"
                }`}
              >
                <Music2 size={13} aria-hidden="true" className="text-[#00CEC8]/80" />
                <span>Music Library</span>
              </Link>
              <Link
                href="/privacy"
                aria-current={pathname === "/privacy" ? "page" : undefined}
                className={`inline-flex items-center gap-1.5 rounded-md px-1 py-0.5 text-xs font-medium transition-colors hover:!translate-y-0 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80 ${
                  pathname === "/privacy" ? "text-[#00CEC8]" : "text-slate-300"
                }`}
              >
                <ShieldCheck size={13} aria-hidden="true" className="text-[#00CEC8]/80" />
                <span>Privacy Policy</span>
              </Link>
              <Link
                href="/terms"
                aria-current={pathname === "/terms" ? "page" : undefined}
                className={`inline-flex items-center gap-1.5 rounded-md px-1 py-0.5 text-xs font-medium transition-colors hover:!translate-y-0 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80 ${
                  pathname === "/terms" ? "text-[#00CEC8]" : "text-slate-300"
                }`}
              >
                <FileText size={13} aria-hidden="true" className="text-[#00CEC8]/80" />
                <span>Terms &amp; Conditions</span>
              </Link>
            </div>
          </div>
        </div>
      </footer>

      {/* Features Quick Preview Dialog */}
      {modalDetails && ModalIcon && (
        <div
          className="fixed inset-0 z-50 grid place-items-center bg-slate-950/75 p-4 backdrop-blur-md"
          role="dialog"
          aria-modal="true"
          aria-label={modalDetails.title}
          onClick={() => setActiveModal(null)}
        >
          <div
            className="panel relative w-full max-w-lg overflow-hidden p-6 md:p-7"
            onClick={(event) => event.stopPropagation()}
          >
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-transparent via-[#00CEC8]/85 to-[#FF9C5F]/70"
            />
            <div className="flex items-start justify-between gap-4 border-b border-white/10 pb-4">
              <div className="flex items-center gap-3">
                <div className="grid h-10 w-10 shrink-0 place-items-center rounded-2xl border border-[#00CEC8]/40 bg-[#00CEC8]/15 text-[#00CEC8]">
                  <ModalIcon size={19} />
                </div>
                <div>
                  <h3 className="text-base font-bold text-white">{modalDetails.title}</h3>
                  <p className="text-xs text-slate-400">{modalDetails.subtitle}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                aria-label={`Close ${modalDetails.title}`}
                className="glass-subcard grid h-9 w-9 shrink-0 place-items-center text-slate-300 hover:text-white"
              >
                <X size={16} />
              </button>
            </div>

            <ul className="mt-4 space-y-3">
              {modalDetails.points.map((point) => (
                <li
                  key={point}
                  className="glass-subcard flex items-start gap-2.5 p-3 text-xs leading-relaxed text-slate-200"
                >
                  <span
                    aria-hidden="true"
                    className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#00CEC8]"
                  />
                  <span>{point}</span>
                </li>
              ))}
            </ul>

            <div className="mt-5 flex items-center justify-between gap-3 border-t border-white/10 pt-4">
              <Link
                href="/about"
                onClick={() => setActiveModal(null)}
                className="inline-flex items-center gap-1 text-xs font-medium text-[#00CEC8] hover:underline"
              >
                <span>Open Full About Page</span>
                <ArrowUpRight size={12} aria-hidden="true" />
              </Link>
              <button
                type="button"
                onClick={() => setActiveModal(null)}
                className="rounded-xl bg-[#00CEC8] px-4 py-2 text-xs font-bold text-[#032023] hover:bg-[#00b5af] transition"
              >
                Done
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

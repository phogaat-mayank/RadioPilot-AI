"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode } from "react";
import { ArrowLeft, ArrowUpRight, FileText, Github, Info, Mail, Music2, Radio, ShieldCheck, type LucideIcon } from "lucide-react";
import StationClock from "./StationClock";

export type InfoPageSlug = "about" | "library" | "privacy" | "terms";

export interface InfoSectionCard {
  id?: string;
  title: string;
  summary: string;
  accent?: "turquoise" | "coral" | "cream";
  points: readonly string[];
}

export interface InfoStatChip {
  label: string;
  value: string;
}

type Props = {
  slug: InfoPageSlug;
  eyebrow: string;
  title: string;
  subtitle: string;
  description: string;
  updatedLabel: string;
  stats?: readonly InfoStatChip[];
  sections?: readonly InfoSectionCard[];
  children?: ReactNode;
};

const PAGE_TABS: readonly {
  slug: InfoPageSlug;
  href: string;
  label: string;
  icon: LucideIcon;
}[] = [
  { slug: "about", href: "/about", label: "About", icon: Info },
  { slug: "library", href: "/library", label: "Music Library", icon: Music2 },
  { slug: "privacy", href: "/privacy", label: "Privacy Policy", icon: ShieldCheck },
  { slug: "terms", href: "/terms", label: "Terms & Conditions", icon: FileText },
];

const HERO_ICONS: Record<InfoPageSlug, LucideIcon> = {
  about: Radio,
  library: Music2,
  privacy: ShieldCheck,
  terms: FileText,
};

const ACCENT_DOT_CLASSES: Record<NonNullable<InfoSectionCard["accent"]>, string> = {
  turquoise: "bg-[#00CEC8] shadow-[0_0_10px_rgba(0,206,200,0.65)]",
  coral: "bg-[#FF9C5F] shadow-[0_0_10px_rgba(255,156,95,0.65)]",
  cream: "bg-[#FCEFC3] shadow-[0_0_10px_rgba(252,239,195,0.55)]",
};

const CONTACT_EMAIL = "radiopilotai@gmail.com";
const GITHUB_REPO_URL = "https://github.com/phogaat-mayank/RadioPilot-AI";

/**
 * Shared frosted-glass layout shell for dedicated informational, catalog, and legal pages
 * (/about, /library, /privacy, /terms), matching RadioPilot AI's volumetric studio chrome.
 */
export default function InfoPageShell({
  slug,
  eyebrow,
  title,
  subtitle,
  description,
  updatedLabel,
  stats,
  sections,
  children,
}: Props) {
  const pathname = usePathname();
  const HeroIcon = HERO_ICONS[slug];

  return (
    <main className="mx-auto w-full max-w-7xl px-4 pb-10 pt-5 md:px-8 md:pt-8">
      {/* Top Studio Navigation Bar */}
      <header className="glass-capsule-bar mb-6 flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 md:px-6">
        <div className="flex flex-wrap items-center gap-3">
          <Link
            href="/"
            className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/[0.06] px-3.5 py-1.5 text-xs font-semibold text-slate-100 transition hover:border-[#00CEC8]/55 hover:bg-[#00CEC8]/15 hover:text-[#00CEC8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00CEC8]/80"
          >
            <ArrowLeft size={14} aria-hidden="true" />
            <span>Back to Studio</span>
          </Link>

          <Link
            href="/"
            className="hidden items-center gap-2 text-sm font-bold tracking-tight text-white hover:text-[#00CEC8] sm:inline-flex"
          >
            <span className="grid h-7 w-7 place-items-center rounded-xl border border-[#00CEC8]/40 bg-[#00CEC8]/15 text-[#00CEC8]">
              <Radio size={14} aria-hidden="true" />
            </span>
            <span>RadioPilot AI</span>
          </Link>
        </div>

        <nav aria-label="Studio information pages" className="flex flex-wrap items-center gap-1.5">
          {PAGE_TABS.map((tab) => {
            const TabIcon = tab.icon;
            const active = pathname === tab.href || slug === tab.slug;
            return (
              <Link
                key={tab.href}
                href={tab.href}
                aria-current={active ? "page" : undefined}
                className={
                  active
                    ? "glass-capsule-btn glass-capsule-btn-active inline-flex items-center gap-1.5"
                    : "glass-capsule-btn inline-flex items-center gap-1.5"
                }
              >
                <TabIcon size={13} aria-hidden="true" className={active ? "text-[#00CEC8]" : "text-slate-400"} />
                <span>{tab.label}</span>
              </Link>
            );
          })}
        </nav>

        <div className="hidden lg:block">
          <StationClock />
        </div>
      </header>

      {/* Hero Glass Panel */}
      <section className="panel relative mb-6 overflow-hidden px-6 py-7 md:px-10 md:py-9">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-transparent via-[#00CEC8]/85 via-55% to-[#FF9C5F]/75"
        />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-[#00CEC8]/[0.12] blur-3xl"
        />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -bottom-24 left-12 h-64 w-64 rounded-full bg-[#FF9C5F]/[0.10] blur-3xl"
        />

        <div className="relative flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
          <div className="max-w-3xl space-y-3.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="badge-turquoise">
                <HeroIcon size={13} aria-hidden="true" />
                <span>{eyebrow}</span>
              </span>
              <span className="glass-capsule px-3 py-1 text-[11px] font-medium text-slate-300">
                {updatedLabel}
              </span>
            </div>

            <div className="space-y-2">
              <h1 className="text-2xl font-extrabold tracking-tight text-white md:text-4xl">{title}</h1>
              <p className="text-sm font-semibold tracking-wide text-[#00CEC8] md:text-base">{subtitle}</p>
            </div>

            <p className="max-w-2xl text-sm leading-relaxed text-slate-300">{description}</p>
          </div>

          {stats && stats.length > 0 && (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:w-auto">
              {stats.map((item) => (
                <div key={item.label} className="glass-subcard min-w-[132px] px-4 py-3">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    {item.label}
                  </div>
                  <div className="mt-1 text-sm font-bold text-white">{item.value}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      {children}

      {/* Content Cards */}
      {sections && sections.length > 0 && (
        <section aria-label={`${title} details`} className="grid grid-cols-1 gap-5 md:grid-cols-2">
          {sections.map((section) => {
            const dotClass = ACCENT_DOT_CLASSES[section.accent ?? "turquoise"];
            return (
              <article key={section.title} id={section.id} className="glass-tile flex flex-col justify-between p-6">
                <div>
                  <div className="mb-3 flex items-center gap-2.5">
                    <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${dotClass}`} />
                    <h2 className="text-lg font-bold tracking-tight text-white">{section.title}</h2>
                  </div>
                  <p className="mb-4 text-xs leading-relaxed text-slate-300">{section.summary}</p>
                  <ul className="space-y-2.5">
                    {section.points.map((point) => (
                      <li
                        key={point}
                        className="glass-subcard flex items-start gap-2.5 px-3.5 py-2.5 text-xs leading-relaxed text-slate-200"
                      >
                        <span
                          aria-hidden="true"
                          className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#00CEC8]"
                        />
                        <span>{point}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </article>
            );
          })}
        </section>
      )}

      {/* Support & Direct Links Band */}
      <section className="glass-tile mt-6 flex flex-col gap-4 px-6 py-5 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <h2 className="text-sm font-bold text-white">Questions, Licensing, or Station Inquiries?</h2>
          <p className="text-xs text-slate-300">
            Reach the RadioPilot AI team directly or review source workflows on GitHub.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <a
            href={`mailto:${CONTACT_EMAIL}`}
            className="inline-flex items-center gap-2 rounded-xl bg-[#00CEC8] px-4 py-2 text-xs font-bold text-[#032023] transition hover:bg-[#00b5af]"
          >
            <Mail size={14} aria-hidden="true" />
            <span>{CONTACT_EMAIL}</span>
          </a>
          <a
            href={GITHUB_REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="glass-capsule inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold text-slate-200 transition hover:border-[#00CEC8]/45 hover:text-[#00CEC8]"
          >
            <Github size={14} aria-hidden="true" />
            <span>GitHub</span>
            <ArrowUpRight size={12} aria-hidden="true" />
          </a>
        </div>
      </section>
    </main>
  );
}

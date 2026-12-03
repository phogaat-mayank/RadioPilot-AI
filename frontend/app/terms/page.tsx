import type { Metadata } from "next";
import InfoPageShell, { type InfoSectionCard, type InfoStatChip } from "../../components/InfoPageShell";

export const metadata: Metadata = {
  title: "Terms & Conditions | RadioPilot AI",
  description:
    "Terms & Conditions governing station operator responsibilities, audio licensing, AI workflows, and listener conduct on RadioPilot AI.",
};

const TERMS_STATS: readonly InfoStatChip[] = [
  { label: "Audience Scope", value: "Operators & Listeners" },
  { label: "Content Control", value: "Station Admin Owned" },
  { label: "Support Contact", value: "radiopilotai@gmail.com" },
];

const TERMS_SECTIONS: readonly InfoSectionCard[] = [
  {
    id: "roles",
    title: "Access Roles & Acceptable Use",
    summary:
      "Use of the studio console and listener lounge is governed by role-based permissions and respectful conduct.",
    accent: "turquoise",
    points: [
      "Station Operators and Administrators are responsible for safeguarding credentials and restricting studio mutation endpoints to authorized personnel.",
      "Listeners may tune into live streams, react/upvote tracks, chat with NOVA, and submit legitimate song requests without attempting unauthorized control actions.",
      "Automated abuse, rate-limit evasion, or submission of unlawful, harassing, or malicious payloads via chat or upload forms is strictly prohibited.",
    ],
  },
  {
    id: "licensing",
    title: "Uploaded Media & Broadcast Licensing",
    summary:
      "Station operators retain sole responsibility for rights, clearances, and regional compliance for all aired media.",
    accent: "coral",
    points: [
      "Uploading MP3, WAV, OGG, M4A, or FLAC files confirms that the station holds all necessary public-performance, broadcast, and copyright permissions.",
      "RadioPilot AI provides playback, queue, and playlist orchestration software and does not grant third-party music distribution licenses.",
      "Operators must comply with local broadcasting regulations regarding news attribution, commercial scheduling, and audio content standards.",
    ],
  },
  {
    id: "ai-workflows",
    title: "AI Automation & Advisory Disclaimers",
    summary:
      "NOVA scripts, recommendations, and Autopilot decisions assist studio workflow while operators retain final broadcast authority.",
    accent: "cream",
    points: [
      "AI-generated RJ scripts, news bulletin summaries, and playlist selections may occasionally require editorial verification before or during broadcast.",
      "Live on-air playback state remains authoritative through the station PlaybackController; operators can pause, skip, reorder queues, or disable Autopilot at any time.",
      "Third-party AI, news feed, and voice providers operate under their own upstream availability and service rate limits.",
    ],
  },
  {
    id: "warranty",
    title: "Availability, Updates & Contact",
    summary:
      "General service terms, operational disclaimers, and support channels for deployment teams.",
    accent: "turquoise",
    points: [
      "The software is provided on an 'as is' and 'as available' basis; continuous uptime depends on local host infrastructure, network links, and upstream APIs.",
      "Station operators should maintain regular backups of database state and media libraries prior to container upgrades or configuration changes.",
      "Questions regarding these Terms & Conditions or licensing inquiries may be directed to radiopilotai@gmail.com.",
    ],
  },
];

export default function TermsPage() {
  return (
    <InfoPageShell
      slug="terms"
      eyebrow="Terms & Conditions"
      title="Terms & Broadcast Guidelines"
      subtitle="Clear responsibilities for station operators, automated workflows, and listeners."
      description="By accessing or operating a RadioPilot AI studio deployment or Listener Lounge session, you agree to the operational guidelines, content responsibilities, and service disclaimers outlined below."
      updatedLabel="Effective November 29, 2026"
      stats={TERMS_STATS}
      sections={TERMS_SECTIONS}
    />
  );
}

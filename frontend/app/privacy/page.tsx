import type { Metadata } from "next";
import InfoPageShell, { type InfoSectionCard, type InfoStatChip } from "../../components/InfoPageShell";

export const metadata: Metadata = {
  title: "Privacy Policy | RadioPilot AI",
  description:
    "Privacy Policy explaining browser storage, station database records, AI processing, and listener data handling in RadioPilot AI.",
};

const PRIVACY_STATS: readonly InfoStatChip[] = [
  { label: "Session Storage", value: "Browser JWTs + Clock Pref" },
  { label: "Station Records", value: "Deployment PostgreSQL" },
  { label: "Telemetry Policy", value: "No Third-Party Ad Trackers" },
];

const PRIVACY_SECTIONS: readonly InfoSectionCard[] = [
  {
    id: "storage",
    title: "Account & Browser Storage",
    summary:
      "Only essential authentication credentials and local studio UI preferences are stored in your browser.",
    accent: "turquoise",
    points: [
      "Access and refresh JSON Web Tokens (`radiopilot_token` and `radiopilot_refresh_token`) are kept in `localStorage` solely to keep your operator or listener session signed in.",
      "Display preferences such as your 12h/24h station clock toggle (`radiopilot_clock_24h`) and transient scroll state are saved locally on your device.",
      "Signing out immediately clears stored session tokens from your browser.",
    ],
  },
  {
    id: "station-data",
    title: "Station Database & Broadcast Activity",
    summary:
      "Interactive features store activity inside your deployment's station database so operators and listeners stay synchronized.",
    accent: "coral",
    points: [
      "Account records store your email, hashed credentials, and assigned role (`admin` / operator or `listener`) to enforce API and studio access permissions.",
      "Listener song requests, NOVA studio messages, admin replies, and Like/Fire/Upvote track reactions are saved to support live studio moderation and rotation analytics.",
      "Uploaded audio files, playlist compositions, queue actions, and scheduled events remain owned and managed within your deployed infrastructure.",
    ],
  },
  {
    id: "integrations",
    title: "External AI, Voice & News Services",
    summary:
      "Outbound network calls occur strictly for integrations configured by the station administrator.",
    accent: "cream",
    points: [
      "When LLM inference is enabled (such as Groq / LiteLLM providers), NOVA prompts and relevant conversational context are sent to generate responses or station actions.",
      "If ElevenLabs voice synthesis is configured, spoken RJ script text is transmitted to generate audio playback; otherwise browser speech synthesis may be used.",
      "Automated news bulletins query configured verified RSS news feeds; no personal listener profile is sold or shared for advertising.",
    ],
  },
  {
    id: "controls",
    title: "Data Retention & Contact",
    summary:
      "Station administrators control retention, backups, and access within their hosted environment.",
    accent: "turquoise",
    points: [
      "Administrators may remove tracks, clear queues, delete playlists/schedules, or purge station database records directly within their deployment.",
      "Listeners may request review or deletion of submitted account details and request history through their station administrator.",
      "For privacy questions or security reports related to RadioPilot AI, email radiopilotai@gmail.com.",
    ],
  },
];

export default function PrivacyPage() {
  return (
    <InfoPageShell
      slug="privacy"
      eyebrow="Privacy Policy"
      title="Privacy & Station Data Handling"
      subtitle="Transparent data stewardship for station operators and listeners."
      description="This Privacy Policy describes what information RadioPilot AI stores in your browser and station database, how configured AI and audio integrations process requests, and how operators retain control over station data."
      updatedLabel="Effective November 29, 2026"
      stats={PRIVACY_STATS}
      sections={PRIVACY_SECTIONS}
    />
  );
}

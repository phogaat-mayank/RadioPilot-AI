import type { Metadata } from "next";
import InfoPageShell, { type InfoSectionCard, type InfoStatChip } from "../../components/InfoPageShell";

export const metadata: Metadata = {
  title: "About | RadioPilot AI",
  description:
    "Learn how RadioPilot AI combines hybrid FM studio operations, Autopilot automation, NOVA AI co-hosting, and interactive listener lounges.",
};

const ABOUT_STATS: readonly InfoStatChip[] = [
  { label: "Broadcast Engine", value: "Hybrid Manual + Autopilot" },
  { label: "AI Co-Host", value: "NOVA (EN / Hindi)" },
  { label: "Listener Loop", value: "Live Sync & Upvotes" },
];

const ABOUT_SECTIONS: readonly InfoSectionCard[] = [
  {
    id: "overview",
    title: "Platform Mission & Architecture",
    summary:
      "RadioPilot AI brings continuous broadcast automation and human-like RJ personality together in a unified studio control room.",
    accent: "turquoise",
    points: [
      "Hybrid FM studio operations pairing manual RJ deck overrides, volume control, and instant track skipping with autonomous Autopilot scheduling.",
      "Deterministic PlaybackController maintains synchronized live state, live broadcast queue ordering, and seamless gap-free transitions.",
      "Clear role separation gives station operators complete catalog, playlist, and scheduling tools while listeners get a dedicated live lounge.",
    ],
  },
  {
    id: "capabilities",
    title: "NOVA AI & Intelligent Automation",
    summary:
      "Built for real-time radio programming across music curation, multilingual show hosting, and live news.",
    accent: "coral",
    points: [
      "NOVA acts as your energetic bilingual co-host and station commander across English and conversational Hindi, with optional voice playback.",
      "Automated playlist generation, artist separation, exclusion-based curation, and scheduled broadcast slots keep on-air rotations fresh.",
      "Hourly verified news bulletin workflows fetch live headlines, compose concise radio scripts, and inject on-air news breaks automatically.",
    ],
  },
  {
    id: "listener-lounge",
    title: "Interactive Listener Experience",
    summary:
      "Real-time feedback loops connect your audience straight to studio programming without interrupting live playback stability.",
    accent: "cream",
    points: [
      "Synchronized HTML audio streaming lets listeners hear the exact live station position and receive operator playback updates cleanly.",
      "Live Like and Fire track reactions plus upcoming-song upvotes feed engagement rankings that guide Autopilot recommendations.",
      "Built-in Listener Queries forward song requests and studio messages directly to operators and track admin responses inside My Queries.",
    ],
  },
  {
    id: "stack",
    title: "Engineering & Deployment Foundation",
    summary:
      "Designed as a resilient containerized web stack built for predictable studio reliability.",
    accent: "turquoise",
    points: [
      "FastAPI backend with async SQLAlchemy/PostgreSQL persistence, Redis-backed live state synchronization, and Celery worker scheduling.",
      "Next.js App Router frontend with bespoke 3D liquid-glass workspace panels, drag-and-drop Live Queue controls, and accessible navigation.",
      "Modular LLM gateway and TTS integrations support Groq cascading models, ElevenLabs voice output, and offline deterministic fallbacks.",
    ],
  },
];

export default function AboutPage() {
  return (
    <InfoPageShell
      slug="about"
      eyebrow="About RadioPilot AI"
      title="Autonomous Radio. Intelligent Broadcasting."
      subtitle="Hybrid FM studio automation built for continuous, interactive on-air programming."
      description="RadioPilot AI unifies live queue management, Autopilot rotations, synchronized listener streaming, verified news bulletins, and the NOVA conversational RJ studio into a single resilient platform."
      updatedLabel="Platform Overview • 2026 Release"
      stats={ABOUT_STATS}
      sections={ABOUT_SECTIONS}
    />
  );
}

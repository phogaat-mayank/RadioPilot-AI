import type { Metadata } from "next";
import ListenerLibraryView from "../../components/ListenerLibraryView";

export const metadata: Metadata = {
  title: "Music Library | RadioPilot AI",
  description:
    "Browse RadioPilot AI's live read-only station music library with real-time updates whenever tracks are added or removed.",
};

export default function LibraryPage() {
  return <ListenerLibraryView />;
}

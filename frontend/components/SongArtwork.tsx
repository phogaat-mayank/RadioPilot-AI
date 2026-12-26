"use client";

import { useEffect, useState } from "react";
import { Music2 } from "lucide-react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

// Remember songs without embedded artwork so re-renders never re-request 404s
const MISSING_ARTWORK_IDS = new Set<number>();

export function getSongArtworkUrl(songId: number): string {
  return `${API}/library/songs/${songId}/artwork`;
}

type Props = {
  songId: number | null | undefined;
  title?: string;
  size?: "sm" | "md" | "lg";
  className?: string;
};

const SIZE_CLASSES: Record<NonNullable<Props["size"]>, { box: string; icon: number; rounded: string }> = {
  sm: { box: "h-9 w-9", icon: 15, rounded: "rounded-lg" },
  md: { box: "h-12 w-12", icon: 18, rounded: "rounded-xl" },
  lg: { box: "h-20 w-20 sm:h-24 sm:w-24", icon: 28, rounded: "rounded-2xl" },
};

/**
 * Displays a song's extracted embedded album cover art with a smooth fade-in
 * and automatic fallback to a glassmorphic music emblem when no artwork exists.
 */
export default function SongArtwork({ songId, title, size = "md", className = "" }: Props) {
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(() => (songId ? MISSING_ARTWORK_IDS.has(songId) : true));

  useEffect(() => {
    setLoaded(false);
    setFailed(!songId || MISSING_ARTWORK_IDS.has(songId));
  }, [songId]);

  const { box, icon, rounded } = SIZE_CLASSES[size];
  const showImage = Boolean(songId) && !failed;

  return (
    <div
      className={`relative shrink-0 overflow-hidden border border-white/15 bg-gradient-to-br from-[#00CEC8]/20 via-slate-900/80 to-[#FF9C5F]/20 shadow-lg shadow-black/30 ${box} ${rounded} ${className}`}
    >
      <div className="absolute inset-0 grid place-items-center text-slate-300/75" aria-hidden="true">
        <Music2 size={icon} />
      </div>
      {showImage && songId !== null && songId !== undefined && (
        <img
          key={songId}
          src={getSongArtworkUrl(songId)}
          alt={title ? `${title} album cover` : "Album cover"}
          loading="lazy"
          decoding="async"
          onLoad={() => setLoaded(true)}
          onError={() => {
            MISSING_ARTWORK_IDS.add(songId);
            setFailed(true);
            setLoaded(false);
          }}
          className={`absolute inset-0 h-full w-full object-cover transition-opacity duration-300 ${
            loaded ? "opacity-100" : "opacity-0"
          }`}
        />
      )}
    </div>
  );
}

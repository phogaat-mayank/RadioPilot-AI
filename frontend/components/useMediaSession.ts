"use client";

import { useEffect, useRef, type RefObject } from "react";
import { getSongArtworkUrl } from "./SongArtwork";

type MediaSessionStation = {
  status: string;
  mode?: string;
  current_song: { id: number; duration_seconds: number; title?: string; artist?: string } | null;
  news_broadcasting?: boolean;
  ad_broadcasting?: boolean;
  current_ad?: { id: number; name: string; spot_index: number; total_spots: number } | null;
} | null;

type UseMediaSessionOptions = {
  audioRef: RefObject<HTMLAudioElement | null>;
  station: MediaSessionStation;
  hasActiveUrl: boolean;
  isPlaying: boolean;
  playbackRate: number;
  isOperator: boolean;
  onPlay: () => void;
  onPause: () => void;
  onStop: () => void;
  onNext?: () => void;
  onPrevious?: () => void;
};

function buildFallbackArtwork(): MediaImage[] {
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  return [
    { src: `${origin}/icons/icon-192.png`, sizes: "192x192", type: "image/png" },
    { src: `${origin}/icons/icon-512.png`, sizes: "512x512", type: "image/png" },
  ];
}

function safeSetActionHandler(
  action: MediaSessionAction,
  handler: MediaSessionActionHandler | null
): void {
  try {
    navigator.mediaSession.setActionHandler(action, handler);
  } catch {
    // Some browsers do not support every MediaSession action
  }
}

/**
 * Syncs live track/news metadata, playback state, position state, and lock-screen
 * or Bluetooth media button controls via the standard Media Session API.
 */
export function useMediaSession({
  audioRef,
  station,
  hasActiveUrl,
  isPlaying,
  playbackRate,
  isOperator,
  onPlay,
  onPause,
  onStop,
  onNext,
  onPrevious,
}: UseMediaSessionOptions): void {
  const onPlayRef = useRef(onPlay);
  const onPauseRef = useRef(onPause);
  const onStopRef = useRef(onStop);
  const onNextRef = useRef(onNext);
  const onPreviousRef = useRef(onPrevious);

  onPlayRef.current = onPlay;
  onPauseRef.current = onPause;
  onStopRef.current = onStop;
  onNextRef.current = onNext;
  onPreviousRef.current = onPrevious;

  const songId = station?.current_song?.id ?? null;
  const songTitle = station?.current_song?.title ?? "";
  const songArtist = station?.current_song?.artist ?? "";
  const stationMode = station?.mode ?? "";
  const isNews = Boolean(station?.news_broadcasting);
  const isAd = Boolean(station?.ad_broadcasting && station?.current_ad);
  const adName = station?.current_ad?.name ?? "";
  const adIndex = station?.current_ad?.spot_index ?? 1;
  const adTotal = station?.current_ad?.total_spots ?? 1;

  // Sync lock-screen title, artist, album, and icon artwork
  useEffect(() => {
    if (typeof navigator === "undefined" || !("mediaSession" in navigator) || typeof MediaMetadata === "undefined") {
      return;
    }

    const fallbackArtwork = buildFallbackArtwork();

    if (isNews) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: "Hourly News Bulletin",
        artist: "NOVA · RadioPilot AI",
        album: "Live Hindi News",
        artwork: fallbackArtwork,
      });
      return;
    }

    if (isAd) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: adName ? `Ad Break · ${adName}` : "Sponsor Ad Break",
        artist: "RadioPilot AI",
        album: `Spot ${adIndex} of ${adTotal}`,
        artwork: fallbackArtwork,
      });
      return;
    }

    if (songId !== null) {
      const album = stationMode === "AUTOPILOT" ? "RadioPilot AI · Autopilot" : "RadioPilot AI · Live Studio";
      const trackTitle = songTitle || "Untitled Track";
      const trackArtist = songArtist || "RadioPilot AI";

      // Show fallback immediately, then upgrade to extracted embedded cover art when available
      navigator.mediaSession.metadata = new MediaMetadata({
        title: trackTitle,
        artist: trackArtist,
        album,
        artwork: fallbackArtwork,
      });

      let cancelled = false;
      const coverUrl = getSongArtworkUrl(songId);
      const probe = new window.Image();
      probe.onload = () => {
        if (cancelled) return;
        navigator.mediaSession.metadata = new MediaMetadata({
          title: trackTitle,
          artist: trackArtist,
          album,
          artwork: [{ src: coverUrl, sizes: "512x512" }, ...fallbackArtwork],
        });
      };
      probe.src = coverUrl;

      return () => {
        cancelled = true;
      };
    }

    navigator.mediaSession.metadata = null;
  }, [adIndex, adName, adTotal, isAd, isNews, songArtist, songId, songTitle, stationMode]);

  // Sync OS playback indicator (playing / paused / none)
  useEffect(() => {
    if (typeof navigator === "undefined" || !("mediaSession" in navigator)) return;
    if (isPlaying) {
      navigator.mediaSession.playbackState = "playing";
    } else if (hasActiveUrl || songId !== null || isNews) {
      navigator.mediaSession.playbackState = "paused";
    } else {
      navigator.mediaSession.playbackState = "none";
    }
  }, [hasActiveUrl, isNews, isPlaying, songId]);

  // Sync hardware / lock-screen position bar while playing
  useEffect(() => {
    if (typeof navigator === "undefined" || !("mediaSession" in navigator)) return;
    if (typeof navigator.mediaSession.setPositionState !== "function") return;

    const updatePosition = () => {
      const el = audioRef.current;
      if (!el || isNews) return;
      const duration = Number.isFinite(el.duration) && el.duration > 0
        ? el.duration
        : (station?.current_song?.duration_seconds ?? 0);
      const position = Number.isFinite(el.currentTime) && el.currentTime >= 0 ? el.currentTime : 0;
      if (duration <= 0) return;

      try {
        navigator.mediaSession.setPositionState({
          duration,
          playbackRate: playbackRate > 0 ? playbackRate : 1,
          position: Math.min(position, duration),
        });
      } catch {
        // Ignore transient duration/position mismatches during deck crossfades
      }
    };

    updatePosition();
    if (!isPlaying) return;
    const timer = window.setInterval(updatePosition, 1000);
    return () => window.clearInterval(timer);
  }, [audioRef, isNews, isPlaying, playbackRate, songId, station?.current_song?.duration_seconds]);

  // Register lock-screen / Bluetooth / headset action buttons
  useEffect(() => {
    if (typeof navigator === "undefined" || !("mediaSession" in navigator)) return;

    safeSetActionHandler("play", () => onPlayRef.current());
    safeSetActionHandler("pause", () => onPauseRef.current());
    safeSetActionHandler("stop", () => onStopRef.current());

    if (isOperator) {
      safeSetActionHandler("nexttrack", () => onNextRef.current?.());
      safeSetActionHandler("previoustrack", () => onPreviousRef.current?.());
    } else {
      safeSetActionHandler("nexttrack", null);
      safeSetActionHandler("previoustrack", null);
    }

    // Keep live-synced broadcast free from accidental arbitrary seeks
    safeSetActionHandler("seekto", null);
    safeSetActionHandler("seekbackward", null);
    safeSetActionHandler("seekforward", null);

    return () => {
      safeSetActionHandler("play", null);
      safeSetActionHandler("pause", null);
      safeSetActionHandler("stop", null);
      safeSetActionHandler("nexttrack", null);
      safeSetActionHandler("previoustrack", null);
    };
  }, [isOperator]);
}

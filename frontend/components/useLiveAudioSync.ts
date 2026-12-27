"use client";

import { RefObject, useCallback, useEffect, useRef, useState } from "react";

export type ActiveAdState = {
  id: number;
  name: string;
  duration_seconds: number;
  spot_index: number;
  total_spots: number;
  break_revision: number;
  elapsed_seconds?: number;
  remaining_seconds?: number;
};

export type SyncedStationState = {
  status: string;
  current_song: { id: number; duration_seconds: number; title?: string; artist?: string } | null;
  current_position_seconds: number;
  playback_revision: number;
  news_broadcasting?: boolean;
  ad_broadcasting?: boolean;
  pending_ad_break?: boolean;
  current_ad?: ActiveAdState | null;
} | null;

type StreamPrefetchOptions = {
  apiBase: string;
  token: string | null;
  enabled: boolean;
  currentSongId: number | null | undefined;
  playbackRevision: number | undefined;
  nextSongId: number | null | undefined;
  onError?: (message: string) => void;
};

/**
 * Stream the active track immediately from pre-cached blobs when possible and
 * silently prefetch the upcoming queued song so track/news transitions have zero dead air.
 */
export function usePrefetchedAudioUrl({
  apiBase,
  token,
  enabled,
  currentSongId,
  playbackRevision,
  nextSongId,
  onError,
}: StreamPrefetchOptions): string | null {
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const cacheRef = useRef<Map<number, string>>(new Map());
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;

  const storeCachedUrl = useCallback((songId: number, blobUrl: string) => {
    const cache = cacheRef.current;
    const prev = cache.get(songId);
    if (prev && prev !== blobUrl) {
      URL.revokeObjectURL(prev);
      cache.delete(songId);
    }
    cache.set(songId, blobUrl);
    while (cache.size > 5) {
      const oldestKey = cache.keys().next().value;
      if (oldestKey === undefined || oldestKey === currentSongId) {
        if (oldestKey === undefined) break;
        const val = cache.get(oldestKey);
        cache.delete(oldestKey);
        if (val) cache.set(oldestKey, val);
        if (cache.size <= 5) break;
        const nextOldest = cache.keys().next().value;
        if (nextOldest === undefined || nextOldest === currentSongId) break;
        const staleUrl = cache.get(nextOldest);
        if (staleUrl) URL.revokeObjectURL(staleUrl);
        cache.delete(nextOldest);
      } else {
        const staleUrl = cache.get(oldestKey);
        if (staleUrl) URL.revokeObjectURL(staleUrl);
        cache.delete(oldestKey);
      }
    }
  }, [currentSongId]);

  useEffect(() => {
    if (!token && cacheRef.current.size > 0) {
      cacheRef.current.forEach((url) => URL.revokeObjectURL(url));
      cacheRef.current.clear();
    }
  }, [token]);

  useEffect(() => {
    const cache = cacheRef.current;
    return () => {
      cache.forEach((url) => URL.revokeObjectURL(url));
      cache.clear();
    };
  }, []);

  useEffect(() => {
    if (!token || !enabled || !currentSongId) {
      setAudioUrl(null);
      return;
    }

    const cached = cacheRef.current.get(currentSongId);
    if (cached) {
      setAudioUrl(cached);
      return;
    }

    const controller = new AbortController();
    let active = true;
    void fetch(`${apiBase}/library/songs/${currentSongId}/stream`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then((res) => {
        if (!res.ok) throw new Error("Could not load audio for browser playback");
        return res.blob();
      })
      .then((blob) => {
        if (!active) return;
        const url = URL.createObjectURL(blob);
        storeCachedUrl(currentSongId, url);
        setAudioUrl(url);
      })
      .catch((err) => {
        if (!active || (err instanceof DOMException && err.name === "AbortError")) return;
        onErrorRef.current?.(err instanceof Error ? err.message : "Broadcast stream unavailable");
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [apiBase, token, enabled, currentSongId, playbackRevision, storeCachedUrl]);

  // Background prefetch the next upcoming track while current track or news plays
  useEffect(() => {
    if (!token || !enabled || !nextSongId || nextSongId === currentSongId) return;
    if (cacheRef.current.has(nextSongId)) return;

    const controller = new AbortController();
    let active = true;
    void fetch(`${apiBase}/library/songs/${nextSongId}/stream`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then((res) => (res.ok ? res.blob() : null))
      .then((blob) => {
        if (!active || !blob) return;
        const url = URL.createObjectURL(blob);
        storeCachedUrl(nextSongId, url);
      })
      .catch(() => undefined);

    return () => {
      active = false;
      controller.abort();
    };
  }, [apiBase, token, enabled, nextSongId, currentSongId, storeCachedUrl]);

  return audioUrl;
}

type Options = {
  audioRef: RefObject<HTMLAudioElement | null>;
  audioUrl: string | null;
  station: SyncedStationState;
  volume?: number;
  skipVolumeSync?: boolean;
  manageVolumeExternally?: boolean;
  pausedByUser?: boolean;
  onPlayStateChange?: (playing: boolean) => void;
  onAutoplayBlocked?: () => void;
};

/**
 * Synchronize an HTMLAudioElement with the continuous server broadcast clock so
 * logging out and logging back in resumes right at the live on-air timestamp
 * instead of restarting from 0:00.
 */
export function useLiveAudioSync({
  audioRef,
  audioUrl,
  station,
  volume,
  skipVolumeSync = false,
  manageVolumeExternally = false,
  pausedByUser = false,
  onPlayStateChange,
  onAutoplayBlocked,
}: Options) {
  const snapshotRef = useRef<{
    basePosition: number;
    capturedAtMs: number;
    status: string;
    durationSeconds: number;
  } | null>(null);
  const initialSyncedUrlRef = useRef<string | null>(null);
  const statusRef = useRef<string | undefined>(station?.status);
  const newsActiveRef = useRef<boolean>(Boolean(station?.news_broadcasting));
  const pausedByUserRef = useRef<boolean>(pausedByUser);
  const onPlayStateChangeRef = useRef(onPlayStateChange);
  const onAutoplayBlockedRef = useRef(onAutoplayBlocked);

  statusRef.current = station?.status;
  newsActiveRef.current = Boolean(station?.news_broadcasting);
  pausedByUserRef.current = pausedByUser;
  onPlayStateChangeRef.current = onPlayStateChange;
  onAutoplayBlockedRef.current = onAutoplayBlocked;

  useEffect(() => {
    if (!station?.current_song) {
      snapshotRef.current = null;
      return;
    }
    snapshotRef.current = {
      basePosition: station.current_position_seconds ?? 0,
      capturedAtMs: typeof performance !== "undefined" ? performance.now() : Date.now(),
      status: station.status,
      durationSeconds: station.current_song.duration_seconds ?? 0,
    };
  }, [
    station?.current_song?.id,
    station?.current_song?.duration_seconds,
    station?.playback_revision,
    station?.status,
    station?.current_position_seconds,
  ]);

  const getLivePositionSeconds = useCallback((): number => {
    const snap = snapshotRef.current;
    if (!snap) return 0;
    const nowMs = typeof performance !== "undefined" ? performance.now() : Date.now();
    const elapsedSincePoll = snap.status === "playing" ? Math.max(0, (nowMs - snap.capturedAtMs) / 1000) : 0;
    const raw = snap.basePosition + elapsedSincePoll;
    if (snap.durationSeconds > 0) {
      return Math.max(0, Math.min(raw, Math.max(0, snap.durationSeconds - 0.25)));
    }
    return Math.max(0, raw);
  }, []);

  const syncPlayerToLivePosition = useCallback(
    (force = false): boolean => {
      const player = audioRef.current;
      if (!player || player.readyState < 1) return false;
      const target = getLivePositionSeconds();
      const dur = Number.isFinite(player.duration) && player.duration > 0 ? player.duration : target + 1;
      const clamped = Math.max(0, Math.min(target, Math.max(0, dur - 0.25)));
      if (force || Math.abs(player.currentTime - clamped) > 2.5) {
        player.currentTime = clamped;
      }
      return true;
    },
    [audioRef, getLivePositionSeconds]
  );

  useEffect(() => {
    const player = audioRef.current;
    if (!player || volume === undefined || skipVolumeSync || manageVolumeExternally) return;
    player.volume = Math.max(0, Math.min(1, volume / 100));
    player.muted = volume === 0;
  }, [audioRef, audioUrl, volume, skipVolumeSync, manageVolumeExternally]);

  useEffect(() => {
    const player = audioRef.current;
    if (!audioUrl || !player) {
      if (!audioUrl) {
        initialSyncedUrlRef.current = null;
      }
      return;
    }

    let cancelled = false;
    let removeUnlock: (() => void) | null = null;

    const attachOneTimeUnlock = () => {
      if (removeUnlock || typeof window === "undefined") return;
      const unlock = (event: Event) => {
        if (event.target instanceof Element && event.target.closest('[data-live-play-toggle="true"]')) {
          return;
        }
        removeUnlock?.();
        removeUnlock = null;
        if (cancelled || pausedByUserRef.current || statusRef.current !== "playing" || newsActiveRef.current) return;
        const el = audioRef.current;
        if (!el) return;
        syncPlayerToLivePosition(false);
        void el
          .play()
          .then(() => {
            if (!cancelled) onPlayStateChangeRef.current?.(true);
          })
          .catch(() => undefined);
      };
      window.addEventListener("pointerdown", unlock);
      window.addEventListener("keydown", unlock);
      removeUnlock = () => {
        window.removeEventListener("pointerdown", unlock);
        window.removeEventListener("keydown", unlock);
      };
    };

    const syncAndApplyPlayback = () => {
      if (cancelled) return;
      if (initialSyncedUrlRef.current !== audioUrl) {
        if (player.readyState < 1) return;
        syncPlayerToLivePosition(true);
        initialSyncedUrlRef.current = audioUrl;
      }

      if (
        pausedByUser ||
        station?.news_broadcasting ||
        station?.status === "paused" ||
        station?.status === "stopped"
      ) {
        if (!player.paused) {
          player.pause();
        }
        onPlayStateChangeRef.current?.(false);
        return;
      }

      if (station?.status === "playing") {
        if (player.paused) {
          syncPlayerToLivePosition(false);
          void player
            .play()
            .then(() => {
              if (!cancelled) onPlayStateChangeRef.current?.(true);
            })
            .catch(() => {
              if (cancelled) return;
              onPlayStateChangeRef.current?.(false);
              onAutoplayBlockedRef.current?.();
              attachOneTimeUnlock();
            });
        }
      }
    };

    const onLoadedMetadata = () => syncAndApplyPlayback();
    if (player.readyState >= 1) {
      syncAndApplyPlayback();
    } else {
      player.addEventListener("loadedmetadata", onLoadedMetadata, { once: true });
    }

    return () => {
      cancelled = true;
      player.removeEventListener("loadedmetadata", onLoadedMetadata);
      removeUnlock?.();
      removeUnlock = null;
    };
  }, [audioRef, audioUrl, pausedByUser, station?.status, station?.news_broadcasting, syncPlayerToLivePosition]);

  return { getLivePositionSeconds, syncPlayerToLivePosition };
}

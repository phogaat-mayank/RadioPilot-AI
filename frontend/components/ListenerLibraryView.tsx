"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Clock,
  Disc3,
  Flame,
  Lock,
  Music2,
  Radio,
  Search,
  ThumbsUp,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import InfoPageShell, { type InfoStatChip } from "./InfoPageShell";
import { usePersistentAudio } from "./PersistentAudioProvider";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
const WS_URL =
  process.env.NEXT_PUBLIC_WS_URL ?? `${API.replace(/^http/, "ws").replace(/\/$/, "")}/ws/state`;

type CatalogSong = {
  id: number;
  title: string;
  artist: string;
  album?: string | null;
  genre?: string | null;
  duration_seconds: number;
  created_at?: string | null;
};

type EngagementStats = {
  likes: number;
  fires: number;
  upvotes: number;
  score: number;
};

type SortMode = "newest" | "title" | "artist" | "duration";
type WsConnectionState = "idle" | "connecting" | "live" | "reconnecting";

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "--:--";
  const total = Math.round(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

function formatTotalRuntime(songs: readonly CatalogSong[]): string {
  const totalSeconds = Math.round(
    songs.reduce((sum, song) => sum + (song.duration_seconds > 0 ? song.duration_seconds : 0), 0),
  );
  if (totalSeconds <= 0) return "0m";
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${Math.max(1, minutes)}m`;
}

async function refreshAccessToken(): Promise<string | null> {
  if (typeof window === "undefined") return null;
  const refreshToken = localStorage.getItem("radiopilot_refresh_token");
  if (!refreshToken) return null;
  try {
    const res = await fetch(`${API}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (!res.ok) return null;
    const pair = await res.json();
    if (!pair?.access_token) return null;
    localStorage.setItem("radiopilot_token", pair.access_token);
    if (pair.refresh_token) {
      localStorage.setItem("radiopilot_refresh_token", pair.refresh_token);
    }
    return String(pair.access_token);
  } catch {
    return null;
  }
}

/**
 * Real-time read-only music catalog for listeners, synchronized over WebSocket
 * whenever station admins add or remove tracks in the main library.
 */
export default function ListenerLibraryView() {
  const { station, isPlaying } = usePersistentAudio();

  const [hydrated, setHydrated] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [songs, setSongs] = useState<CatalogSong[]>([]);
  const [engagement, setEngagement] = useState<Record<number, EngagementStats>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [liveNotice, setLiveNotice] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [sortMode, setSortMode] = useState<SortMode>("newest");
  const [wsState, setWsState] = useState<WsConnectionState>("idle");

  const tokenRef = useRef<string | null>(null);
  const noticeTimerRef = useRef<number | null>(null);
  tokenRef.current = token;

  const showTransientNotice = useCallback((message: string) => {
    setLiveNotice(message);
    if (noticeTimerRef.current !== null) {
      window.clearTimeout(noticeTimerRef.current);
    }
    noticeTimerRef.current = window.setTimeout(() => {
      setLiveNotice("");
      noticeTimerRef.current = null;
    }, 4000);
  }, []);

  const clearExpiredSession = useCallback(() => {
    if (typeof window !== "undefined") {
      localStorage.removeItem("radiopilot_token");
      localStorage.removeItem("radiopilot_refresh_token");
    }
    setToken(null);
    setSongs([]);
    setEngagement({});
  }, []);

  const fetchCatalog = useCallback(
    async (explicitToken?: string) => {
      const activeToken =
        explicitToken ??
        tokenRef.current ??
        (typeof window !== "undefined" ? localStorage.getItem("radiopilot_token") : null);

      if (!activeToken) {
        setLoading(false);
        return;
      }

      const loadWithToken = async (authToken: string) => {
        const [catalogRes, engRes] = await Promise.all([
          fetch(`${API}/library/catalog`, {
            headers: { Authorization: `Bearer ${authToken}` },
            cache: "no-store",
          }),
          fetch(`${API}/station/engagement?limit=25`, {
            headers: { Authorization: `Bearer ${authToken}` },
            cache: "no-store",
          }).catch(() => null),
        ]);
        return { catalogRes, engRes };
      };

      try {
        let { catalogRes, engRes } = await loadWithToken(activeToken);
        if (catalogRes.status === 401) {
          const renewed = await refreshAccessToken();
          if (!renewed) {
            clearExpiredSession();
            setError("Your session expired. Sign in again to view the live station catalog.");
            return;
          }
          setToken(renewed);
          ({ catalogRes, engRes } = await loadWithToken(renewed));
        }

        if (!catalogRes.ok) {
          const raw = await catalogRes.json().catch(() => ({ detail: catalogRes.statusText }));
          throw new Error(typeof raw?.detail === "string" ? raw.detail : "Could not load station library");
        }

        const items = (await catalogRes.json()) as CatalogSong[];
        setSongs(Array.isArray(items) ? items : []);
        setError("");

        if (engRes?.ok) {
          const eng = await engRes.json().catch(() => null);
          if (eng?.counts && typeof eng.counts === "object") {
            setEngagement(eng.counts);
          }
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not load station library");
      } finally {
        setLoading(false);
      }
    },
    [clearExpiredSession],
  );

  // Hydrate token from localStorage and listen for cross-tab login/logout
  useEffect(() => {
    const stored = typeof window !== "undefined" ? localStorage.getItem("radiopilot_token") : null;
    setToken(stored);
    setHydrated(true);
    if (!stored) {
      setLoading(false);
    }

    const onStorage = (event: StorageEvent) => {
      if (event.key !== "radiopilot_token") return;
      setToken(event.newValue);
      if (event.newValue) {
        setLoading(true);
        void fetchCatalog(event.newValue);
      } else {
        setSongs([]);
        setEngagement({});
      }
    };
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
      if (noticeTimerRef.current !== null) {
        window.clearTimeout(noticeTimerRef.current);
      }
    };
  }, [fetchCatalog]);

  // Initial fetch + WebSocket real-time synchronization
  useEffect(() => {
    if (!hydrated || !token) {
      setWsState("idle");
      return;
    }

    let cancelled = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | null = null;

    const connectSocket = () => {
      if (cancelled) return;
      setWsState((prev) => (prev === "live" ? "live" : "connecting"));
      try {
        socket = new WebSocket(WS_URL);
      } catch {
        setWsState("reconnecting");
        reconnectTimer = window.setTimeout(connectSocket, 2500);
        return;
      }

      socket.onopen = () => {
        if (cancelled) return;
        setWsState("live");
        void fetchCatalog();
      };

      socket.onmessage = (event) => {
        if (cancelled) return;
        try {
          const payload = JSON.parse(String(event.data)) as {
            type?: string;
            action?: string;
            song_id?: number;
            song_ids?: number[];
          };
          if (payload?.type !== "library_updated") return;

          if (payload.action === "deleted" && typeof payload.song_id === "number") {
            const removedId = payload.song_id;
            setSongs((prev) => {
              const target = prev.find((item) => item.id === removedId);
              if (target) {
                showTransientNotice(`Removed from station library: ${target.title}`);
              }
              return prev.filter((item) => item.id !== removedId);
            });
            void fetchCatalog();
          } else if (payload.action === "cleared") {
            setSongs([]);
            showTransientNotice("Station library was cleared by studio admin.");
            void fetchCatalog();
          } else {
            showTransientNotice("Station library updated with new tracks.");
            void fetchCatalog();
          }
        } catch {
          // Ignore malformed payloads
        }
      };

      socket.onerror = () => {
        if (cancelled) return;
        setWsState("reconnecting");
      };

      socket.onclose = () => {
        if (cancelled) return;
        setWsState("reconnecting");
        reconnectTimer = window.setTimeout(connectSocket, 2000);
      };
    };

    void fetchCatalog(token);
    connectSocket();

    const onFocusOrVisible = () => {
      if (document.visibilityState === "visible") {
        void fetchCatalog();
      }
    };
    window.addEventListener("focus", onFocusOrVisible);
    document.addEventListener("visibilitychange", onFocusOrVisible);

    return () => {
      cancelled = true;
      window.removeEventListener("focus", onFocusOrVisible);
      document.removeEventListener("visibilitychange", onFocusOrVisible);
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer);
      }
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        socket.close();
      }
    };
  }, [fetchCatalog, hydrated, showTransientNotice, token]);

  const queuedIds = useMemo(
    () => new Set((station?.queue ?? []).map((item) => item.id)),
    [station?.queue],
  );
  const currentSongId = station?.current_song?.id ?? null;
  const onAirSong = useMemo(() => {
    if (!station?.current_song) return null;
    const catalogMatch = songs.find((item) => item.id === station.current_song?.id);
    if (catalogMatch) return catalogMatch;
    if (station.current_song.title) {
      return {
        title: station.current_song.title,
        artist: station.current_song.artist ?? "Unknown Artist",
      };
    }
    return null;
  }, [songs, station?.current_song]);

  const uniqueArtistsCount = useMemo(() => {
    const artists = new Set(
      songs
        .map((song) => song.artist.trim().toLowerCase())
        .filter((artist) => artist.length > 0),
    );
    return artists.size;
  }, [songs]);

  const filteredAndSortedSongs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const matched = q
      ? songs.filter((song) => {
          const title = song.title.toLowerCase();
          const artist = song.artist.toLowerCase();
          const album = (song.album ?? "").toLowerCase();
          const genre = (song.genre ?? "").toLowerCase();
          return (
            title.includes(q) ||
            artist.includes(q) ||
            album.includes(q) ||
            genre.includes(q)
          );
        })
      : [...songs];

    if (sortMode === "title") {
      return [...matched].sort((a, b) => a.title.localeCompare(b.title));
    }
    if (sortMode === "artist") {
      return [...matched].sort((a, b) => a.artist.localeCompare(b.artist) || a.title.localeCompare(b.title));
    }
    if (sortMode === "duration") {
      return [...matched].sort((a, b) => b.duration_seconds - a.duration_seconds);
    }
    return matched;
  }, [searchQuery, songs, sortMode]);

  const stats: readonly InfoStatChip[] = useMemo(() => {
    if (!token && hydrated) {
      return [
        { label: "Access", value: "Read-Only Catalog" },
        { label: "Sync Mode", value: "Real-Time WebSocket" },
        { label: "Status", value: "Sign In Required" },
      ];
    }
    return [
      { label: "Library Tracks", value: loading ? "..." : String(songs.length) },
      { label: "Artists", value: loading ? "..." : String(uniqueArtistsCount) },
      { label: "Total Runtime", value: loading ? "..." : formatTotalRuntime(songs) },
    ];
  }, [hydrated, loading, songs, token, uniqueArtistsCount]);

  const syncStatusLabel = !token
    ? "Listener Read-Only Catalog"
    : wsState === "live"
    ? "Live Sync Connected · Read-Only"
    : wsState === "reconnecting"
    ? "Reconnecting Live Sync..."
    : "Connecting Live Sync...";

  const sortOptions: readonly { id: SortMode; label: string }[] = [
    { id: "newest", label: "Newest" },
    { id: "title", label: "Title A–Z" },
    { id: "artist", label: "Artist A–Z" },
    { id: "duration", label: "Duration" },
  ];

  return (
    <InfoPageShell
      slug="library"
      eyebrow="Station Music Library"
      title="Browse the Live Song Catalog."
      subtitle="Read-only listener access synchronized in real time with the Studio Admin Library."
      description="Explore every track currently available on RadioPilot AI. Additions or deletions made by station operators update here automatically without interrupting live playback."
      updatedLabel={syncStatusLabel}
      stats={stats}
    >
      {!hydrated ? (
        <section className="glass-tile flex items-center justify-center gap-3 p-10 text-sm text-slate-300">
          <Radio size={18} className="animate-pulse text-[#00CEC8]" />
          <span>Loading station catalog...</span>
        </section>
      ) : !token ? (
        <section className="glass-tile flex flex-col items-center justify-center gap-4 px-6 py-12 text-center">
          <div className="grid h-14 w-14 place-items-center rounded-2xl border border-[#00CEC8]/40 bg-[#00CEC8]/15 text-[#00CEC8]">
            <Lock size={24} aria-hidden="true" />
          </div>
          <div className="max-w-md space-y-1.5">
            <h2 className="text-lg font-bold text-white">Sign in to browse the live station library</h2>
            <p className="text-xs leading-relaxed text-slate-300">
              Sign in with your Listener or Studio account to view every available track in real time and request songs in Listener Lounge.
            </p>
          </div>
          <Link
            href="/#auth-panel"
            className="inline-flex items-center gap-2 rounded-xl bg-[#00CEC8] px-5 py-2.5 text-xs font-bold text-[#032023] shadow-lg shadow-[#00CEC8]/25 transition hover:bg-[#00b5af]"
          >
            <span>Sign In or Create Account</span>
            <ArrowRight size={14} aria-hidden="true" />
          </Link>
        </section>
      ) : (
        <section aria-label="Station music catalog" className="panel p-5 md:p-7">
          {/* Toolbar: Search, Sort & Live Sync Indicator */}
          <div className="flex flex-col gap-4 border-b border-white/10 pb-5 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl border border-[#00CEC8]/35 bg-[#00CEC8]/15 text-[#00CEC8]">
                <Music2 size={18} aria-hidden="true" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-bold text-white">Available Tracks</h2>
                  <span className="glass-capsule px-2.5 py-0.5 text-[11px] font-semibold text-slate-200">
                    {searchQuery.trim()
                      ? `${filteredAndSortedSongs.length} / ${songs.length}`
                      : `${songs.length} track${songs.length === 1 ? "" : "s"}`}
                  </span>
                </div>
                <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                  <span className="inline-flex items-center gap-1">
                    {wsState === "live" ? (
                      <>
                        <Wifi size={11} className="text-[#00CEC8]" aria-hidden="true" />
                        <span className="text-[#00CEC8] font-medium">Real-time sync active</span>
                      </>
                    ) : (
                      <>
                        <WifiOff size={11} className="text-[#FF9C5F]" aria-hidden="true" />
                        <span className="text-[#FF9C5F] font-medium">Syncing live updates...</span>
                      </>
                    )}
                  </span>
                  <span aria-hidden="true">·</span>
                  <span>View-only for listeners</span>
                </div>
              </div>
            </div>

            <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
              <div className="relative min-w-[240px] flex-1 sm:w-64">
                <Search
                  size={14}
                  aria-hidden="true"
                  className="pointer-events-none absolute left-3.5 top-2.5 text-slate-400"
                />
                <input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search title, artist, or genre..."
                  aria-label="Search station music library"
                  className="glass-input w-full py-2 pl-9 pr-8 text-xs text-white placeholder-slate-400 focus:outline-none"
                />
                {searchQuery && (
                  <button
                    type="button"
                    onClick={() => setSearchQuery("")}
                    aria-label="Clear library search"
                    className="absolute right-2.5 top-2 rounded-full p-0.5 text-slate-400 hover:bg-white/10 hover:text-white"
                  >
                    <X size={13} />
                  </button>
                )}
              </div>

              <div
                role="group"
                aria-label="Sort catalog"
                className="glass-capsule-bar inline-flex flex-wrap items-center gap-1 p-1"
              >
                {sortOptions.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setSortMode(opt.id)}
                    className={`glass-capsule-btn !px-3 !py-1.5 !text-[11px] ${
                      sortMode === opt.id ? "glass-capsule-btn-active" : ""
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Real-Time Update Toast & Live Now Playing Banner */}
          {(liveNotice || onAirSong) && (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2.5">
              {onAirSong ? (
                <div className="glass-subcard inline-flex max-w-full items-center gap-2.5 px-3.5 py-2 text-xs">
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      isPlaying || station?.status === "playing"
                        ? "bg-[#EB4203] shadow-[0_0_8px_#EB4203] motion-safe:animate-pulse"
                        : "bg-[#FF9C5F]"
                    }`}
                  />
                  <span className="font-bold uppercase tracking-wider text-[10px] text-[#00CEC8]">
                    On Air Now
                  </span>
                  <span className="truncate font-semibold text-white">
                    {onAirSong.title}
                  </span>
                  <span className="hidden truncate text-slate-400 sm:inline">
                    — {onAirSong.artist}
                  </span>
                </div>
              ) : (
                <div />
              )}

              {liveNotice && (
                <div className="liquid-popup inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-xs font-medium text-[#00CEC8]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#00CEC8]" />
                  <span>{liveNotice}</span>
                </div>
              )}
            </div>
          )}

          {error && (
            <div className="mt-4 rounded-2xl border border-rose-500/35 bg-rose-500/15 px-4 py-3 text-xs text-rose-200">
              {error}
            </div>
          )}

          {/* Read-Only Song Grid */}
          <div className="mt-5">
            {loading ? (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
                {Array.from({ length: 6 }).map((_, idx) => (
                  <div
                    key={idx}
                    className="glass-subcard h-24 animate-pulse px-4 py-3.5 opacity-60"
                  />
                ))}
              </div>
            ) : songs.length === 0 ? (
              <div className="glass-subcard flex flex-col items-center justify-center gap-2.5 px-6 py-12 text-center">
                <Disc3 size={28} className="text-slate-400" aria-hidden="true" />
                <p className="text-sm font-semibold text-white">No tracks in the station library yet</p>
                <p className="max-w-sm text-xs text-slate-400">
                  When studio operators upload music to the station library, every available track appears here automatically.
                </p>
              </div>
            ) : filteredAndSortedSongs.length === 0 ? (
              <div className="glass-subcard flex flex-col items-center justify-center gap-3 px-6 py-10 text-center">
                <p className="text-sm font-semibold text-white">
                  No songs match &ldquo;{searchQuery}&rdquo;
                </p>
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="rounded-xl border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-3.5 py-1.5 text-xs font-semibold text-[#00CEC8] transition hover:bg-[#00CEC8]/25"
                >
                  Clear search filter
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                {filteredAndSortedSongs.map((song, idx) => {
                  const onAir = currentSongId === song.id;
                  const queued = !onAir && queuedIds.has(song.id);
                  const statsRow = engagement[song.id];
                  return (
                    <article
                      key={song.id}
                      className={`glass-subcard flex flex-col justify-between gap-3 p-4 ${
                        onAir
                          ? "border-[#00CEC8]/55 bg-[#00CEC8]/[0.08] shadow-[0_0_24px_rgba(0,206,200,0.18)]"
                          : ""
                      }`}
                    >
                      <div className="flex items-start gap-3">
                        <div
                          className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl border text-xs font-bold ${
                            onAir
                              ? "border-[#00CEC8]/60 bg-[#00CEC8]/20 text-[#00CEC8]"
                              : queued
                              ? "border-[#FF9C5F]/45 bg-[#FF9C5F]/15 text-[#FF9C5F]"
                              : "border-white/15 bg-white/[0.06] text-slate-300"
                          }`}
                        >
                          {onAir ? (
                            <Radio size={17} aria-hidden="true" className="motion-safe:animate-pulse" />
                          ) : (
                            <span className="font-mono text-[11px]">{idx + 1}</span>
                          )}
                        </div>

                        <div className="min-w-0 flex-1">
                          <h3
                            className="truncate text-sm font-bold text-white"
                            title={song.title}
                          >
                            {song.title}
                          </h3>
                          <p
                            className="mt-0.5 truncate text-xs text-slate-300"
                            title={song.artist}
                          >
                            {song.artist}
                          </p>
                          {(song.genre || song.album) && (
                            <p className="mt-1 truncate text-[11px] text-slate-400">
                              {[song.genre, song.album].filter(Boolean).join(" · ")}
                            </p>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-2.5 text-[11px]">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/[0.06] px-2 py-0.5 font-mono font-semibold text-[#00CEC8] tabular-nums">
                            <Clock size={10} aria-hidden="true" />
                            {formatDuration(song.duration_seconds)}
                          </span>

                          {onAir && (
                            <span className="rounded-full border border-[#EB4203]/50 bg-[#EB4203]/20 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
                              Live On Air
                            </span>
                          )}
                          {queued && (
                            <span className="rounded-full border border-[#FF9C5F]/45 bg-[#FF9C5F]/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-[#FF9C5F]">
                              Up Next
                            </span>
                          )}
                        </div>

                        {statsRow && (statsRow.likes > 0 || statsRow.fires > 0) && (
                          <div className="flex items-center gap-2 font-mono text-[10px] text-slate-300">
                            {statsRow.likes > 0 && (
                              <span className="inline-flex items-center gap-0.5 text-[#00CEC8]">
                                <ThumbsUp size={10} aria-hidden="true" /> {statsRow.likes}
                              </span>
                            )}
                            {statsRow.fires > 0 && (
                              <span className="inline-flex items-center gap-0.5 text-[#FF9C5F]">
                                <Flame size={10} aria-hidden="true" /> {statsRow.fires}
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4 text-xs text-slate-400">
            <span>Want to hear one of these songs on air?</span>
            <Link
              href="/#listener-request-section"
              className="inline-flex items-center gap-1.5 font-semibold text-[#00CEC8] hover:underline"
            >
              <span>Request a song in Listener Lounge</span>
              <ArrowRight size={13} aria-hidden="true" />
            </Link>
          </div>
        </section>
      )}
    </InfoPageShell>
  );
}

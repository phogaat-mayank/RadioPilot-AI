"use client";

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { ArrowBigUp, ExternalLink, Flame, ListMusic, LogOut, MessageSquarePlus, Radio, Send, ThumbsUp, TrendingUp } from "lucide-react";
import { AuthUser } from "./AccountModal";
import AIConsole from "./AIConsole";
import AudioVisualizer from "./AudioVisualizer";
import GlassAudioPlayer from "./GlassAudioPlayer";
import { ListenerRequestItem } from "./ListenerQueriesPanel";
import { usePersistentAudio } from "./PersistentAudioProvider";
import SongArtwork from "./SongArtwork";
import StationClock from "./StationClock";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type EngagementKind = "like" | "fire" | "upvote";
type SongEngagementStats = { likes: number; fires: number; upvotes: number; score: number };
type RecommendedSongItem = { song: Song; likes: number; fires: number; upvotes: number; score: number };
type Song = { id: number; title: string; artist: string; duration_seconds: number; file_path: string };
type Station = {
  status: string;
  mode: "MANUAL" | "AUTOPILOT";
  volume: number;
  current_song: Song | null;
  current_position_seconds: number;
  playback_revision: number;
  news_broadcasting?: boolean;
  ad_broadcasting?: boolean;
  pending_ad_break?: boolean;
  current_ad?: {
    id: number;
    name: string;
    duration_seconds: number;
    spot_index: number;
    total_spots: number;
    break_revision: number;
    elapsed_seconds?: number;
    remaining_seconds?: number;
  } | null;
  queue: Song[];
  engagement?: Record<number, SongEngagementStats>;
};

type Props = {
  token: string;
  user: AuthUser;
  onOpenAccount: () => void;
  onSignOut: () => void;
  onSessionExpired: () => void;
};

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "";
  const total = Math.round(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export default function ListenerDashboard({ token, user, onOpenAccount, onSignOut, onSessionExpired }: Props) {
  const [station, setStation] = useState<Station | null>(null);
  const [requests, setRequests] = useState<ListenerRequestItem[]>([]);
  const [userReactions, setUserReactions] = useState<Record<number, EngagementKind[]>>({});
  const [recommendations, setRecommendations] = useState<RecommendedSongItem[]>([]);
  const [reactingKey, setReactingKey] = useState<string | null>(null);
  const [queryText, setQueryText] = useState("");
  const [songHint, setSongHint] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState("");
  const [noticeExternalUrl, setNoticeExternalUrl] = useState<string | null>(null);
  const [error, setError] = useState("");

  const {
    audioRef,
    audioUrl,
    analyser,
    isPlaying: localPlaying,
    playbackRate,
    setPlaybackRate,
    isLooping,
    toggleLoop,
    crossfadeSeconds,
    isCrossfading,
    isDucked,
    duckVolumePercent,
    toggleListenerPlayback,
    pushStation,
    syncSession,
  } = usePersistentAudio();

  useEffect(() => {
    syncSession(token, user.role);
  }, [syncSession, token, user.role]);

  const prevNewsRef = useRef<boolean>(false);

  const loadListenerData = async () => {
    try {
      const [stRes, reqRes, engRes] = await Promise.all([
        fetch(`${API}/station/status`, { headers: { Authorization: `Bearer ${token}` } }),
        fetch(`${API}/requests/my`, { headers: { Authorization: `Bearer ${token}` } }),
        fetch(`${API}/station/engagement?limit=6`, { headers: { Authorization: `Bearer ${token}` } }),
      ]);
      if (stRes.status === 401 || reqRes.status === 401) {
        onSessionExpired();
        return;
      }
      if (stRes.ok) {
        const nextStation = (await stRes.json()) as Station;
        const newsNow = Boolean(nextStation.news_broadcasting);
        if (newsNow !== prevNewsRef.current) {
          prevNewsRef.current = newsNow;
          window.dispatchEvent(new Event("station-refresh"));
        }
        setStation(nextStation);
        pushStation(nextStation);
      }
      if (reqRes.ok) {
        const rows = await reqRes.json();
        setRequests(Array.isArray(rows) ? rows : []);
      }
      if (engRes.ok) {
        const eng = await engRes.json();
        setUserReactions(eng?.user_reactions && typeof eng.user_reactions === "object" ? eng.user_reactions : {});
        setRecommendations(Array.isArray(eng?.recommendations) ? eng.recommendations : []);
      }
    } catch {
      // Non-blocking poll
    }
  };

  useEffect(() => {
    void loadListenerData();
    // Primary updates arrive instantly over WebSocket; 15s interval is a safety fallback
    const timer = window.setInterval(() => void loadListenerData(), 15000);
    const onRefresh = () => void loadListenerData();
    const onStateUpdate = (event: Event) => {
      const next = (event as CustomEvent<Station>).detail;
      if (next) {
        prevNewsRef.current = Boolean(next.news_broadcasting);
        setStation(next);
        pushStation(next);
      }
    };
    window.addEventListener("requests-refresh", onRefresh);
    window.addEventListener("engagement-refresh", onRefresh);
    window.addEventListener("station-refresh", onRefresh);
    window.addEventListener("station-state-update", onStateUpdate);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("requests-refresh", onRefresh);
      window.removeEventListener("engagement-refresh", onRefresh);
      window.removeEventListener("station-refresh", onRefresh);
      window.removeEventListener("station-state-update", onStateUpdate);
    };
  }, [token]);

  const title = useMemo(() => {
    if (station?.ad_broadcasting && station.current_ad) {
      return `${station.current_ad.name} — Sponsor Ad (${station.current_ad.spot_index}/${station.current_ad.total_spots})`;
    }
    return station?.current_song ? `${station.current_song.title} — ${station.current_song.artist}` : "No track on air";
  }, [station]);

  const submitQuery = async (e: FormEvent) => {
    e.preventDefault();
    const cleanQuery = queryText.trim();
    if (!cleanQuery || submitting) return;
    setError("");
    setNotice("");
    setNoticeExternalUrl(null);
    setSubmitting(true);
    try {
      const res = await fetch(`${API}/requests`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          query_text: cleanQuery,
          requested_song: songHint.trim() || null,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not send request");
      setQueryText("");
      setSongHint("");
      setNoticeExternalUrl(data?.external_listen_url ?? null);
      if (data?.status === "solved" && data?.missing_from_library && data?.resolved_song_title) {
        setNotice(
          `That exact track isn't in our library yet — I auto-queued ${data.resolved_song_title} instead!`
        );
        window.dispatchEvent(new Event("station-refresh"));
      } else if (data?.status === "solved" && data?.resolved_song_title) {
        setNotice(`Auto-approved! ${data.resolved_song_title} was added to the live queue.`);
        window.dispatchEvent(new Event("station-refresh"));
      } else if (data?.missing_from_library) {
        setNotice("We don't have that track in our station library yet — sent to the studio admin to add.");
      } else {
        setNotice("Your request was sent to the Station Admin Panel!");
      }
      await loadListenerData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit query");
    } finally {
      setSubmitting(false);
    }
  };

  const toggleReaction = async (songId: number, kind: EngagementKind) => {
    const key = `${songId}-${kind}`;
    if (reactingKey === key) return;
    setReactingKey(key);
    const currentKinds = userReactions[songId] ?? [];
    const wasActive = currentKinds.includes(kind);

    // Optimistic state update
    setUserReactions((prev) => {
      const existing = prev[songId] ?? [];
      const next = wasActive ? existing.filter((k) => k !== kind) : [...existing, kind];
      return { ...prev, [songId]: next };
    });
    setStation((prev) => {
      if (!prev) return prev;
      const curStats = prev.engagement?.[songId] ?? { likes: 0, fires: 0, upvotes: 0, score: 0 };
      const delta = wasActive ? -1 : 1;
      const updatedStats: SongEngagementStats = {
        likes: Math.max(0, curStats.likes + (kind === "like" ? delta : 0)),
        fires: Math.max(0, curStats.fires + (kind === "fire" ? delta : 0)),
        upvotes: Math.max(0, curStats.upvotes + (kind === "upvote" ? delta : 0)),
        score: curStats.score,
      };
      return {
        ...prev,
        engagement: { ...(prev.engagement ?? {}), [songId]: updatedStats },
      };
    });

    try {
      const res = await fetch(`${API}/station/reactions`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ song_id: songId, kind }),
      });
      if (res.status === 401) {
        onSessionExpired();
        return;
      }
      if (res.ok) {
        const data = await res.json();
        if (data?.station) {
          setStation(data.station as Station);
        }
        if (Array.isArray(data?.user_reactions)) {
          setUserReactions((prev) => ({ ...prev, [songId]: data.user_reactions }));
        }
        window.dispatchEvent(new Event("station-refresh"));
        void loadListenerData();
      } else {
        await loadListenerData();
      }
    } catch {
      await loadListenerData();
    } finally {
      setReactingKey(null);
    }
  };

  return (
    <main className="relative min-h-screen p-4 md:p-8 overflow-x-hidden">
      <div className="liquid-ambient-bg" />

      <div className="relative z-10">
        <header className="panel mx-auto mb-7 flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-3.5">
          <div className="flex items-center gap-3">
            <div className="grid h-11 w-11 place-items-center rounded-2xl bg-[#00CEC8] text-[#032023] shadow-lg shadow-[#00CEC8]/25">
              <Radio size={22} />
            </div>
            <div>
              <h1 className="text-base font-bold text-white tracking-wide">RadioPilot AI</h1>
              <p className="text-[11px] text-slate-400">Listener Lounge · Live Broadcast & Requests</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <StationClock />
            <button
              type="button"
              onClick={onOpenAccount}
              className="glass-capsule-bar flex items-center gap-2 px-3 py-1.5 text-xs hover:border-[#00CEC8]/50 transition cursor-pointer"
              title="Account settings"
            >
              <span className="relative flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#EB4203] opacity-75"></span>
                <span className="relative inline-flex h-2 w-2 rounded-full bg-[#EB4203]"></span>
              </span>
              <span className="max-w-[160px] truncate text-slate-200">{user.email}</span>
              <span className="rounded-full bg-[#FF9C5F]/20 px-1.5 py-0.5 text-[10px] font-bold uppercase text-[#FF9C5F]">
                Listener
              </span>
            </button>
            <button
              type="button"
              onClick={onSignOut}
              className="glass-capsule-bar grid h-9 w-9 place-items-center rounded-full text-slate-400 hover:text-white transition cursor-pointer"
              title="Sign out"
            >
              <LogOut size={14} />
            </button>
          </div>
        </header>

        <section className="mx-auto grid max-w-7xl gap-5 lg:grid-cols-[1.45fr_1fr]">
          {/* LEFT: Read-Only Broadcast Tuner + NOVA Listener Chat */}
          <div className="min-w-0 space-y-5">
            <section id="listener-live-section" className="panel scroll-mt-6 p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span
                  className={
                    station?.ad_broadcasting
                      ? "badge-cream pulse-live"
                      : station?.status === "playing"
                      ? "badge-vermilion pulse-live"
                      : "badge-coral"
                  }
                >
                  ●{" "}
                  {station?.ad_broadcasting && station.current_ad
                    ? `AD BREAK (${station.current_ad.spot_index}/${station.current_ad.total_spots})`
                    : station?.status === "playing"
                    ? "LIVE ON AIR"
                    : (station?.status?.toUpperCase() ?? "STANDBY")}
                </span>
                <span className="glass-capsule px-3 py-1 text-xs text-slate-300">
                  {station?.queue.length ?? 0} track(s) in Up Next queue
                </span>
              </div>

              <div className="mt-6 flex items-center gap-4">
                <SongArtwork
                  songId={station?.ad_broadcasting ? null : station?.current_song?.id}
                  title={station?.ad_broadcasting ? station.current_ad?.name : station?.current_song?.title}
                  size="lg"
                  className="ring-1 ring-[#00CEC8]/25"
                />
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    {station?.ad_broadcasting ? "Now Airing · Sponsor Break" : "Now Playing on Air"}
                  </p>
                  <h2 className="mt-1 text-2xl font-extrabold text-white tracking-tight break-words">{title}</h2>
                </div>
              </div>

              <div className="mt-4 space-y-2">
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>{Math.floor(station?.current_position_seconds ?? 0)}s elapsed</span>
                  <span>
                    {station?.current_song?.duration_seconds
                      ? formatDuration(station.current_song.duration_seconds)
                      : "Live Broadcast"}
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-white/10 flex">
                  <div
                    className="h-full bg-[#00CEC8] transition-all"
                    style={{
                      width: `${Math.min(
                        100,
                        Math.max(
                          12,
                          ((station?.current_position_seconds ?? 0) / (station?.current_song?.duration_seconds || 180)) *
                            100
                        )
                      )}%`,
                    }}
                  />
                  <div className="h-full bg-[#FF9C5F] w-12 shrink-0 opacity-80" />
                  <div className="h-full bg-[#FCEFC3] flex-1 opacity-40" />
                </div>
              </div>

              <div className="mt-4">
                <AudioVisualizer
                  analyser={analyser}
                  isPlaying={localPlaying}
                  isNewsBroadcasting={Boolean(station?.news_broadcasting)}
                />
              </div>

              {audioUrl && (
                <div className="mt-5">
                  <GlassAudioPlayer
                    audioRef={audioRef}
                    audioUrl={audioUrl}
                    isPlaying={localPlaying}
                    renderAudioElement={false}
                    playbackRate={playbackRate}
                    onPlaybackRateChange={setPlaybackRate}
                    isLooping={isLooping}
                    onToggleLoop={toggleLoop}
                    crossfadeSeconds={crossfadeSeconds}
                    isCrossfading={isCrossfading}
                    isDucked={isDucked}
                    duckVolumePercent={duckVolumePercent}
                    onTogglePlay={toggleListenerPlayback}
                    currentSong={station?.current_song}
                    initialPositionSeconds={station?.current_position_seconds ?? 0}
                    playbackRevision={station?.playback_revision}
                  />
                </div>
              )}

              {/* Listener Like & Fire Reactions for Currently Playing Track */}
              {station?.current_song && (
                <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <span className="text-xs font-medium text-slate-300">
                    React to what&apos;s on air to tune Autopilot
                  </span>
                  <div className="flex items-center gap-2">
                    {(() => {
                      const songId = station.current_song!.id;
                      const stats = station.engagement?.[songId] ?? { likes: 0, fires: 0, upvotes: 0, score: 0 };
                      const myKinds = userReactions[songId] ?? [];
                      const liked = myKinds.includes("like");
                      const fired = myKinds.includes("fire");
                      return (
                        <>
                          <button
                            type="button"
                            onClick={() => void toggleReaction(songId, "like")}
                            aria-pressed={liked}
                            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition ${
                              liked
                                ? "border-[#00CEC8]/60 bg-[#00CEC8]/20 text-[#00CEC8] shadow-[0_0_16px_rgba(0,206,200,0.25)]"
                                : "border-white/15 bg-white/[0.05] text-slate-300 hover:border-[#00CEC8]/40 hover:text-white"
                            }`}
                          >
                            <ThumbsUp size={13} />
                            <span>Like</span>
                            <span className="font-mono text-[11px]">{stats.likes}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => void toggleReaction(songId, "fire")}
                            aria-pressed={fired}
                            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition ${
                              fired
                                ? "border-[#FF9C5F]/65 bg-[#FF9C5F]/20 text-[#FF9C5F] shadow-[0_0_16px_rgba(255,156,95,0.28)]"
                                : "border-white/15 bg-white/[0.05] text-slate-300 hover:border-[#FF9C5F]/45 hover:text-white"
                            }`}
                          >
                            <Flame size={13} />
                            <span>Fire</span>
                            <span className="font-mono text-[11px]">{stats.fires}</span>
                          </button>
                        </>
                      );
                    })()}
                  </div>
                </div>
              )}

              {Boolean(station?.queue.length) && (
                <div className="mt-5 border-t border-white/10 pt-4">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2 font-semibold text-slate-300">
                      <ListMusic size={14} className="text-[#00CEC8]" />
                      <span>Coming Up Next</span>
                    </div>
                    <span className="text-[11px] text-slate-400">
                      {station?.mode === "AUTOPILOT"
                        ? "Autopilot boosts top-upvoted tracks"
                        : "Upvote upcoming tracks"}
                    </span>
                  </div>
                  <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
                    {station?.queue.slice(0, 8).map((song, idx) => {
                      const stats = station.engagement?.[song.id] ?? { likes: 0, fires: 0, upvotes: 0, score: 0 };
                      const upvoted = (userReactions[song.id] ?? []).includes("upvote");
                      const dur = formatDuration(song.duration_seconds);
                      return (
                        <div
                          key={`${song.id}-${idx}`}
                          className="glass-subcard flex items-center justify-between gap-3 px-3 py-2 text-xs"
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            <span className="w-5 shrink-0 text-center font-mono font-bold text-[#00CEC8]">
                              {idx + 1}
                            </span>
                            <SongArtwork songId={song.id} title={song.title} size="sm" />
                            <div className="min-w-0">
                              <div className="flex items-center gap-2 min-w-0">
                                <p className="truncate font-medium text-slate-200">{song.title}</p>
                                {dur && (
                                  <span className="shrink-0 font-mono text-[10px] text-slate-400">{dur}</span>
                                )}
                              </div>
                              <p className="truncate text-[11px] text-slate-400">{song.artist}</p>
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={() => void toggleReaction(song.id, "upvote")}
                            aria-pressed={upvoted}
                            aria-label={`Upvote ${song.title}`}
                            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition ${
                              upvoted
                                ? "border-[#00CEC8]/60 bg-[#00CEC8]/20 text-[#00CEC8] shadow-[0_0_12px_rgba(0,206,200,0.22)]"
                                : "border-white/15 bg-white/[0.05] text-slate-300 hover:border-[#00CEC8]/45 hover:text-white"
                            }`}
                          >
                            <ArrowBigUp size={13} />
                            <span>Upvote</span>
                            <span className="font-mono">{stats.upvotes}</span>
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {recommendations.some((item) => item.score > 0) && (
                <div className="mt-5 border-t border-white/10 pt-4">
                  <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-slate-300">
                    <TrendingUp size={14} className="text-[#FF9C5F]" />
                    <span>Recommended by Listeners</span>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {recommendations
                      .filter((item) => item.score > 0)
                      .slice(0, 4)
                      .map((item) => (
                        <div
                          key={item.song.id}
                          className="glass-subcard flex items-center justify-between gap-2 px-3 py-2 text-xs"
                        >
                          <div className="min-w-0">
                            <p className="truncate font-medium text-slate-200">{item.song.title}</p>
                            <p className="truncate text-[10px] text-slate-400">{item.song.artist}</p>
                          </div>
                          <div className="flex shrink-0 items-center gap-1.5 font-mono text-[10px]">
                            {item.likes > 0 && (
                              <span className="inline-flex items-center gap-0.5 text-[#00CEC8]">
                                <ThumbsUp size={10} /> {item.likes}
                              </span>
                            )}
                            {item.fires > 0 && (
                              <span className="inline-flex items-center gap-0.5 text-[#FF9C5F]">
                                <Flame size={10} /> {item.fires}
                              </span>
                            )}
                            {item.upvotes > 0 && (
                              <span className="inline-flex items-center gap-0.5 text-slate-200">
                                <ArrowBigUp size={11} /> {item.upvotes}
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                  </div>
                </div>
              )}
            </section>

            {/* NOVA Listener Chat (Safe, linked to Admin Panel) */}
            <div id="ai-console-section" className="scroll-mt-6">
              <AIConsole token={token} sessionId={`user-${user.id}`} isListener />
            </div>
          </div>

          {/* RIGHT: Direct Song Request / Query Form + Live Status Tracker */}
          <aside className="min-w-0 space-y-5">
            <section id="listener-request-section" className="panel scroll-mt-6 p-6">
              <div className="mb-4 flex items-center gap-2.5">
                <div className="grid h-9 w-9 place-items-center rounded-xl bg-[#00CEC8] text-[#032023]">
                  <MessageSquarePlus size={18} />
                </div>
                <div>
                  <h2 className="font-bold text-white">Send Query / Song Request</h2>
                  <p className="text-[11px] text-slate-400">
                    Goes directly to the Station Admin Panel
                  </p>
                </div>
              </div>

              <form onSubmit={submitQuery} className="space-y-3">
                <input
                  value={songHint}
                  onChange={(e) => setSongHint(e.target.value)}
                  placeholder="Song / Artist you want played (optional)"
                  className="glass-input w-full px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                <textarea
                  value={queryText}
                  onChange={(e) => setQueryText(e.target.value)}
                  rows={3}
                  required
                  placeholder="Write your query or tell Admin which song you want on air..."
                  className="glass-input w-full resize-none px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                {notice && (
                  <div className="space-y-2 rounded-xl border border-[#00CEC8]/35 bg-[#00CEC8]/10 px-3 py-2 text-xs text-[#00CEC8]">
                    <p>{notice}</p>
                    {noticeExternalUrl && (
                      <a
                        href={noticeExternalUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-full border border-[#FF9C5F]/45 bg-[#FF9C5F]/15 px-2.5 py-1 text-[11px] font-semibold text-[#FF9C5F] transition hover:bg-[#FF9C5F]/25"
                      >
                        <ExternalLink size={11} />
                        <span>Listen on YouTube (Personal)</span>
                      </a>
                    )}
                  </div>
                )}
                {error && (
                  <p className="rounded-xl border border-rose-500/35 bg-rose-500/15 px-3 py-2 text-xs text-rose-300">
                    {error}
                  </p>
                )}
                <button
                  type="submit"
                  disabled={submitting || !queryText.trim()}
                  className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#00CEC8] py-2.5 text-xs font-bold text-[#032023] hover:bg-[#00b5af] transition disabled:opacity-50"
                >
                  <Send size={13} /> {submitting ? "Sending..." : "Send to Admin Panel"}
                </button>
              </form>
            </section>

            <section id="listener-queries-section" className="panel scroll-mt-6 p-6">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="font-bold text-sm text-white">My Queries & Admin Replies</h2>
                <span className="glass-capsule px-2.5 py-0.5 text-[11px] text-slate-300">{requests.length}</span>
              </div>

              {requests.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-400">
                  Any query you submit here or ask NOVA will appear here with live Admin updates.
                </p>
              ) : (
                <div className="max-h-[460px] space-y-2.5 overflow-y-auto pr-1">
                  {requests.map((req) => (
                    <div key={req.id} className="glass-subcard space-y-1.5 p-3 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="rounded-full border border-white/15 bg-white/10 px-2 py-0.5 text-[10px] text-slate-300">
                          {req.source === "nova_chat" ? "Via NOVA" : "Direct"}
                        </span>
                        <div className="flex items-center gap-1.5">
                          {req.resolved_by === "auto_moderator" && (
                            <span className="rounded-full border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-2 py-0.5 text-[10px] font-semibold text-[#00CEC8]">
                              Auto-Approved
                            </span>
                          )}
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                              req.status === "solved"
                                ? "bg-[#00CEC8]/20 text-[#00CEC8]"
                                : req.status === "dismissed"
                                ? "bg-rose-500/20 text-rose-300"
                                : "bg-amber-500/20 text-amber-300"
                            }`}
                          >
                            {req.status === "pending" ? "Waiting on Admin" : req.status}
                          </span>
                        </div>
                      </div>
                      <p className="font-medium text-white">{req.query_text}</p>
                      {req.requested_song && (
                        <p className="text-[11px] text-[#FCEFC3]">Song: {req.requested_song}</p>
                      )}
                      {req.resolved_song_title && (
                        <p className="text-[11px] font-semibold text-[#00CEC8]">
                          Queued / Played: {req.resolved_song_title}
                        </p>
                      )}
                      {req.admin_reply && (
                        <p className="rounded-lg border border-[#00CEC8]/30 bg-[#00CEC8]/10 px-2.5 py-1.5 text-[11px] text-slate-100">
                          <span className="font-bold text-[#00CEC8]">Admin:</span> {req.admin_reply}
                        </p>
                      )}
                      {req.external_listen_url && (
                        <div className="pt-0.5">
                          <a
                            href={req.external_listen_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1.5 rounded-full border border-[#FF9C5F]/40 bg-[#FF9C5F]/15 px-2.5 py-1 text-[11px] font-semibold text-[#FF9C5F] transition hover:bg-[#FF9C5F]/25"
                            title="Personal listening link only (not aired on the station)"
                          >
                            <ExternalLink size={11} />
                            <span>Listen on YouTube (Personal)</span>
                          </a>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>
          </aside>
        </section>
      </div>
    </main>
  );
}

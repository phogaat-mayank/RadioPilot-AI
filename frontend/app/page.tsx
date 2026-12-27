"use client";

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowBigUp,
  Eye,
  EyeOff,
  Flame,
  ListMusic,
  LogOut,
  Music2,
  Pause,
  Play,
  Plus,
  Radio,
  Search,
  SkipForward,
  ThumbsUp,
  Trash2,
  UserCheck,
  UserPlus,
  Volume1,
  Volume2,
  VolumeX,
  WandSparkles,
  X,
} from "lucide-react";
import AccountModal, { AuthUser } from "../components/AccountModal";
import AIConsole from "../components/AIConsole";
import AudioVisualizer from "../components/AudioVisualizer";
import GlassAudioPlayer from "../components/GlassAudioPlayer";
import ListenerDashboard from "../components/ListenerDashboard";
import ListenerQueriesPanel from "../components/ListenerQueriesPanel";
import LiveQueuePanel, { type SongEngagementSummary } from "../components/LiveQueuePanel";
import OperationsWorkspace from "../components/OperationsWorkspace";
import {
  RADIOPILOT_NAVIGATE_EVENT,
  RADIOPILOT_VIEW_EVENT,
  type RadioPilotNavTarget,
  type RadioPilotView,
} from "../components/SiteFooter";
import { usePersistentAudio } from "../components/PersistentAudioProvider";
import SongArtwork from "../components/SongArtwork";
import StationClock from "../components/StationClock";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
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
  engagement?: Record<number, SongEngagementSummary>;
};

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "";
  const total = Math.round(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

function formatApiError(detail: unknown): string {
  if (!detail) return "Request failed";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const field = Array.isArray((item as { loc?: unknown[] }).loc)
            ? (item as { loc: unknown[] }).loc.slice(1).join(".")
            : "";
          const msg = (item as { msg?: string }).msg || (item as { message?: string }).message || JSON.stringify(item);
          return field ? `${field}: ${msg}` : String(msg);
        }
        return String(item);
      })
      .join("; ");
  }
  if (typeof detail === "object" && detail !== null) {
    if ("msg" in detail) return String((detail as { msg: unknown }).msg);
    if ("message" in detail) return String((detail as { message: unknown }).message);
    return JSON.stringify(detail);
  }
  return String(detail);
}

async function request(path: string, token: string, init: RequestInit = {}) {
  const response = await fetch(`${API}${path}`, {
    ...init,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", ...init.headers },
  });
  if (!response.ok) {
    const raw = await response.json().catch(() => ({ detail: response.statusText }));
    const errorMsg = formatApiError(raw?.detail ?? response.statusText);
    const error = new Error(errorMsg) as Error & {
      status?: number;
    };
    error.status = response.status;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

export default function Home() {
  const [token, setToken] = useState<string | null>(null);
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [pendingQueriesCount, setPendingQueriesCount] = useState(0);
  const [station, setStation] = useState<Station | null>(null);
  const [songs, setSongs] = useState<Song[]>([]);
  const [engagementCounts, setEngagementCounts] = useState<Record<number, SongEngagementSummary>>({});
  const [quickFilter, setQuickFilter] = useState("");
  const [quickSortMode, setQuickSortMode] = useState<"all" | "top">("all");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [navSection, setNavSection] = useState<"dashboard" | "queries" | "library" | "playlists" | "scheduler" | "ai">("dashboard");
  const [operationsTab, setOperationsTab] = useState<"library" | "playlists" | "scheduler" | "ads" | "logs">("library");
  const [lastVolume, setLastVolume] = useState<number>(75);
  const [localVolume, setLocalVolume] = useState<number>(75);
  const isChangingVolumeRef = useRef<boolean>(false);
  const volumeDebounceTimerRef = useRef<NodeJS.Timeout | null>(null);
  const {
    audioRef,
    audioUrl,
    analyser,
    isPlaying: localAudioPlaying,
    audioBlocked,
    audioError,
    clearAudioError,
    playbackRate,
    setPlaybackRate,
    isLooping,
    toggleLoop,
    crossfadeSeconds,
    isCrossfading,
    isDucked,
    duckVolumePercent,
    syncPlayerToLivePosition,
    setVolumeOverride,
    syncSession,
    clearSession,
    pushStation,
  } = usePersistentAudio();

  useEffect(() => {
    if (audioError) {
      setError(audioError);
    } else if (!audioBlocked) {
      setError((prev) =>
        prev === "Click the audio player once to allow sound in this browser." ? "" : prev
      );
    }
  }, [audioError, audioBlocked]);

  const clearAuthSession = () => {
    localStorage.removeItem("radiopilot_token");
    localStorage.removeItem("radiopilot_refresh_token");
    clearSession();
    setToken(null);
    setCurrentUser(null);
    setStation(null);
    setSongs([]);
    setAccountOpen(false);
  };

  const tryRefreshSession = async (): Promise<string | null> => {
    const refreshToken = localStorage.getItem("radiopilot_refresh_token");
    if (!refreshToken) return null;
    try {
      const pair = await request("/auth/refresh", "", {
        method: "POST",
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (pair?.access_token) {
        localStorage.setItem("radiopilot_token", pair.access_token);
        if (pair.refresh_token) {
          localStorage.setItem("radiopilot_refresh_token", pair.refresh_token);
        }
        setToken(pair.access_token);
        return pair.access_token;
      }
    } catch {
      return null;
    }
    return null;
  };

  const isStudioOperator = Boolean(
    currentUser && ["admin", "rj", "producer"].includes(currentUser.role.toLowerCase())
  );

  const handleNav = (target: "dashboard" | "queries" | "library" | "playlists" | "scheduler" | "ai") => {
    setNavSection(target);
    if (target === "dashboard") {
      window.scrollTo({ top: 0, behavior: "smooth" });
    } else if (target === "queries") {
      const el = document.getElementById("admin-queries-section");
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (target === "library" || target === "playlists" || target === "scheduler") {
      setOperationsTab(target);
      const el = document.getElementById("operations-section");
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (target === "ai") {
      const el = document.getElementById("ai-console-section");
      el?.scrollIntoView({ behavior: "smooth" });
    }
  };

  const refresh = async (activeToken = token) => {
    if (!activeToken) return;
    const me: AuthUser = await request("/auth/me", activeToken);
    setCurrentUser(me);
    const operator = ["admin", "rj", "producer"].includes(me.role.toLowerCase());
    if (!operator) {
      const current = await request("/station/status", activeToken);
      setStation(current);
      pushStation(current);
      setSongs([]);
      return;
    }
    const [current, library, engagementState] = await Promise.all([
      request("/station/status", activeToken),
      request("/library/songs", activeToken),
      request("/station/engagement?limit=25", activeToken).catch(() => null),
    ]);
    setStation(current);
    pushStation(current);
    setSongs(library);
    if (engagementState?.counts && typeof engagementState.counts === "object") {
      setEngagementCounts(engagementState.counts);
    }
  };

  useEffect(() => {
    const stored = localStorage.getItem("radiopilot_token");
    if (stored) setToken(stored);
  }, []);

  useEffect(() => {
    if (!token || !currentUser) return;
    syncSession(token, currentUser.role);
  }, [token, currentUser, syncSession]);

  useEffect(() => {
    if (!token) return;
    void refresh(token).catch(async (e: Error & { status?: number }) => {
      if (e.status === 401) {
        const renewed = await tryRefreshSession();
        if (renewed) {
          await refresh(renewed).catch(() => {
            clearAuthSession();
            setError("Your session expired. Please sign in again.");
          });
          return;
        }
        clearAuthSession();
        setError("Your session expired. Please sign in again.");
      } else setError(e.message);
    });
  }, [token]);

  useEffect(() => {
    const view: RadioPilotView = !token
      ? "auth"
      : !currentUser
      ? "auth"
      : isStudioOperator
      ? "operator"
      : "listener";
    document.documentElement.dataset.radiopilotView = view;
    window.dispatchEvent(new CustomEvent(RADIOPILOT_VIEW_EVENT, { detail: view }));
  }, [token, currentUser, isStudioOperator]);

  useEffect(() => {
    const handleAuthNavigate = (event: Event) => {
      const target = (event as CustomEvent<RadioPilotNavTarget>).detail;
      if (target === "login" || target === "register") {
        setAuthMode(target);
        setError("");
        setConfirmPassword("");
      }
    };
    window.addEventListener(RADIOPILOT_NAVIGATE_EVENT, handleAuthNavigate);
    return () => window.removeEventListener(RADIOPILOT_NAVIGATE_EVENT, handleAuthNavigate);
  }, []);

  useEffect(() => {
    if (!token || !isStudioOperator) return;
    const timer = window.setInterval(() => void refresh().catch(() => undefined), 2500);
    const handleStationRefresh = () => {
      void refresh().catch(() => undefined);
    };
    const handleStateUpdate = (event: Event) => {
      const next = (event as CustomEvent<Station>).detail;
      if (next) {
        setStation(next);
        pushStation(next);
      }
    };
    const handleFooterNavigate = (event: Event) => {
      const target = (event as CustomEvent<RadioPilotNavTarget>).detail;
      if (
        target === "dashboard" ||
        target === "queries" ||
        target === "library" ||
        target === "playlists" ||
        target === "scheduler" ||
        target === "ai"
      ) {
        setNavSection(target);
        if (target === "library" || target === "playlists" || target === "scheduler") {
          setOperationsTab(target);
        }
      }
    };
    window.addEventListener("station-refresh", handleStationRefresh);
    window.addEventListener("station-state-update", handleStateUpdate);
    window.addEventListener(RADIOPILOT_NAVIGATE_EVENT, handleFooterNavigate);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("station-refresh", handleStationRefresh);
      window.removeEventListener("station-state-update", handleStateUpdate);
      window.removeEventListener(RADIOPILOT_NAVIGATE_EVENT, handleFooterNavigate);
    };
  }, [token, isStudioOperator]);

  // Sync volume from station status when user is not actively dragging slider
  useEffect(() => {
    if (station?.volume !== undefined && !isChangingVolumeRef.current) {
      setLocalVolume(station.volume);
      setVolumeOverride(station.volume, false);
    }
  }, [station?.volume, setVolumeOverride]);

  const title = useMemo(() => {
    if (station?.ad_broadcasting && station.current_ad) {
      return `${station.current_ad.name} — Sponsor Ad (${station.current_ad.spot_index}/${station.current_ad.total_spots})`;
    }
    return station?.current_song ? `${station.current_song.title} — ${station.current_song.artist}` : "No track on air";
  }, [station]);

  const filteredSongs = useMemo(() => {
    const q = quickFilter.trim().toLowerCase();
    const matched = q
      ? songs.filter((s) => s.title.toLowerCase().includes(q) || s.artist.toLowerCase().includes(q))
      : [...songs];
    if (quickSortMode === "top") {
      return [...matched].sort((a, b) => (engagementCounts[b.id]?.score ?? 0) - (engagementCounts[a.id]?.score ?? 0));
    }
    return matched;
  }, [songs, quickFilter, quickSortMode, engagementCounts]);

  const invoke = async (path: string, init?: RequestInit) => {
    try {
      setError("");
      await request(path, token!, init);
      await refresh();
      window.dispatchEvent(new Event("station-refresh"));
    } catch (invokeError) {
      setError(invokeError instanceof Error ? invokeError.message : "Request failed");
    }
  };

  const submitAuth = async (event: FormEvent) => {
    event.preventDefault();
    setError("");

    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setError("Please enter your email address.");
      return;
    }
    if (authMode === "register") {
      if (password.length < 8) {
        setError("Password must be at least 8 characters.");
        return;
      }
      if (password !== confirmPassword) {
        setError("Passwords do not match.");
        return;
      }
    }

    setLoading(true);
    try {
      const endpoint = authMode === "register" ? "/auth/register" : "/auth/login";
      const result = await request(endpoint, "", {
        method: "POST",
        body: JSON.stringify({ email: trimmedEmail, password }),
      });
      localStorage.setItem("radiopilot_token", result.access_token);
      if (result.refresh_token) {
        localStorage.setItem("radiopilot_refresh_token", result.refresh_token);
      }
      setPassword("");
      setConfirmPassword("");
      setToken(result.access_token);
    } catch (authError) {
      setError(authError instanceof Error ? authError.message : authMode === "register" ? "Sign up failed" : "Login failed");
    } finally {
      setLoading(false);
    }
  };

  const handleVolumeChange = (value: number) => {
    isChangingVolumeRef.current = true;
    setLocalVolume(value);
    setVolumeOverride(value, true);
    if (value > 0) setLastVolume(value);

    // Debounce backend sync so continuous dragging doesn't freeze the UI with HTTP requests
    if (volumeDebounceTimerRef.current) {
      clearTimeout(volumeDebounceTimerRef.current);
    }
    volumeDebounceTimerRef.current = setTimeout(() => {
      isChangingVolumeRef.current = false;
      setVolumeOverride(value, false);
      if (token) {
        void request("/station/volume", token, {
          method: "PUT",
          body: JSON.stringify({ volume: value }),
        })
          .then(() => {
            setStation((prev) => {
              const next = prev ? { ...prev, volume: value } : null;
              pushStation(next);
              return next;
            });
          })
          .catch(() => undefined);
      }
    }, 120);
  };

  const handleVolumeCommit = () => {
    if (volumeDebounceTimerRef.current) {
      clearTimeout(volumeDebounceTimerRef.current);
      volumeDebounceTimerRef.current = null;
    }
    isChangingVolumeRef.current = false;
    setVolumeOverride(localVolume, false);
    if (token) {
      void request("/station/volume", token, {
        method: "PUT",
        body: JSON.stringify({ volume: localVolume }),
      })
        .then(() => {
          setStation((prev) => {
            const next = prev ? { ...prev, volume: localVolume } : null;
            pushStation(next);
            return next;
          });
        })
        .catch(() => undefined);
    }
  };

  const toggleMute = () => {
    const current = localVolume;
    let target = 0;
    if (current > 0) {
      setLastVolume(current);
      target = 0;
    } else {
      target = lastVolume > 0 ? lastVolume : 75;
    }
    setLocalVolume(target);
    setVolumeOverride(target, false);
    if (volumeDebounceTimerRef.current) {
      clearTimeout(volumeDebounceTimerRef.current);
      volumeDebounceTimerRef.current = null;
    }
    isChangingVolumeRef.current = false;
    if (token) {
      void request("/station/volume", token, {
        method: "PUT",
        body: JSON.stringify({ volume: target }),
      })
        .then(() => {
          setStation((prev) => {
            const next = prev ? { ...prev, volume: target } : null;
            pushStation(next);
            return next;
          });
        })
        .catch(() => undefined);
    }
  };

  const deleteSong = async (song: Song) => {
    if (!window.confirm(`Delete ${song.title} from the library?`)) return;
    await invoke(`/library/songs/${song.id}`, { method: "DELETE" });
  };

  const clearQueue = async () => {
    if (!station?.queue.length) return;
    if (!window.confirm(`Clear all ${station.queue.length} track(s) from the live queue?`)) return;
    await invoke("/station/queue", { method: "DELETE" });
  };

  const moveQueueItem = async (fromIndex: number, toIndex: number, song: Song) => {
    if (fromIndex === toIndex || !station || !token) return;
    const nextQueue = [...station.queue];
    if (fromIndex < 0 || fromIndex >= nextQueue.length || toIndex < 0 || toIndex >= nextQueue.length) {
      return;
    }
    const [moved] = nextQueue.splice(fromIndex, 1);
    nextQueue.splice(toIndex, 0, moved);
    setStation((prev) => (prev ? { ...prev, queue: nextQueue } : null));
    try {
      setError("");
      const updated: Station = await request("/station/queue/order", token, {
        method: "PUT",
        body: JSON.stringify({ from_index: fromIndex, to_index: toIndex, song_id: song.id }),
      });
      if (updated) setStation(updated);
      window.dispatchEvent(new Event("station-refresh"));
    } catch (moveError) {
      setError(moveError instanceof Error ? moveError.message : "Could not reorder queue");
      await refresh().catch(() => undefined);
    }
  };

  const removeQueueItem = async (index: number, song: Song) => {
    if (!station || !token) return;
    const nextQueue = station.queue.filter((_, idx) => idx !== index);
    setStation((prev) => (prev ? { ...prev, queue: nextQueue } : null));
    try {
      setError("");
      const updated: Station = await request(`/station/queue/${index}?song_id=${song.id}`, token, {
        method: "DELETE",
      });
      if (updated) setStation(updated);
      window.dispatchEvent(new Event("station-refresh"));
    } catch (removeError) {
      setError(removeError instanceof Error ? removeError.message : "Could not remove item from queue");
      await refresh().catch(() => undefined);
    }
  };

  const sortQueueByVotes = async () => {
    if (!token) return;
    try {
      setError("");
      const updated: Station = await request("/station/queue/sort-by-votes", token, { method: "POST" });
      if (updated) setStation(updated);
      window.dispatchEvent(new Event("station-refresh"));
    } catch (sortError) {
      setError(sortError instanceof Error ? sortError.message : "Could not sort queue by votes");
    }
  };

  const deleteAllSongs = async () => {
    if (!songs.length) return;
    if (
      !window.confirm(
        `Delete ALL ${songs.length} song(s) from the music library? This will also remove them from every playlist and clear the live queue.`
      )
    )
      return;
    await invoke("/library/songs", { method: "DELETE" });
  };

  if (!token)
    return (
      <main className="relative grid min-h-screen place-items-center p-6 overflow-hidden">
        {/* Hardware-Accelerated Ambient Light Backdrop */}
        <div className="liquid-ambient-bg" />

        <form id="auth-panel" onSubmit={submitAuth} className="panel login-card scroll-mt-6 relative z-10 w-full max-w-md space-y-5 p-8">
          <div className="flex items-center gap-3">
            <div className="grid h-12 w-12 place-items-center rounded-2xl bg-[#00CEC8] text-[#032023] shadow-lg shadow-[#00CEC8]/25">
              <Radio size={24} />
            </div>
            <div>
              <h1 className="text-2xl font-extrabold text-white tracking-tight">RadioPilot AI</h1>
              <p className="text-xs text-slate-400">Hybrid FM Broadcast & Automation</p>
            </div>
          </div>

          <div className="glass-capsule-bar grid grid-cols-2 gap-1 p-1 text-xs">
            <button
              type="button"
              onClick={() => {
                setAuthMode("login");
                setError("");
                setConfirmPassword("");
              }}
              className={`glass-capsule-btn flex items-center justify-center gap-1.5 py-2 ${
                authMode === "login" ? "glass-capsule-btn-active" : ""
              }`}
            >
              <UserCheck size={13} /> Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setAuthMode("register");
                setError("");
                setConfirmPassword("");
              }}
              className={`glass-capsule-btn flex items-center justify-center gap-1.5 py-2 ${
                authMode === "register" ? "glass-capsule-btn-active" : ""
              }`}
            >
              <UserPlus size={13} /> Create Account
            </button>
          </div>

          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
            Email Address
            <input
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@radiopilot.local"
              autoComplete="email"
              required
              className="glass-input mt-2 w-full p-3 text-sm text-white placeholder-slate-500 focus:outline-none"
              type="email"
            />
          </label>

          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
            Password
            <div className="relative mt-2">
              <input
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={authMode === "register" ? "At least 8 characters" : "Enter your password"}
                autoComplete={authMode === "register" ? "new-password" : "current-password"}
                required
                minLength={8}
                className="glass-input w-full p-3 pr-10 text-sm text-white placeholder-slate-500 focus:outline-none"
                type={showPassword ? "text" : "password"}
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                className="absolute right-3 top-3 text-slate-400 hover:text-white transition"
                aria-label={showPassword ? "Hide password" : "Show password"}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </label>

          {authMode === "register" && (
            <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
              Confirm Password
              <input
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Re-enter your password"
                autoComplete="new-password"
                required
                minLength={8}
                className="glass-input mt-2 w-full p-3 text-sm text-white placeholder-slate-500 focus:outline-none"
                type={showPassword ? "text" : "password"}
              />
            </label>
          )}

          {error && <p className="liquid-popup rounded-2xl bg-rose-500/15 border border-rose-500/35 px-4 py-2.5 text-xs text-rose-300 font-medium shadow-md">{error}</p>}

          <button
            disabled={loading}
            className="w-full rounded-xl bg-[#00CEC8] hover:bg-[#00b5af] py-3.5 text-sm font-bold text-[#032023] shadow-lg shadow-[#00CEC8]/30 transition disabled:opacity-50"
          >
            {loading
              ? authMode === "register"
                ? "Creating account..."
                : "Signing in..."
              : authMode === "register"
              ? "Create Account & Enter"
              : "Enter Station Control"}
          </button>

          <p className="text-center text-[11px] text-slate-400">
            {authMode === "register"
              ? "New accounts open the Listener Dashboard linked to the Station Admin Panel."
              : "Don't have an account yet? Switch to Create Account above."}
          </p>
        </form>
      </main>
    );

  if (!currentUser)
    return (
      <main className="relative grid min-h-screen place-items-center p-6 overflow-hidden">
        <div className="liquid-ambient-bg" />
        <div className="panel relative z-10 flex items-center gap-3 px-6 py-4 text-sm text-slate-200">
          <Radio size={18} className="animate-pulse text-[#00CEC8]" />
          <span>Loading your RadioPilot AI workspace...</span>
        </div>
      </main>
    );

  if (!isStudioOperator)
    return (
      <>
        <ListenerDashboard
          token={token}
          user={currentUser}
          onOpenAccount={() => setAccountOpen(true)}
          onSignOut={clearAuthSession}
          onSessionExpired={() => {
            clearAuthSession();
            setError("Your session expired. Please sign in again.");
          }}
        />
        {accountOpen && (
          <AccountModal
            token={token}
            user={currentUser}
            onClose={() => setAccountOpen(false)}
            onSignOut={clearAuthSession}
          />
        )}
      </>
    );

  return (
    <main className="relative min-h-screen p-4 md:p-8 overflow-x-hidden">
      {/* Hardware-Accelerated Ambient Light Backdrop */}
      <div className="liquid-ambient-bg" />

      <div className="relative z-10">
        {/* Top Dashboard Tile (Unified Liquid Glassmorphism matching all other tiles) */}
        <header className="panel mx-auto mb-7 flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-3.5">
          {/* Left: Brand Icon & Title */}
          <div className="flex items-center gap-3">
            <div className="grid h-11 w-11 place-items-center rounded-2xl bg-white/10 border border-white/20 text-white shadow-inner">
              <Radio size={22} className="text-white" />
            </div>
            <div>
              <h1 className="text-base font-bold text-white tracking-wide">RadioPilot AI</h1>
              <p className="text-[11px] text-slate-400">FM Broadcast Ops Center</p>
            </div>
          </div>

          {/* Center: The Signature Floating Capsule Nav Bar */}
          <nav className="glass-capsule-bar flex items-center gap-1 p-1.5 text-xs">
            <button
              onClick={() => handleNav("dashboard")}
              className={`glass-capsule-btn ${navSection === "dashboard" ? "glass-capsule-btn-active" : ""}`}
            >
              Dashboard
            </button>
            <button
              onClick={() => handleNav("queries")}
              className={`glass-capsule-btn flex items-center gap-1.5 ${navSection === "queries" ? "glass-capsule-btn-active" : ""}`}
            >
              <span>Queries</span>
              {pendingQueriesCount > 0 && (
                <span className="rounded-full bg-[#EB4203] px-1.5 py-0.5 text-[10px] font-bold text-white">
                  {pendingQueriesCount}
                </span>
              )}
            </button>
            <button
              onClick={() => handleNav("library")}
              className={`glass-capsule-btn ${navSection === "library" ? "glass-capsule-btn-active" : ""}`}
            >
              Library
            </button>
            <button
              onClick={() => handleNav("playlists")}
              className={`glass-capsule-btn ${navSection === "playlists" ? "glass-capsule-btn-active" : ""}`}
            >
              Playlists
            </button>
            <button
              onClick={() => handleNav("scheduler")}
              className={`glass-capsule-btn ${navSection === "scheduler" ? "glass-capsule-btn-active" : ""}`}
            >
              Scheduler
            </button>
            <button
              onClick={() => handleNav("ai")}
              className={`glass-capsule-btn ${navSection === "ai" ? "glass-capsule-btn-active" : ""}`}
            >
              AI Studio
            </button>
          </nav>

          {/* Right: Studio Broadcast Clock & Operator Profile Capsule */}
          <div className="flex flex-wrap items-center gap-2.5">
            <StationClock />
            <button
              type="button"
              onClick={() => setAccountOpen(true)}
              className="glass-capsule-bar flex items-center gap-2 px-3 py-1.5 text-xs hover:border-[#00CEC8]/50 transition cursor-pointer"
              title="Account settings & team users"
            >
              <span className="relative flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#EB4203] opacity-75"></span>
                <span className="relative inline-flex h-2 w-2 rounded-full bg-[#EB4203]"></span>
              </span>
              <span className="font-semibold text-slate-200">On Air</span>
              <span className="text-slate-600">|</span>
              <span className="max-w-[140px] truncate text-slate-200">{currentUser?.email ?? "Account"}</span>
              {currentUser?.role && (
                <span className="rounded-full bg-[#00CEC8]/20 px-1.5 py-0.5 text-[10px] font-bold uppercase text-[#00CEC8]">
                  {currentUser.role}
                </span>
              )}
            </button>
            <button
              onClick={clearAuthSession}
              className="glass-capsule-bar grid h-9 w-9 place-items-center rounded-full text-slate-400 hover:text-white transition cursor-pointer"
              title="Sign out"
            >
              <LogOut size={14} />
            </button>
          </div>
        </header>

      <section className="mx-auto grid max-w-7xl gap-5 lg:grid-cols-[1.6fr_1fr]">
        <div className="min-w-0 space-y-5">
          {/* NOW PLAYING / ACTIVITY PANEL */}
          <section className="panel p-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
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
                {station?.pending_ad_break && !station?.ad_broadcasting && (
                  <span className="rounded-full border border-[#FF9C5F]/45 bg-[#FF9C5F]/15 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-[#FF9C5F]">
                    Ad Break Next
                  </span>
                )}
              </div>
              <button
                aria-label="Toggle autopilot"
                onClick={() =>
                  void invoke(station?.mode === "AUTOPILOT" ? "/ai/autopilot/stop" : "/ai/autopilot/start", {
                    method: "POST",
                  })
                }
                className={
                  station?.mode === "AUTOPILOT"
                    ? "badge-turquoise"
                    : "badge-cream"
                }
              >
                <WandSparkles size={13} />
                {station?.mode === "AUTOPILOT" ? "AUTOPILOT ACTIVE" : "MANUAL MODE"}
              </button>
            </div>

            {/* Title Section (Liquid Track Bloom Transition on Song Switch) */}
            <div
              key={station?.current_song?.id ? `${station.current_song.id}-${station.playback_revision}` : "idle"}
              className="mt-8 flex items-center gap-4 liquid-track-switch"
            >
              <SongArtwork
                songId={station?.ad_broadcasting ? null : station?.current_song?.id}
                title={station?.ad_broadcasting ? station.current_ad?.name : station?.current_song?.title}
                size="lg"
                className="ring-1 ring-[#00CEC8]/25"
              />
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  {station?.ad_broadcasting ? "Now Airing · Sponsor Break" : "Now Playing"}
                </p>
                <h2 className="mt-1 text-2xl md:text-3xl font-extrabold text-white tracking-tight break-words">{title}</h2>
                {station?.current_song && (() => {
                  const activeStats = station.engagement?.[station.current_song.id];
                  if (!activeStats || (!activeStats.likes && !activeStats.fires && !activeStats.upvotes)) {
                    return null;
                  }
                  return (
                    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                      <span className="inline-flex items-center gap-1 rounded-full border border-[#00CEC8]/35 bg-[#00CEC8]/15 px-2.5 py-0.5 font-semibold text-[#00CEC8]">
                        <ThumbsUp size={12} /> {activeStats.likes} Likes
                      </span>
                      <span className="inline-flex items-center gap-1 rounded-full border border-[#FF9C5F]/40 bg-[#FF9C5F]/15 px-2.5 py-0.5 font-semibold text-[#FF9C5F]">
                        <Flame size={12} /> {activeStats.fires} Fire
                      </span>
                      {activeStats.upvotes > 0 && (
                        <span className="inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/10 px-2.5 py-0.5 font-semibold text-slate-200">
                          <ArrowBigUp size={13} /> {activeStats.upvotes} Upvotes
                        </span>
                      )}
                    </div>
                  );
                })()}
              </div>
            </div>

            {/* Tri-color Progress Bar (Harmonized 4-Color Palette: #00CEC8, #FF9C5F, #FCEFC3) */}
            <div className="mt-4 space-y-2">
              <div className="flex items-center justify-between text-xs text-slate-400">
                <span>{Math.floor(station?.current_position_seconds ?? 0)}s elapsed</span>
                <span>{station?.current_song?.duration_seconds ? formatDuration(station.current_song.duration_seconds) : "Continuous Broadcast"}</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-white/10 flex">
                <div
                  className="h-full bg-[#00CEC8] transition-all"
                  style={{
                    width: `${Math.min(100, Math.max(12, ((station?.current_position_seconds ?? 0) / (station?.current_song?.duration_seconds || 180)) * 100))}%`,
                  }}
                />
                <div className="h-full bg-[#FF9C5F] w-12 shrink-0 opacity-80" />
                <div className="h-full bg-[#FCEFC3] flex-1 opacity-40" />
              </div>
            </div>

            <div className="mt-4">
              <AudioVisualizer
                analyser={analyser}
                isPlaying={localAudioPlaying || (station?.status === "playing" && !audioBlocked)}
                isNewsBroadcasting={Boolean(station?.news_broadcasting)}
              />
            </div>

            {/* 3 Circular/Squircle Stat Widgets (Direct homage to 8 In Progress / 12 Completed / 14 Up Coming from reference image) */}
            <div className="mt-6 grid grid-cols-3 gap-3">
              <div className="glass-subcard flex flex-col items-center justify-center p-3 text-center">
                <div className="grid h-9 w-9 place-items-center rounded-xl bg-[#00CEC8] text-[#032023] font-bold shadow-md shadow-[#00CEC8]/25">
                  <ListMusic size={18} />
                </div>
                <span className="mt-2 text-xl font-extrabold text-white">{station?.queue.length ?? 0}</span>
                <span className="text-[11px] text-slate-400">In Live Queue</span>
              </div>
              <div className="glass-subcard flex flex-col items-center justify-center p-3 text-center">
                <div className="grid h-9 w-9 place-items-center rounded-xl bg-[#FF9C5F] text-[#2b1102] font-bold shadow-md shadow-[#FF9C5F]/25">
                  <Music2 size={18} />
                </div>
                <span className="mt-2 text-xl font-extrabold text-white">{songs.length}</span>
                <span className="text-[11px] text-slate-400">Library Tracks</span>
              </div>
              <div className="glass-subcard flex flex-col items-center justify-center p-3 text-center">
                <div className="grid h-9 w-9 place-items-center rounded-xl bg-[#FCEFC3] text-[#211802] font-bold shadow-md shadow-[#FCEFC3]/25">
                  <Radio size={18} />
                </div>
                <span className="mt-2 text-xl font-extrabold text-white">{localVolume}%</span>
                <span className="text-[11px] text-slate-400">Master Level</span>
              </div>
            </div>

            {audioUrl && (
              <div className="mt-5">
                <GlassAudioPlayer
                  audioRef={audioRef}
                  audioUrl={audioUrl}
                  isPlaying={station?.status === "playing" && !audioBlocked}
                  renderAudioElement={false}
                  playbackRate={playbackRate}
                  onPlaybackRateChange={setPlaybackRate}
                  isLooping={isLooping}
                  onToggleLoop={toggleLoop}
                  crossfadeSeconds={crossfadeSeconds}
                  isCrossfading={isCrossfading}
                  isDucked={isDucked}
                  duckVolumePercent={duckVolumePercent}
                  onTogglePlay={() => {
                    if (station?.status === "playing" && audioRef.current?.paused) {
                      syncPlayerToLivePosition(false);
                      void audioRef.current
                        .play()
                        .then(() => {
                          clearAudioError();
                          setError("");
                        })
                        .catch(() => undefined);
                      return;
                    }
                    void invoke(
                      station?.status === "playing"
                        ? "/station/pause"
                        : station?.status === "paused"
                        ? "/station/resume"
                        : "/station/play",
                      { method: "POST" }
                    );
                  }}
                  currentSong={station?.current_song}
                  initialPositionSeconds={station?.current_position_seconds ?? 0}
                  playbackRevision={station?.playback_revision}
                />
              </div>
            )}

            {/* Playback Controls (Crisp white circle button matching reference image white bar) */}
            <div className="mt-7 flex items-center gap-4">
              <button
                onClick={() =>
                  void invoke(
                    station?.status === "playing"
                      ? "/station/pause"
                      : station?.status === "paused"
                      ? "/station/resume"
                      : "/station/play",
                    { method: "POST" }
                  )
                }
                className="grid h-14 w-14 place-items-center rounded-full bg-white text-slate-950 shadow-xl shadow-white/20 hover:scale-105 transition"
                title={station?.status === "playing" ? "Pause playback" : "Start playback"}
              >
                {station?.status === "playing" ? <Pause size={24} /> : <Play size={24} className="ml-1" />}
              </button>
              <button
                onClick={() => void invoke("/station/skip", { method: "POST" })}
                className="glass-subcard grid h-14 w-14 place-items-center text-slate-300 hover:text-white"
                title="Skip to next track"
              >
                <SkipForward size={20} />
              </button>
              <div className="ml-2 flex flex-1 items-center gap-3">
                <button
                  type="button"
                  onClick={toggleMute}
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-xl border border-white/10 bg-white/5 text-slate-300 hover:text-white hover:border-white/20 hover:bg-white/10 transition cursor-pointer backdrop-blur-md shadow-sm active:scale-95"
                  title={localVolume === 0 ? "Unmute audio (Click to restore)" : "Mute audio (Click to mute)"}
                  aria-label={localVolume === 0 ? "Unmute audio" : "Mute audio"}
                >
                  {localVolume === 0 ? (
                    <VolumeX size={19} className="text-[#EB4203] animate-in zoom-in-75 duration-150" />
                  ) : localVolume < 40 ? (
                    <Volume1 size={19} className="text-slate-300 hover:text-[#00CEC8] transition" />
                  ) : (
                    <Volume2 size={19} className="text-slate-300 hover:text-[#00CEC8] transition" />
                  )}
                </button>
                <input
                  aria-label="Volume"
                  value={localVolume}
                  type="range"
                  min="0"
                  max="100"
                  className="w-full accent-[#00CEC8] cursor-pointer touch-none"
                  onInput={(e) => handleVolumeChange(Number(e.currentTarget.value))}
                  onChange={(e) => handleVolumeChange(Number(e.currentTarget.value))}
                  onPointerUp={handleVolumeCommit}
                  onMouseUp={handleVolumeCommit}
                  onTouchEnd={handleVolumeCommit}
                />
                <span className="font-mono text-sm text-slate-300 w-8 text-right shrink-0">
                  {localVolume}
                </span>
              </div>
            </div>
          </section>

          {/* LIVE QUEUE PANEL */}
          <LiveQueuePanel
            queue={station?.queue ?? []}
            engagement={station?.engagement}
            formatDuration={formatDuration}
            onClearQueue={clearQueue}
            onMoveItem={moveQueueItem}
            onRemoveItem={removeQueueItem}
            onSortByVotes={sortQueueByVotes}
          />

          {/* AI CONSOLE */}
          <div id="ai-console-section" className="scroll-mt-6">
            <AIConsole
              token={token}
              canChangeVoice={currentUser.role.toLowerCase() === "admin"}
              sessionId={
                currentUser
                  ? currentUser.email === "admin@radiopilot.local"
                    ? "dashboard"
                    : `user-${currentUser.id}`
                  : "dashboard"
              }
            />
          </div>
        </div>

        {/* RIGHT COLUMN */}
        <aside className="min-w-0 space-y-5">
          <div id="operations-section" className="relative z-30 scroll-mt-6">
            <OperationsWorkspace
              token={token}
              songs={songs}
              refresh={async () => refresh()}
              activeTab={operationsTab}
              onTabChange={(t) => {
                setOperationsTab(t);
                if (t === "library" || t === "playlists" || t === "scheduler") {
                  setNavSection(t);
                }
              }}
            />
          </div>

          {/* QUICK QUEUE PANEL */}
          <section className="panel p-5 relative z-10">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-white/10">
              <div className="flex items-center gap-2">
                <h2 className="font-bold text-sm text-slate-100">Quick queue</h2>
                <span className="glass-capsule px-2.5 py-0.5 text-[11px] font-medium text-slate-300">
                  {quickFilter ? `${filteredSongs.length}/${songs.length}` : songs.length}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                {songs.length > 0 && (
                  <div className="inline-flex rounded-lg border border-white/10 bg-white/[0.04] p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setQuickSortMode("all")}
                      className={`rounded-md px-2 py-0.5 font-semibold transition ${
                        quickSortMode === "all" ? "bg-white/15 text-white" : "text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      All
                    </button>
                    <button
                      type="button"
                      onClick={() => setQuickSortMode("top")}
                      className={`rounded-md px-2 py-0.5 font-semibold transition ${
                        quickSortMode === "top"
                          ? "bg-[#00CEC8]/25 text-[#00CEC8]"
                          : "text-slate-400 hover:text-slate-200"
                      }`}
                      title="Sort library by listener Likes, Fires, and Upvotes"
                    >
                      Top Rated
                    </button>
                  </div>
                )}
                {songs.length > 0 && (
                  <button
                    onClick={() => void deleteAllSongs()}
                    className="flex items-center gap-1 rounded-lg bg-rose-500/10 border border-rose-500/25 px-2 py-1 text-[11px] font-semibold text-rose-300 hover:bg-rose-500/20 transition"
                    title="Delete all songs from library"
                  >
                    <Trash2 size={12} /> Delete all
                  </button>
                )}
              </div>
            </div>

            {/* Quick search/filter input when there are songs */}
            {songs.length > 3 && (
              <div className="mt-3 relative">
                <Search size={13} className="absolute left-3 top-2.5 text-slate-400 pointer-events-none" />
                <input
                  value={quickFilter}
                  onChange={(e) => setQuickFilter(e.target.value)}
                  placeholder="Filter songs by title or artist..."
                  className="glass-input w-full py-1.5 pl-8 pr-7 text-xs text-slate-200 placeholder-slate-500 focus:outline-none"
                />
                {quickFilter && (
                  <button
                    onClick={() => setQuickFilter("")}
                    className="absolute right-2.5 top-2 text-slate-500 hover:text-slate-300"
                    title="Clear filter"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
            )}

            {/* Compact scrollable list of tracks (Styled with dark glass cards) */}
            <div className="mt-3 max-h-[380px] space-y-2 overflow-y-auto pr-1">
              {filteredSongs.map((song) => {
                const duration = formatDuration(song.duration_seconds);
                const stats = engagementCounts[song.id];
                return (
                  <div
                    key={song.id}
                    className="glass-subcard group flex items-center justify-between gap-2 p-2.5"
                  >
                    <button
                      onClick={() =>
                        void invoke("/station/queue", {
                          method: "POST",
                          body: JSON.stringify({ song_id: song.id }),
                        })
                      }
                      className="min-w-0 flex-1 text-left"
                      title={`Click to queue ${song.title}`}
                    >
                      <div className="flex items-center gap-1.5 min-w-0">
                        <p className="truncate text-xs font-medium text-slate-200 group-hover:text-[#00CEC8] transition">
                          {song.title}
                        </p>
                        {duration && (
                          <span className="shrink-0 rounded-full border border-white/15 bg-white/10 px-2 py-0.5 font-mono text-[10px] font-semibold text-[#00CEC8]">
                            {duration}
                          </span>
                        )}
                        {Boolean(stats?.likes) && (
                          <span className="inline-flex shrink-0 items-center gap-0.5 text-[10px] font-semibold text-[#00CEC8]">
                            <ThumbsUp size={10} /> {stats?.likes}
                          </span>
                        )}
                        {Boolean(stats?.fires) && (
                          <span className="inline-flex shrink-0 items-center gap-0.5 text-[10px] font-semibold text-[#FF9C5F]">
                            <Flame size={10} /> {stats?.fires}
                          </span>
                        )}
                      </div>
                      <p className="truncate text-[11px] text-slate-400">{song.artist}</p>
                    </button>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        onClick={() =>
                          void invoke("/station/queue", {
                            method: "POST",
                            body: JSON.stringify({ song_id: song.id }),
                          })
                        }
                        className="rounded-lg p-1.5 text-slate-400 opacity-70 group-hover:opacity-100 hover:bg-[#00CEC8]/20 hover:text-[#00CEC8] transition"
                        title="Add to live queue"
                      >
                        <Plus size={14} />
                      </button>
                      <button
                        onClick={() => void deleteSong(song)}
                        aria-label={`Delete ${song.title}`}
                        className="rounded-lg p-1.5 text-slate-400 opacity-70 group-hover:opacity-100 hover:bg-rose-500/20 hover:text-rose-300 transition"
                        title="Delete song"
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>
                );
              })}

              {!songs.length && (
                <p className="muted py-4 text-center text-xs">Upload a song in the Library tab first.</p>
              )}

              {songs.length > 0 && !filteredSongs.length && (
                <p className="muted py-4 text-center text-xs">No songs match &ldquo;{quickFilter}&rdquo;</p>
              )}
            </div>

            {error && <p className="mt-3 text-xs text-rose-400">{error}</p>}
          </section>

          {/* ADMIN LISTENER QUERIES & SONG REQUESTS */}
          <ListenerQueriesPanel
            token={token}
            songs={songs}
            onResolved={() => refresh()}
            onPendingCountChange={setPendingQueriesCount}
          />
        </aside>
      </section>
      </div>

      {accountOpen && currentUser && (
        <AccountModal
          token={token}
          user={currentUser}
          onClose={() => setAccountOpen(false)}
          onSignOut={clearAuthSession}
        />
      )}
    </main>
  );
}

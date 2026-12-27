"use client";

import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { useLiveAudioSync, usePrefetchedAudioUrl, type SyncedStationState } from "./useLiveAudioSync";
import { useMediaSession } from "./useMediaSession";
import { RADIOPILOT_VIEW_EVENT, type RadioPilotView } from "./SiteFooter";
import {
  DEFAULT_CROSSFADE_SECONDS,
  DEFAULT_DUCK_PERCENT,
  clampCrossfadeSeconds,
  computeDuckedVolume,
  launchOutgoingCrossfade,
  rampElementVolume,
} from "./audioCrossfade";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
const WS_URL =
  process.env.NEXT_PUBLIC_WS_URL ?? `${API.replace(/^http/, "ws").replace(/\/$/, "")}/ws/state`;

export type PersistentStationState = NonNullable<SyncedStationState> & {
  mode?: string;
  volume?: number;
  crossfade_seconds?: number;
  crossfade_active?: boolean;
  ducked?: boolean;
  duck_volume?: number | null;
  queue?: Array<{ id: number }>;
};

type SharedAudioGraph = {
  context: AudioContext;
  analyser: AnalyserNode;
  connectedDecks: WeakSet<HTMLAudioElement>;
};

let SHARED_AUDIO_GRAPH: SharedAudioGraph | null = null;

type PersistentAudioContextValue = {
  audioRef: RefObject<HTMLAudioElement | null>;
  audioUrl: string | null;
  station: PersistentStationState | null;
  analyser: AnalyserNode | null;
  isPlaying: boolean;
  audioBlocked: boolean;
  audioError: string;
  clearAudioError: () => void;
  playbackRate: number;
  setPlaybackRate: (rate: number) => void;
  isLooping: boolean;
  toggleLoop: () => void;
  crossfadeSeconds: number;
  isCrossfading: boolean;
  isDucked: boolean;
  duckVolumePercent: number;
  setSpeechDucking: (active: boolean, duckPercent?: number) => void;
  syncPlayerToLivePosition: (force?: boolean) => boolean;
  toggleListenerPlayback: () => void;
  setVolumeOverride: (volume: number | undefined, isDragging: boolean) => void;
  syncSession: (token: string, role: string) => void;
  clearSession: () => void;
  pushStation: (next: PersistentStationState | null) => void;
};

const PersistentAudioContext = createContext<PersistentAudioContextValue | null>(null);

export function usePersistentAudio(): PersistentAudioContextValue {
  const ctx = useContext(PersistentAudioContext);
  if (!ctx) {
    throw new Error("usePersistentAudio must be used inside PersistentAudioProvider");
  }
  return ctx;
}

/**
 * Mounts a single persistent HTMLAudioElement at the App Router layout level so
 * live radio playback continues seamlessly when users navigate between `/`, `/about`,
 * `/library`, `/privacy`, and `/terms` in both Studio Operator and Listener views.
 */
export default function PersistentAudioProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const deck0Ref = useRef<HTMLAudioElement>(null);
  const deck1Ref = useRef<HTMLAudioElement>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [activeDeck, setActiveDeck] = useState<0 | 1>(0);
  const [deckUrls, setDeckUrls] = useState<[string | null, string | null]>([null, null]);
  const activeDeckRef = useRef<0 | 1>(0);
  const deckUrlsRef = useRef<[string | null, string | null]>([null, null]);
  deckUrlsRef.current = deckUrls;

  const getDeckEl = useCallback((idx: 0 | 1): HTMLAudioElement | null => {
    return idx === 0 ? deck0Ref.current : deck1Ref.current;
  }, []);

  const [token, setToken] = useState<string | null>(null);
  const [userRole, setUserRole] = useState<string | null>(null);
  const [station, setStation] = useState<PersistentStationState | null>(null);
  const [volumeOverride, setVolumeOverrideState] = useState<number | undefined>(undefined);
  const [skipVolumeSync, setSkipVolumeSync] = useState<boolean>(false);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [audioBlocked, setAudioBlocked] = useState<boolean>(false);
  const [audioError, setAudioError] = useState<string>("");
  const [playbackRate, setPlaybackRateState] = useState<number>(1);
  const [isLooping, setIsLooping] = useState<boolean>(false);
  const [pausedByListener, setPausedByListener] = useState<boolean>(false);
  const [analyser, setAnalyser] = useState<AnalyserNode | null>(null);
  const [isCrossfading, setIsCrossfading] = useState<boolean>(false);
  const [speechDuckCount, setSpeechDuckCount] = useState<number>(0);
  const [speechDuckPercent, setSpeechDuckPercent] = useState<number>(DEFAULT_DUCK_PERCENT);

  const tokenRef = useRef<string | null>(null);
  const isOperatorRef = useRef<boolean>(false);
  const stationRef = useRef<PersistentStationState | null>(null);
  const isLoopingRef = useRef<boolean>(false);
  const playbackRateRef = useRef<number>(1);
  const audioUrlRef = useRef<string | null>(null);
  const targetBaseLinearRef = useRef<number>(1.0);
  const isDuckedRef = useRef<boolean>(false);
  const duckPercentRef = useRef<number>(DEFAULT_DUCK_PERCENT);
  const crossfadeSecondsRef = useRef<number>(DEFAULT_CROSSFADE_SECONDS);
  const incomingRampActiveRef = useRef<boolean>(false);
  const volumeRampStopRef = useRef<(() => void) | null>(null);
  const outgoingStopRef = useRef<(() => void) | null>(null);
  const incomingFadeDeckRef = useRef<0 | 1 | null>(null);
  const assignedNextUrlRef = useRef<string | null>(null);
  const anticipatedRevRef = useRef<number | null>(null);

  const isOperator = Boolean(userRole && ["admin", "rj", "producer"].includes(userRole.toLowerCase()));

  useEffect(() => {
    if (pathname === "/" || typeof document === "undefined") return;
    const view: RadioPilotView = !token || !userRole ? "auth" : isOperator ? "operator" : "listener";
    document.documentElement.dataset.radiopilotView = view;
    window.dispatchEvent(new CustomEvent(RADIOPILOT_VIEW_EVENT, { detail: view }));
  }, [isOperator, pathname, token, userRole]);
  tokenRef.current = token;
  isOperatorRef.current = isOperator;
  stationRef.current = station;
  isLoopingRef.current = isLooping;
  playbackRateRef.current = playbackRate;

  const clearAudioError = useCallback(() => setAudioError(""), []);

  const syncSession = useCallback((nextToken: string, nextRole: string) => {
    setToken((prev) => (prev === nextToken ? prev : nextToken));
    setUserRole((prev) => (prev === nextRole ? prev : nextRole));
  }, []);

  const clearDeckSlot = useCallback(
    (idx: 0 | 1) => {
      const el = getDeckEl(idx);
      if (el) {
        try {
          el.pause();
          el.removeAttribute("src");
          el.load();
        } catch {
          // Ignore cleanup failure
        }
      }
      setDeckUrls((prev) => {
        const next: [string | null, string | null] = idx === 0 ? [null, prev[1]] : [prev[0], null];
        deckUrlsRef.current = next;
        return next;
      });
    },
    [getDeckEl]
  );

  const clearSession = useCallback(() => {
    volumeRampStopRef.current?.();
    volumeRampStopRef.current = null;
    incomingRampActiveRef.current = false;
    incomingFadeDeckRef.current = null;
    outgoingStopRef.current?.();
    outgoingStopRef.current = null;
    clearDeckSlot(0);
    clearDeckSlot(1);
    activeDeckRef.current = 0;
    audioRef.current = deck0Ref.current;
    assignedNextUrlRef.current = null;
    anticipatedRevRef.current = null;
    setActiveDeck(0);
    setToken(null);
    setUserRole(null);
    setStation(null);
    setVolumeOverrideState(undefined);
    setSkipVolumeSync(false);
    setIsPlaying(false);
    setAudioBlocked(false);
    setAudioError("");
    setPlaybackRateState(1);
    setIsLooping(false);
    setPausedByListener(false);
    setIsCrossfading(false);
    setSpeechDuckCount(0);
    setSpeechDuckPercent(DEFAULT_DUCK_PERCENT);
  }, [clearDeckSlot]);

  const setSpeechDucking = useCallback((active: boolean, duckPercent = DEFAULT_DUCK_PERCENT) => {
    if (active) {
      setSpeechDuckPercent(Math.max(15, Math.min(30, Math.round(duckPercent))));
      setSpeechDuckCount((prev) => prev + 1);
    } else {
      setSpeechDuckCount((prev) => Math.max(0, prev - 1));
    }
  }, []);

  const pushStation = useCallback((next: PersistentStationState | null) => {
    setStation(next);
    if (next && !next.current_song) {
      setIsPlaying(false);
    }
  }, []);

  const setVolumeOverride = useCallback((volume: number | undefined, isDragging: boolean) => {
    setVolumeOverrideState(volume);
    setSkipVolumeSync(isDragging);
  }, []);

  const setPlaybackRate = useCallback((rate: number) => {
    setPlaybackRateState(rate);
    if (deck0Ref.current) deck0Ref.current.playbackRate = rate;
    if (deck1Ref.current) deck1Ref.current.playbackRate = rate;
  }, []);

  const toggleLoop = useCallback(() => {
    setIsLooping((prev) => !prev);
  }, []);

  const refreshStationAndRole = useCallback(async () => {
    const activeToken =
      tokenRef.current ??
      (typeof window !== "undefined" ? localStorage.getItem("radiopilot_token") : null);
    if (!activeToken) return;

    const tryRefresh = async (): Promise<string | null> => {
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

    const fetchStatus = async (tok: string) => {
      if (!userRole) {
        const meRes = await fetch(`${API}/auth/me`, { headers: { Authorization: `Bearer ${tok}` } });
        if (meRes.status === 401) return 401;
        if (meRes.ok) {
          const me = await meRes.json();
          if (me?.role) setUserRole(String(me.role));
        }
      }
      const stRes = await fetch(`${API}/station/status`, { headers: { Authorization: `Bearer ${tok}` } });
      if (stRes.status === 401) return 401;
      if (stRes.ok) {
        const next = (await stRes.json()) as PersistentStationState;
        pushStation(next);
      }
      return stRes.status;
    };

    try {
      const code = await fetchStatus(activeToken);
      if (code === 401) {
        const renewed = await tryRefresh();
        if (renewed) {
          await fetchStatus(renewed);
        }
      }
    } catch {
      // Non-blocking background sync
    }
  }, [pushStation, userRole]);

  // Hydrate token cleanly if app reloads directly on /about, /privacy, or /terms
  useEffect(() => {
    const stored = typeof window !== "undefined" ? localStorage.getItem("radiopilot_token") : null;
    if (stored) {
      setToken(stored);
      void refreshStationAndRole();
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Background poll while away from `/` so track advances and news breaks stay synchronized
  useEffect(() => {
    if (!token) return;

    const handleStateUpdate = (event: Event) => {
      const next = (event as CustomEvent<PersistentStationState>).detail;
      if (next) {
        pushStation(next);
      }
    };
    const handleRefreshEvent = () => {
      if (pathname !== "/") {
        void refreshStationAndRole();
      }
    };

    window.addEventListener("station-state-update", handleStateUpdate);
    window.addEventListener("station-refresh", handleRefreshEvent);

    // Single shared WebSocket for instant station, request, engagement, and library updates
    let cancelled = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | undefined;
    let hasConnectedOnce = false;

    const connectSocket = () => {
      if (cancelled || typeof WebSocket === "undefined") return;
      try {
        socket = new WebSocket(WS_URL);
      } catch {
        reconnectTimer = window.setTimeout(connectSocket, 2500);
        return;
      }

      socket.onopen = () => {
        if (cancelled) return;
        if (hasConnectedOnce) {
          window.dispatchEvent(new Event("requests-refresh"));
          window.dispatchEvent(new Event("engagement-refresh"));
          window.dispatchEvent(new Event("station-refresh"));
        }
        hasConnectedOnce = true;
      };

      socket.onmessage = (event) => {
        if (cancelled) return;
        try {
          const payload = JSON.parse(String(event.data)) as Record<string, unknown>;
          if (!payload || typeof payload !== "object") return;
          if (payload.type === "requests_updated") {
            window.dispatchEvent(new CustomEvent("requests-refresh", { detail: payload }));
            return;
          }
          if (payload.type === "engagement_updated") {
            window.dispatchEvent(new CustomEvent("engagement-refresh", { detail: payload }));
            return;
          }
          if (payload.type === "library_updated") {
            window.dispatchEvent(new CustomEvent("library-refresh", { detail: payload }));
            return;
          }
          if (payload.type === "ads_updated") {
            window.dispatchEvent(new CustomEvent("ads-refresh", { detail: payload }));
            return;
          }
          if (typeof payload.status === "string" && payload.playback_revision !== undefined) {
            const next = payload as unknown as PersistentStationState;
            pushStation(next);
            window.dispatchEvent(new CustomEvent("station-state-update", { detail: next }));
          }
        } catch {
          // Ignore malformed payloads
        }
      };

      socket.onclose = () => {
        if (cancelled) return;
        reconnectTimer = window.setTimeout(connectSocket, 2500);
      };

      socket.onerror = () => {
        try {
          socket?.close();
        } catch {
          // Ignore close error
        }
      };
    };

    connectSocket();

    let timer: number | undefined;
    if (pathname !== "/") {
      void refreshStationAndRole();
      timer = window.setInterval(() => void refreshStationAndRole(), 10000);
    }

    return () => {
      cancelled = true;
      window.removeEventListener("station-state-update", handleStateUpdate);
      window.removeEventListener("station-refresh", handleRefreshEvent);
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
      }
      if (timer !== undefined) {
        window.clearInterval(timer);
      }
      try {
        socket?.close();
      } catch {
        // Ignore cleanup failure
      }
    };
  }, [pathname, pushStation, refreshStationAndRole, token]);

  const songAudioUrl = usePrefetchedAudioUrl({
    apiBase: API,
    token,
    enabled: Boolean(token && userRole && !station?.ad_broadcasting),
    currentSongId: station?.current_song?.id,
    playbackRevision: station?.playback_revision,
    nextSongId: station?.queue?.[0]?.id,
    onError: setAudioError,
  });

  // Stream the active on-air ad spot through the exact same persistent audio decks
  const [adAudioUrl, setAdAudioUrl] = useState<string | null>(null);
  const activeAdId = station?.ad_broadcasting ? (station.current_ad?.id ?? null) : null;
  const activeAdBreakRev = station?.ad_broadcasting ? (station.current_ad?.break_revision ?? null) : null;

  useEffect(() => {
    if (!token || !userRole || !activeAdId) {
      setAdAudioUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return null;
      });
      return;
    }

    const controller = new AbortController();
    let active = true;
    let createdUrl: string | null = null;

    void fetch(`${API}/ads/${activeAdId}/on-air`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then((res) => {
        if (!res.ok) throw new Error("Could not load live ad break audio");
        return res.blob();
      })
      .then((blob) => {
        if (!active) return;
        createdUrl = URL.createObjectURL(blob);
        setAdAudioUrl((prev) => {
          if (prev && prev !== createdUrl) URL.revokeObjectURL(prev);
          return createdUrl;
        });
      })
      .catch((err) => {
        if (!active || (err instanceof DOMException && err.name === "AbortError")) return;
        setAudioError(err instanceof Error ? err.message : "Live ad stream unavailable");
      });

    return () => {
      active = false;
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [activeAdBreakRev, activeAdId, token, userRole]);

  const nextAudioUrl = activeAdId ? adAudioUrl : songAudioUrl;

  const syncStation: PersistentStationState | null =
    station?.ad_broadcasting && station.current_ad
      ? {
          ...station,
          current_song: {
            id: station.current_ad.id,
            duration_seconds: station.current_ad.duration_seconds,
            title: station.current_ad.name,
            artist: "Sponsor Ad Break",
          },
          current_position_seconds: station.current_ad.elapsed_seconds ?? 0,
        }
      : station;

  const activeUrl = deckUrls[activeDeck];
  const activeDeckElement = getDeckEl(activeDeck);
  if (activeDeckElement && audioRef.current !== activeDeckElement) {
    audioRef.current = activeDeckElement;
  }

  useEffect(() => {
    if (!audioRef.current) {
      audioRef.current = deck0Ref.current;
    }
  }, []);

  const effectiveVolume = isOperator ? (volumeOverride ?? station?.volume ?? 75) : 100;
  const crossfadeSeconds = clampCrossfadeSeconds(station?.crossfade_seconds ?? DEFAULT_CROSSFADE_SECONDS);
  const effectiveDuckPercent =
    station?.ducked && typeof station?.duck_volume === "number"
      ? Math.max(15, Math.min(30, Math.round(station.duck_volume)))
      : speechDuckPercent;
  const isDucked = speechDuckCount > 0 || Boolean(station?.ducked);

  audioUrlRef.current = activeUrl;
  targetBaseLinearRef.current = Math.max(0, Math.min(1, effectiveVolume / 100));
  isDuckedRef.current = isDucked;
  duckPercentRef.current = effectiveDuckPercent;
  crossfadeSecondsRef.current = crossfadeSeconds;

  const getDesiredPlayerGain = useCallback(() => {
    const base = targetBaseLinearRef.current;
    if (base <= 0) return 0;
    return isDuckedRef.current ? computeDuckedVolume(base, duckPercentRef.current) : base;
  }, []);

  const { syncPlayerToLivePosition } = useLiveAudioSync({
    audioRef,
    audioUrl: activeUrl,
    station: syncStation,
    volume: effectiveVolume,
    skipVolumeSync,
    manageVolumeExternally: true,
    pausedByUser: !isOperator && pausedByListener,
    onPlayStateChange: (playing) => {
      setIsPlaying(playing);
      if (playing) {
        setAudioBlocked(false);
        setAudioError((prev) =>
          prev === "Click the audio player once to allow sound in this browser." ? "" : prev
        );
      } else {
        setAudioBlocked(false);
      }
    },
    onAutoplayBlocked: () => {
      setIsPlaying(false);
      setAudioBlocked(true);
      if (isOperatorRef.current) {
        setAudioError("Click the audio player once to allow sound in this browser.");
      }
    },
  });

  // Apply non-ramping volume slider updates immediately while respecting active ducking
  useEffect(() => {
    const player = getDeckEl(activeDeck);
    if (!player) return;
    player.muted = targetBaseLinearRef.current === 0;
    if (!incomingRampActiveRef.current) {
      player.volume = getDesiredPlayerGain();
    }
  }, [activeDeck, effectiveVolume, getDesiredPlayerGain, getDeckEl]);

  // Smoothly ramp background music down (default 15%) when NOVA speaks, and ramp back up on completion
  const prevDuckedStateRef = useRef<boolean>(false);
  useEffect(() => {
    const player = getDeckEl(activeDeck);
    if (!player) return;
    if (prevDuckedStateRef.current === isDucked) return;
    prevDuckedStateRef.current = isDucked;

    if (incomingRampActiveRef.current) {
      return;
    }
    volumeRampStopRef.current?.();
    volumeRampStopRef.current = rampElementVolume(
      player,
      getDesiredPlayerGain,
      isDucked ? 320 : 480,
      {
        fromVolume: player.volume,
        curve: "smooth",
        onComplete: () => {
          volumeRampStopRef.current = null;
        },
      }
    );
  }, [activeDeck, isDucked, getDesiredPlayerGain, getDeckEl]);

  // Stop outgoing crossfade immediately if playback pauses, stops, or enters a full news break
  useEffect(() => {
    if (station?.status === "paused" || station?.status === "stopped" || station?.news_broadcasting || pausedByListener) {
      outgoingStopRef.current?.();
      outgoingStopRef.current = null;
      volumeRampStopRef.current?.();
      volumeRampStopRef.current = null;
      incomingRampActiveRef.current = false;
      incomingFadeDeckRef.current = null;
      const idleDeck: 0 | 1 = activeDeckRef.current === 0 ? 1 : 0;
      clearDeckSlot(idleDeck);
      setIsCrossfading(false);
    }
  }, [clearDeckSlot, pausedByListener, station?.news_broadcasting, station?.status]);

  // Assign next prefetched track onto free deck so outgoing deck plays out its real last seconds without re-seeking
  useEffect(() => {
    if (assignedNextUrlRef.current === nextAudioUrl) return;
    assignedNextUrlRef.current = nextAudioUrl;

    if (!nextAudioUrl) {
      outgoingStopRef.current?.();
      outgoingStopRef.current = null;
      volumeRampStopRef.current?.();
      volumeRampStopRef.current = null;
      incomingRampActiveRef.current = false;
      incomingFadeDeckRef.current = null;
      clearDeckSlot(0);
      clearDeckSlot(1);
      setIsCrossfading(false);
      return;
    }

    const currDeck = activeDeckRef.current;
    const currEl = getDeckEl(currDeck);
    const currUrl = deckUrlsRef.current[currDeck];
    const cfSec = crossfadeSecondsRef.current;

    const shouldCrossfade =
      Boolean(currUrl && currUrl !== nextAudioUrl && currEl && !currEl.paused && !currEl.ended) &&
      !stationRef.current?.news_broadcasting &&
      !stationRef.current?.ad_broadcasting &&
      !pausedByListener &&
      cfSec > 0;

    if (shouldCrossfade && currEl) {
      const nextDeck: 0 | 1 = currDeck === 0 ? 1 : 0;
      const nextEl = getDeckEl(nextDeck);

      outgoingStopRef.current?.();
      outgoingStopRef.current = null;
      volumeRampStopRef.current?.();
      volumeRampStopRef.current = null;

      outgoingStopRef.current = rampElementVolume(
        currEl,
        () => 0,
        cfSec * 1000,
        {
          fromVolume: currEl.volume,
          curve: "equalPowerOut",
          onComplete: () => {
            outgoingStopRef.current = null;
            clearDeckSlot(currDeck);
            if (!incomingRampActiveRef.current) {
              setIsCrossfading(false);
            }
          },
        }
      );

      if (nextEl) {
        nextEl.pause();
        nextEl.volume = 0;
        nextEl.playbackRate = playbackRateRef.current;
      }

      activeDeckRef.current = nextDeck;
      audioRef.current = nextEl;
      incomingFadeDeckRef.current = nextDeck;
      incomingRampActiveRef.current = true;
      setActiveDeck(nextDeck);
      setIsCrossfading(true);
      setDeckUrls((prev) => {
        const next: [string | null, string | null] = nextDeck === 0 ? [nextAudioUrl, prev[1]] : [prev[0], nextAudioUrl];
        deckUrlsRef.current = next;
        return next;
      });
    } else {
      const idleDeck: 0 | 1 = currDeck === 0 ? 1 : 0;
      outgoingStopRef.current?.();
      outgoingStopRef.current = null;
      volumeRampStopRef.current?.();
      volumeRampStopRef.current = null;
      incomingFadeDeckRef.current = null;
      incomingRampActiveRef.current = false;
      clearDeckSlot(idleDeck);
      if (currEl) {
        currEl.volume = getDesiredPlayerGain();
        currEl.playbackRate = playbackRateRef.current;
      }
      audioRef.current = currEl;
      setIsCrossfading(false);
      setDeckUrls(() => {
        const next: [string | null, string | null] = currDeck === 0 ? [nextAudioUrl, null] : [null, nextAudioUrl];
        deckUrlsRef.current = next;
        return next;
      });
    }
  }, [clearDeckSlot, getDeckEl, getDesiredPlayerGain, nextAudioUrl, pausedByListener]);

  // Smoothly fade IN the newly active deck once playback begins on the swapped deck
  useEffect(() => {
    if (incomingFadeDeckRef.current !== activeDeck || !incomingRampActiveRef.current || !activeUrl) {
      return;
    }
    const player = getDeckEl(activeDeck);
    if (!player) return;

    const cfSec = crossfadeSecondsRef.current;
    player.volume = 0;

    let cancelled = false;
    let fadeStarted = false;
    let fallbackKickTimer = 0;

    const cleanupStartListeners = () => {
      player.removeEventListener("playing", startIncomingFade);
      player.removeEventListener("play", startIncomingFade);
      player.removeEventListener("timeupdate", startIncomingFade);
      if (fallbackKickTimer) {
        window.clearTimeout(fallbackKickTimer);
        fallbackKickTimer = 0;
      }
    };

    const startIncomingFade = () => {
      if (cancelled || fadeStarted) return;
      fadeStarted = true;
      cleanupStartListeners();
      volumeRampStopRef.current?.();
      volumeRampStopRef.current = rampElementVolume(
        player,
        getDesiredPlayerGain,
        cfSec * 1000,
        {
          fromVolume: 0,
          curve: "equalPowerIn",
          onComplete: () => {
            incomingRampActiveRef.current = false;
            incomingFadeDeckRef.current = null;
            volumeRampStopRef.current = null;
            if (!outgoingStopRef.current) {
              setIsCrossfading(false);
            }
          },
        }
      );
    };

    if (!player.paused && player.readyState >= 1) {
      startIncomingFade();
    } else {
      player.addEventListener("playing", startIncomingFade, { once: true });
      player.addEventListener("play", startIncomingFade, { once: true });
      player.addEventListener("timeupdate", startIncomingFade, { once: true });
      fallbackKickTimer = window.setTimeout(startIncomingFade, 350);
    }

    return () => {
      cancelled = true;
      cleanupStartListeners();
      if (!fadeStarted && incomingRampActiveRef.current && incomingFadeDeckRef.current === activeDeck) {
        incomingRampActiveRef.current = false;
        incomingFadeDeckRef.current = null;
        player.volume = getDesiredPlayerGain();
        setIsCrossfading(false);
      }
    };
  }, [activeDeck, activeUrl, getDeckEl, getDesiredPlayerGain]);

  useEffect(() => {
    return () => {
      volumeRampStopRef.current?.();
      outgoingStopRef.current?.();
    };
  }, []);

  // Preserve custom playbackRate cleanly across track changes and deck switches
  useEffect(() => {
    const d0 = deck0Ref.current;
    const d1 = deck1Ref.current;
    const applyRates = () => {
      if (d0) d0.playbackRate = playbackRateRef.current;
      if (d1) d1.playbackRate = playbackRateRef.current;
    };
    applyRates();
    d0?.addEventListener("loadedmetadata", applyRates);
    d1?.addEventListener("loadedmetadata", applyRates);
    return () => {
      d0?.removeEventListener("loadedmetadata", applyRates);
      d1?.removeEventListener("loadedmetadata", applyRates);
    };
  }, [activeUrl, playbackRate]);

  // Attach both decks into one shared Web Audio AnalyserNode lazily after AudioContext is running
  const ensureAudioAnalyser = useCallback(async () => {
    const decks = [deck0Ref.current, deck1Ref.current].filter((el): el is HTMLAudioElement => Boolean(el));
    if (!decks.length || typeof window === "undefined") return;

    const connectMissingDecks = (graph: SharedAudioGraph) => {
      for (const el of decks) {
        if (!graph.connectedDecks.has(el)) {
          try {
            const source = graph.context.createMediaElementSource(el);
            source.connect(graph.analyser);
            graph.connectedDecks.add(el);
          } catch {
            // Element may already be wired in this context
          }
        }
      }
    };

    if (SHARED_AUDIO_GRAPH) {
      if (SHARED_AUDIO_GRAPH.context.state === "suspended") {
        await SHARED_AUDIO_GRAPH.context.resume().catch(() => undefined);
      }
      connectMissingDecks(SHARED_AUDIO_GRAPH);
      setAnalyser((prev) => (prev === SHARED_AUDIO_GRAPH?.analyser ? prev : SHARED_AUDIO_GRAPH!.analyser));
      return;
    }

    const AudioCtx =
      window.AudioContext ||
      (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;

    try {
      const context = new AudioCtx();
      if (context.state === "suspended") {
        await context.resume().catch(() => undefined);
      }
      if (context.state !== "running") {
        await context.close().catch(() => undefined);
        return;
      }
      const analyserNode = context.createAnalyser();
      analyserNode.fftSize = 256;
      analyserNode.smoothingTimeConstant = 0.78;
      analyserNode.connect(context.destination);

      const graph: SharedAudioGraph = {
        context,
        analyser: analyserNode,
        connectedDecks: new WeakSet<HTMLAudioElement>(),
      };
      connectMissingDecks(graph);
      SHARED_AUDIO_GRAPH = graph;
      setAnalyser(analyserNode);
    } catch {
      // Non-blocking fallback when Web Audio API is unavailable
    }
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onGesture = () => {
      void ensureAudioAnalyser();
    };
    window.addEventListener("pointerdown", onGesture, { passive: true });
    window.addEventListener("keydown", onGesture, { passive: true });
    return () => {
      window.removeEventListener("pointerdown", onGesture);
      window.removeEventListener("keydown", onGesture);
    };
  }, [ensureAudioAnalyser]);

  const checkAnticipatedCrossfade = useCallback(
    (deckIdx: 0 | 1) => {
      if (deckIdx !== activeDeckRef.current) return;
      const player = getDeckEl(deckIdx);
      if (!player) return;

      if (SHARED_AUDIO_GRAPH && SHARED_AUDIO_GRAPH.context.state === "suspended" && !player.paused) {
        void SHARED_AUDIO_GRAPH.context.resume().catch(() => undefined);
      }

      const cfSec = crossfadeSecondsRef.current;
      const st = stationRef.current;
      const rev = st?.playback_revision ?? null;
      const currentUrl = deckUrlsRef.current[deckIdx];
      if (
        !isOperatorRef.current ||
        isLoopingRef.current ||
        !st ||
        st.status !== "playing" ||
        st.news_broadcasting ||
        st.ad_broadcasting ||
        !(st.queue && st.queue.length > 0) ||
        cfSec <= 0 ||
        !currentUrl ||
        rev === null ||
        anticipatedRevRef.current === rev
      ) {
        return;
      }

      const dur = Number.isFinite(player.duration) && player.duration > 0 ? player.duration : 0;
      const remaining = dur - player.currentTime;
      if (dur >= 8 && player.currentTime > 1 && remaining > 0 && remaining <= cfSec + 0.35) {
        anticipatedRevRef.current = rev;
        const activeToken = tokenRef.current;
        if (activeToken) {
          void fetch(`${API}/station/track-ended`, {
            method: "POST",
            headers: {
              Authorization: `Bearer ${activeToken}`,
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ playback_revision: rev }),
          })
            .then(async (res) => {
              if (res.ok) {
                const nextState = (await res.json().catch(() => null)) as PersistentStationState | null;
                if (nextState) {
                  pushStation(nextState);
                  window.dispatchEvent(new CustomEvent("station-state-update", { detail: nextState }));
                  return;
                }
              }
              await refreshStationAndRole();
            })
            .catch(() => undefined);
        }
      }
    },
    [getDeckEl, pushStation, refreshStationAndRole]
  );

  // High-precision end-of-track watcher (~150ms) so crossfade always catches the final 2.5s window cleanly
  useEffect(() => {
    if (!isPlaying) return;
    const timer = window.setInterval(() => {
      checkAnticipatedCrossfade(activeDeckRef.current);
    }, 150);
    return () => window.clearInterval(timer);
  }, [checkAnticipatedCrossfade, isPlaying]);

  const handleTrackEnded = useCallback(async () => {
    const player = getDeckEl(activeDeckRef.current);
    if (isLoopingRef.current && !stationRef.current?.ad_broadcasting && player) {
      player.currentTime = 0;
      void player.play();
      return;
    }
    const activeToken = tokenRef.current;
    if (!activeToken) return;

    if (isOperatorRef.current) {
      try {
        const currentAd = stationRef.current?.ad_broadcasting ? stationRef.current.current_ad : null;
        const endpoint = currentAd ? `${API}/ads/break/completed` : `${API}/station/track-ended`;
        const body = currentAd
          ? { break_revision: currentAd.break_revision }
          : { playback_revision: stationRef.current?.playback_revision };
        const res = await fetch(endpoint, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${activeToken}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify(body),
        });
        if (res.ok) {
          const nextState = (await res.json().catch(() => null)) as PersistentStationState | null;
          if (nextState) {
            pushStation(nextState);
            window.dispatchEvent(new CustomEvent("station-state-update", { detail: nextState }));
            return;
          }
        }
        await refreshStationAndRole();
        window.dispatchEvent(new Event("station-refresh"));
      } catch {
        // Non-blocking fallback refresh
      }
    } else {
      setIsPlaying(false);
      window.setTimeout(() => {
        void refreshStationAndRole();
        window.dispatchEvent(new Event("station-refresh"));
      }, 400);
    }
  }, [getDeckEl, pushStation, refreshStationAndRole]);

  const handleDeckPlay = useCallback(
    (idx: 0 | 1) => {
      if (idx !== activeDeckRef.current) return;
      setIsPlaying(true);
      void ensureAudioAnalyser();
    },
    [ensureAudioAnalyser]
  );

  const handleDeckPause = useCallback((idx: 0 | 1) => {
    if (idx !== activeDeckRef.current) return;
    setIsPlaying(false);
  }, []);

  const handleDeckEnded = useCallback(
    (idx: 0 | 1) => {
      if (idx !== activeDeckRef.current) {
        outgoingStopRef.current?.();
        outgoingStopRef.current = null;
        clearDeckSlot(idx);
        if (!incomingRampActiveRef.current) {
          setIsCrossfading(false);
        }
        return;
      }
      void handleTrackEnded();
    },
    [clearDeckSlot, handleTrackEnded]
  );

  const toggleListenerPlayback = useCallback(() => {
    const player = getDeckEl(activeDeckRef.current);
    if (!player) return;
    if (player.paused) {
      setPausedByListener(false);
      if (stationRef.current?.status === "playing") {
        syncPlayerToLivePosition(true);
      }
      void player
        .play()
        .then(() => setIsPlaying(true))
        .catch(() => setIsPlaying(false));
    } else {
      setPausedByListener(true);
      player.pause();
      setIsPlaying(false);
    }
  }, [getDeckEl, syncPlayerToLivePosition]);

  const sendStationCommand = useCallback(
    async (command: "play" | "pause" | "resume" | "stop" | "skip" | "previous") => {
      const activeToken = tokenRef.current;
      if (!activeToken || !isOperatorRef.current) return;
      try {
        const res = await fetch(`${API}/station/${command}`, {
          method: "POST",
          headers: { Authorization: `Bearer ${activeToken}` },
        });
        if (res.ok) {
          const nextState = (await res.json().catch(() => null)) as PersistentStationState | null;
          if (nextState) {
            pushStation(nextState);
            window.dispatchEvent(new CustomEvent("station-state-update", { detail: nextState }));
            return;
          }
        }
        await refreshStationAndRole();
        window.dispatchEvent(new Event("station-refresh"));
      } catch {
        // Non-blocking fallback refresh
      }
    },
    [pushStation, refreshStationAndRole]
  );

  const handleMediaSessionPlay = useCallback(() => {
    const player = getDeckEl(activeDeckRef.current);
    if (isOperatorRef.current) {
      const status = stationRef.current?.status;
      if (status === "paused") {
        void sendStationCommand("resume");
      } else if (status !== "playing") {
        void sendStationCommand("play");
      } else if (player && player.paused) {
        void player.play().then(() => setIsPlaying(true)).catch(() => setIsPlaying(false));
      }
      return;
    }
    if (player && player.paused) {
      setPausedByListener(false);
      if (stationRef.current?.status === "playing") {
        syncPlayerToLivePosition(true);
      }
      void player.play().then(() => setIsPlaying(true)).catch(() => setIsPlaying(false));
    }
  }, [getDeckEl, sendStationCommand, syncPlayerToLivePosition]);

  const handleMediaSessionPause = useCallback(() => {
    if (isOperatorRef.current) {
      void sendStationCommand("pause");
      return;
    }
    const player = getDeckEl(activeDeckRef.current);
    setPausedByListener(true);
    player?.pause();
    setIsPlaying(false);
  }, [getDeckEl, sendStationCommand]);

  const handleMediaSessionStop = useCallback(() => {
    if (isOperatorRef.current) {
      void sendStationCommand("stop");
      return;
    }
    const player = getDeckEl(activeDeckRef.current);
    setPausedByListener(true);
    player?.pause();
    setIsPlaying(false);
  }, [getDeckEl, sendStationCommand]);

  useMediaSession({
    audioRef,
    station,
    hasActiveUrl: Boolean(activeUrl),
    isPlaying,
    playbackRate,
    isOperator,
    onPlay: handleMediaSessionPlay,
    onPause: handleMediaSessionPause,
    onStop: handleMediaSessionStop,
    onNext: () => void sendStationCommand("skip"),
    onPrevious: () => void sendStationCommand("previous"),
  });

  return (
    <PersistentAudioContext.Provider
      value={{
        audioRef,
        audioUrl: activeUrl,
        station,
        analyser,
        isPlaying,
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
        duckVolumePercent: effectiveDuckPercent,
        setSpeechDucking,
        syncPlayerToLivePosition,
        toggleListenerPlayback,
        setVolumeOverride,
        syncSession,
        clearSession,
        pushStation,
      }}
    >
      {/* Dual persistent hidden decks mounted at root layout so tracks crossfade smoothly across navigation */}
      <audio
        ref={deck0Ref}
        src={deckUrls[0] || undefined}
        onPlay={() => handleDeckPlay(0)}
        onPause={() => handleDeckPause(0)}
        onTimeUpdate={() => checkAnticipatedCrossfade(0)}
        onEnded={() => handleDeckEnded(0)}
        className="sr-only"
        preload="auto"
      />
      <audio
        ref={deck1Ref}
        src={deckUrls[1] || undefined}
        onPlay={() => handleDeckPlay(1)}
        onPause={() => handleDeckPause(1)}
        onTimeUpdate={() => checkAnticipatedCrossfade(1)}
        onEnded={() => handleDeckEnded(1)}
        className="sr-only"
        preload="auto"
      />
      {children}
    </PersistentAudioContext.Provider>
  );
}

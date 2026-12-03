"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Check,
  MoreVertical,
  Pause,
  Play,
  Repeat,
  RotateCcw,
} from "lucide-react";
import {
  DEFAULT_CROSSFADE_SECONDS,
  DEFAULT_DUCK_PERCENT,
  clampCrossfadeSeconds,
  launchOutgoingCrossfade,
  rampElementVolume,
} from "./audioCrossfade";

type Song = {
  id: number;
  title: string;
  artist: string;
  duration_seconds: number;
  file_path: string;
};

type Props = {
  audioRef: React.RefObject<HTMLAudioElement | null>;
  audioUrl: string | null;
  isPlaying: boolean;
  onTogglePlay: () => void;
  onEnded?: () => void;
  currentSong?: Song | null;
  initialPositionSeconds?: number;
  playbackRevision?: number;
  className?: string;
  renderAudioElement?: boolean;
  playbackRate?: number;
  onPlaybackRateChange?: (rate: number) => void;
  isLooping?: boolean;
  onToggleLoop?: () => void;
  crossfadeSeconds?: number;
  isCrossfading?: boolean;
  isDucked?: boolean;
  duckVolumePercent?: number;
};

type MenuCoords = {
  top?: number;
  bottom?: number;
  left: number;
  width: number;
  openUp: boolean;
};

const CLOSE_ANIMATION_MS = 190;
const MENU_WIDTH = 204;
const EST_MENU_HEIGHT = 252;

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds <= 0) return "0:00";
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export default function GlassAudioPlayer({
  audioRef,
  audioUrl,
  isPlaying,
  onTogglePlay,
  onEnded,
  currentSong,
  initialPositionSeconds = 0,
  playbackRevision,
  className = "",
  renderAudioElement = true,
  playbackRate: controlledPlaybackRate,
  onPlaybackRateChange,
  isLooping: controlledIsLooping,
  onToggleLoop,
  crossfadeSeconds = DEFAULT_CROSSFADE_SECONDS,
  isCrossfading: externalIsCrossfading = false,
  isDucked = false,
  duckVolumePercent = DEFAULT_DUCK_PERCENT,
}: Props) {
  const [currentTime, setCurrentTime] = useState<number>(0);
  const [duration, setDuration] = useState<number>(currentSong?.duration_seconds || 0);
  const [isSeeking, setIsSeeking] = useState<boolean>(false);
  const isDraggingRef = useRef<boolean>(false);
  const [showMenu, setShowMenu] = useState<boolean>(false);
  const [isMenuRendered, setIsMenuRendered] = useState<boolean>(false);
  const [isMenuClosing, setIsMenuClosing] = useState<boolean>(false);
  const [mounted, setMounted] = useState<boolean>(false);
  const [menuCoords, setMenuCoords] = useState<MenuCoords | null>(null);
  const [internalPlaybackRate, setInternalPlaybackRate] = useState<number>(1);
  const [internalIsLooping, setInternalIsLooping] = useState<boolean>(false);
  const [internalCrossfading, setInternalCrossfading] = useState<boolean>(false);
  const playbackRate = controlledPlaybackRate ?? internalPlaybackRate;
  const isLooping = controlledIsLooping ?? internalIsLooping;
  const effectiveCrossfadeSeconds = clampCrossfadeSeconds(crossfadeSeconds);
  const isCrossfading = externalIsCrossfading || internalCrossfading;

  const triggerWrapRef = useRef<HTMLDivElement>(null);
  const triggerBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const closeTimerRef = useRef<number | null>(null);
  const progressContainerRef = useRef<HTMLDivElement>(null);
  const standalonePrevUrlRef = useRef<string | null>(null);
  const standaloneSnapshotRef = useRef<{
    url: string;
    currentTime: number;
    capturedAtMs: number;
    volume: number;
    wasPlaying: boolean;
  } | null>(null);
  const standaloneOutgoingStopRef = useRef<(() => void) | null>(null);
  const standaloneRampStopRef = useRef<(() => void) | null>(null);
  const standaloneCrossfadeEndFiredRef = useRef<string | null>(null);

  useEffect(() => {
    setMounted(true);
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
      }
    };
  }, []);

  const computeMenuCoords = useCallback((): MenuCoords | null => {
    const trigger = triggerBtnRef.current;
    if (!trigger) return null;
    const rect = trigger.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(MENU_WIDTH, vw - 24);
    const left = Math.max(12, Math.min(rect.right - width, vw - width - 12));
    const spaceBelow = vh - rect.bottom - 12;
    const spaceAbove = rect.top - 12;
    const openUp = spaceBelow < EST_MENU_HEIGHT && spaceAbove > spaceBelow;

    if (openUp) {
      const bottom = Math.max(12, Math.min(vh - rect.top + 8, vh - EST_MENU_HEIGHT - 12));
      return { bottom, left, width, openUp: true };
    }
    const top = Math.max(12, Math.min(rect.bottom + 8, vh - EST_MENU_HEIGHT - 12));
    return { top, left, width, openUp: false };
  }, []);

  const openMenu = useCallback(() => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    const coords = computeMenuCoords();
    if (coords) {
      setMenuCoords(coords);
    }
    setIsMenuClosing(false);
    setIsMenuRendered(true);
    setShowMenu(true);
  }, [computeMenuCoords]);

  const closeMenu = useCallback(() => {
    if (!showMenu && !isMenuRendered) return;
    setShowMenu(false);
    setIsMenuClosing(true);
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
    }
    closeTimerRef.current = window.setTimeout(() => {
      setIsMenuRendered(false);
      setIsMenuClosing(false);
      closeTimerRef.current = null;
    }, CLOSE_ANIMATION_MS);
  }, [isMenuRendered, showMenu]);

  const toggleMenu = () => {
    if (showMenu) {
      closeMenu();
    } else {
      openMenu();
    }
  };

  // High-framerate fluid progress tracker during active playback (~30-60fps)
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !isPlaying) return;

    let animId: number;
    let lastStamp = 0;

    const renderTick = (timestamp: number) => {
      if (timestamp - lastStamp >= 30) {
        if (!isDraggingRef.current && audio && !audio.paused && !audio.ended) {
          setCurrentTime(audio.currentTime);
        }
        lastStamp = timestamp;
      }
      animId = requestAnimationFrame(renderTick);
    };

    animId = requestAnimationFrame(renderTick);
    return () => cancelAnimationFrame(animId);
  }, [isPlaying, audioRef, audioUrl, playbackRevision]);

  // Synchronize native audio events
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;

    const handleTimeUpdate = () => {
      if (!isDraggingRef.current && !isPlaying) {
        setCurrentTime(audio.currentTime);
      }
      if (renderAudioElement && audioUrl) {
        standaloneSnapshotRef.current = {
          url: audioUrl,
          currentTime: audio.currentTime || 0,
          capturedAtMs: Date.now(),
          volume: audio.volume,
          wasPlaying: !audio.paused && !audio.ended,
        };
        const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
        if (
          effectiveCrossfadeSeconds > 0 &&
          !isLooping &&
          isPlaying &&
          dur >= 8 &&
          audio.currentTime > 1 &&
          dur - audio.currentTime <= effectiveCrossfadeSeconds + 0.6 &&
          standaloneCrossfadeEndFiredRef.current !== audioUrl
        ) {
          standaloneCrossfadeEndFiredRef.current = audioUrl;
          onEnded?.();
        }
      }
    };

    const handleLoadedMetadata = () => {
      if (audio.duration && !isNaN(audio.duration) && isFinite(audio.duration)) {
        setDuration(audio.duration);
      } else if (currentSong?.duration_seconds) {
        setDuration(currentSong.duration_seconds);
      }
      if (!isDraggingRef.current && audio.currentTime > 0) {
        setCurrentTime(audio.currentTime);
      }
    };

    const handleSeeked = () => {
      if (!isDraggingRef.current) {
        setCurrentTime(audio.currentTime);
      }
    };

    const handleEndedInternal = () => {
      if (!renderAudioElement) return;
      if (isLooping) {
        audio.currentTime = 0;
        void audio.play();
      } else {
        onEnded?.();
      }
    };

    audio.addEventListener("timeupdate", handleTimeUpdate);
    audio.addEventListener("loadedmetadata", handleLoadedMetadata);
    audio.addEventListener("seeked", handleSeeked);
    audio.addEventListener("ended", handleEndedInternal);

    return () => {
      audio.removeEventListener("timeupdate", handleTimeUpdate);
      audio.removeEventListener("loadedmetadata", handleLoadedMetadata);
      audio.removeEventListener("seeked", handleSeeked);
      audio.removeEventListener("ended", handleEndedInternal);
    };
  }, [audioRef, audioUrl, playbackRevision, effectiveCrossfadeSeconds, isPlaying, isLooping, onEnded, currentSong, renderAudioElement]);

  // Standalone 2-3 second crossfade when GlassAudioPlayer owns its own <audio> element
  useEffect(() => {
    const audio = audioRef.current;
    const prevUrl = standalonePrevUrlRef.current;
    const snap = standaloneSnapshotRef.current;
    standalonePrevUrlRef.current = audioUrl;

    if (!renderAudioElement || !audio || !audioUrl) return;
    if (!prevUrl || prevUrl === audioUrl || effectiveCrossfadeSeconds <= 0) return;
    if (!(snap?.url === prevUrl && snap.wasPlaying) && !isPlaying) return;

    standaloneOutgoingStopRef.current?.();
    const standaloneDrift =
      snap?.url === prevUrl && snap.wasPlaying ? Math.max(0, (Date.now() - snap.capturedAtMs) / 1000) : 0;
    standaloneOutgoingStopRef.current = launchOutgoingCrossfade({
      url: prevUrl,
      currentTime: snap?.url === prevUrl ? snap.currentTime + standaloneDrift : 0,
      startVolume: snap?.url === prevUrl ? snap.volume : audio.volume || 1,
      playbackRate,
      durationSeconds: effectiveCrossfadeSeconds,
      onComplete: () => {
        standaloneOutgoingStopRef.current = null;
        setInternalCrossfading(false);
      },
    });

    const targetVolume = audio.volume > 0.05 ? audio.volume : 1;
    audio.volume = 0;
    setInternalCrossfading(true);
    standaloneRampStopRef.current?.();

    let cancelled = false;
    let fadeStarted = false;
    let fallbackKick = 0;

    const cleanupStart = () => {
      audio.removeEventListener("playing", beginIn);
      audio.removeEventListener("play", beginIn);
      audio.removeEventListener("timeupdate", beginIn);
      if (fallbackKick) {
        window.clearTimeout(fallbackKick);
        fallbackKick = 0;
      }
    };

    const beginIn = () => {
      if (cancelled || fadeStarted) return;
      fadeStarted = true;
      cleanupStart();
      standaloneRampStopRef.current = rampElementVolume(
        audio,
        () => targetVolume,
        effectiveCrossfadeSeconds * 1000,
        {
          fromVolume: 0,
          curve: "equalPowerIn",
          onComplete: () => {
            standaloneRampStopRef.current = null;
            if (!standaloneOutgoingStopRef.current) {
              setInternalCrossfading(false);
            }
          },
        }
      );
    };

    if (!audio.paused && audio.readyState >= 1) {
      beginIn();
    } else {
      audio.addEventListener("playing", beginIn, { once: true });
      audio.addEventListener("play", beginIn, { once: true });
      audio.addEventListener("timeupdate", beginIn, { once: true });
      fallbackKick = window.setTimeout(beginIn, 350);
    }

    return () => {
      cancelled = true;
      cleanupStart();
      if (!fadeStarted) {
        audio.volume = targetVolume;
        setInternalCrossfading(false);
      }
    };
  }, [audioRef, audioUrl, effectiveCrossfadeSeconds, isPlaying, playbackRate, renderAudioElement]);

  useEffect(() => {
    return () => {
      standaloneOutgoingStopRef.current?.();
      standaloneRampStopRef.current?.();
    };
  }, []);

  // Update duration and initial live offset if track or revision changes
  useEffect(() => {
    const audio = audioRef.current;
    if (audio?.duration && !isNaN(audio.duration) && isFinite(audio.duration)) {
      setDuration(audio.duration);
    } else if (currentSong?.duration_seconds) {
      setDuration(currentSong.duration_seconds);
    }
    const syncedTime =
      audio && audio.readyState >= 1 && audio.currentTime > 0
        ? audio.currentTime
        : initialPositionSeconds > 0
        ? initialPositionSeconds
        : 0;
    setCurrentTime(syncedTime);
  }, [currentSong?.id, currentSong?.duration_seconds, playbackRevision, audioUrl]); // eslint-disable-line react-hooks/exhaustive-deps

  // Reposition portaled menu on resize / scroll
  useEffect(() => {
    if (!isMenuRendered) return;
    const handleReposition = (event: Event) => {
      if (event.type === "scroll" && menuRef.current?.contains(event.target as Node)) {
        return;
      }
      const coords = computeMenuCoords();
      if (coords) {
        setMenuCoords(coords);
      }
    };
    window.addEventListener("resize", handleReposition);
    window.addEventListener("scroll", handleReposition, true);
    return () => {
      window.removeEventListener("resize", handleReposition);
      window.removeEventListener("scroll", handleReposition, true);
    };
  }, [computeMenuCoords, isMenuRendered]);

  // Close menu on outside click or Escape
  useEffect(() => {
    if (!showMenu) return;
    const handleClickOutside = (e: globalThis.MouseEvent) => {
      const target = e.target as Node;
      if (triggerWrapRef.current?.contains(target) || menuRef.current?.contains(target)) {
        return;
      }
      closeMenu();
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        closeMenu();
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [closeMenu, showMenu]);

  const calcTimeFromPointer = (clientX: number): number => {
    if (!progressContainerRef.current) return 0;
    const rect = progressContainerRef.current.getBoundingClientRect();
    if (rect.width <= 0) return 0;
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const targetDuration = duration > 0 ? duration : (currentSong?.duration_seconds || 180);
    return ratio * targetDuration;
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    isDraggingRef.current = true;
    setIsSeeking(true);
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {}

    const newTime = calcTimeFromPointer(e.clientX);
    setCurrentTime(newTime);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current) return;
    e.preventDefault();
    const newTime = calcTimeFromPointer(e.clientX);
    setCurrentTime(newTime);
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current) return;
    e.preventDefault();
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
    const finalTime = calcTimeFromPointer(e.clientX);
    setCurrentTime(finalTime);
    if (audioRef.current) {
      audioRef.current.currentTime = finalTime;
    }
    setTimeout(() => {
      isDraggingRef.current = false;
      setIsSeeking(false);
    }, 60);
  };

  const handlePointerCancel = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current) return;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
    isDraggingRef.current = false;
    setIsSeeking(false);
  };

  const handleRateChange = (rate: number) => {
    if (onPlaybackRateChange) {
      onPlaybackRateChange(rate);
    } else {
      setInternalPlaybackRate(rate);
      if (audioRef.current) {
        audioRef.current.playbackRate = rate;
      }
    }
    closeMenu();
  };

  const toggleLoop = () => {
    if (onToggleLoop) {
      onToggleLoop();
    } else {
      setInternalIsLooping((prev) => !prev);
    }
    closeMenu();
  };

  const restartSong = () => {
    if (audioRef.current) {
      audioRef.current.currentTime = 0;
      setCurrentTime(0);
      void audioRef.current.play();
    }
    closeMenu();
  };

  const progressPercent = duration > 0 ? Math.min(100, Math.max(0, (currentTime / duration) * 100)) : 0;

  const menuPortalNode =
    mounted && isMenuRendered && menuCoords ? (
      <div
        ref={menuRef}
        role="menu"
        aria-label="Audio playback options"
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => e.stopPropagation()}
        style={{
          top: menuCoords.top,
          bottom: menuCoords.bottom,
          left: menuCoords.left,
          width: menuCoords.width,
        }}
        className={`z-[9999] rounded-[26px] p-2 space-y-1 text-xs liquid-dropdown-menu liquid-dropdown-portal ${
          menuCoords.openUp ? "liquid-dropdown-menu-up" : ""
        } ${isMenuClosing ? "liquid-dropdown-menu-closing" : ""}`}
      >
        <button
          type="button"
          role="menuitem"
          onClick={restartSong}
          className="liquid-dropdown-item flex w-full cursor-pointer items-center gap-2.5 rounded-full px-3.5 py-1.5 text-left text-slate-200 hover:liquid-glass-pill-hover hover:text-white"
          style={{ animationDelay: "0ms" }}
        >
          <RotateCcw size={14} className="text-white" />
          <span>Restart song</span>
        </button>

        <button
          type="button"
          role="menuitemcheckbox"
          aria-checked={isLooping}
          onClick={toggleLoop}
          className={`liquid-dropdown-item flex w-full cursor-pointer items-center justify-between rounded-full px-3.5 py-1.5 text-left ${
            isLooping
              ? "liquid-glass-pill-active"
              : "text-slate-200 hover:liquid-glass-pill-hover hover:text-white"
          }`}
          style={{ animationDelay: "28ms" }}
        >
          <div className="flex items-center gap-2">
            <Repeat size={14} className={isLooping ? "text-white" : "text-slate-400"} />
            <span>Loop track</span>
          </div>
          {isLooping && <Check size={13} className="text-white" />}
        </button>

        <div className="my-1 border-t border-white/14" />

        <div className="px-3.5 py-1 text-[10px] font-bold uppercase tracking-wider text-slate-400">
          Playback Speed
        </div>

        {[0.75, 1, 1.25, 1.5].map((rate, idx) => (
          <button
            key={rate}
            type="button"
            role="menuitemradio"
            aria-checked={playbackRate === rate}
            onClick={() => handleRateChange(rate)}
            className={`liquid-dropdown-item flex w-full cursor-pointer items-center justify-between rounded-full px-3.5 py-1.5 text-left ${
              playbackRate === rate
                ? "liquid-glass-pill-active font-bold"
                : "text-slate-200 hover:liquid-glass-pill-hover hover:text-white"
            }`}
            style={{ animationDelay: `${(idx + 2) * 28}ms` }}
          >
            <span>{rate === 1 ? "Normal (1x)" : `${rate}x`}</span>
            {playbackRate === rate && <Check size={12} className="text-white" />}
          </button>
        ))}
      </div>
    ) : null;

  return (
    <div
      className={`relative w-full rounded-full transition-all ${className}`}
      style={{
        background:
          "linear-gradient(145deg, rgba(255, 255, 255, 0.12) 0%, rgba(255, 255, 255, 0.02) 45%, rgba(16, 20, 30, 0.22) 100%), rgba(16, 20, 30, 0.30)",
        backdropFilter: "blur(20px) saturate(200%)",
        WebkitBackdropFilter: "blur(20px) saturate(200%)",
        border: "1px solid rgba(255, 255, 255, 0.18)",
        boxShadow:
          "inset 0 1.5px 1px 0 rgba(255, 255, 255, 0.32), inset 0 -1px 1px 0 rgba(0, 0, 0, 0.22), 0 16px 36px -8px rgba(0, 0, 0, 0.55)",
      }}
    >
      {/* Hidden native audio element when not hosted by PersistentAudioProvider */}
      {renderAudioElement && audioUrl && (
        <audio
          ref={audioRef}
          src={audioUrl}
          className="sr-only"
          preload="auto"
        />
      )}

      {/* Glass Player Capsule Controls */}
      <div className="flex h-12 w-full items-center gap-3 px-3.5 sm:px-4">
        {/* Play / Pause Toggle Button with Liquid Spring Physics */}
        <button
          type="button"
          data-live-play-toggle="true"
          onClick={onTogglePlay}
          className="liquid-shimmer grid h-8 w-8 shrink-0 cursor-pointer place-items-center rounded-full bg-white text-slate-950 shadow-md shadow-white/30 transition-transform duration-200 ease-[cubic-bezier(0.34,1.56,0.64,1)] hover:scale-110 hover:shadow-[0_0_16px_rgba(0,206,200,0.45)] active:scale-90"
          title={isPlaying ? "Pause audio" : "Play audio"}
          aria-label={isPlaying ? "Pause" : "Play"}
        >
          {isPlaying ? <Pause size={15} fill="currentColor" /> : <Play size={15} fill="currentColor" className="ml-0.5" />}
        </button>

        {/* Time display: 1:34 / 3:26 */}
        <div className="shrink-0 select-none font-mono text-[11px] font-semibold tracking-tight text-slate-200 sm:text-xs">
          <span>{formatTime(currentTime)}</span>
          <span className="mx-1 text-slate-500">/</span>
          <span className="text-slate-400">{formatTime(duration)}</span>
        </div>

        {/* Interactive Scrubbing Timeline Track with Fluid Pointer Drag */}
        <div
          ref={progressContainerRef}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerCancel}
          className={`group/track relative flex h-8 flex-1 touch-none select-none items-center ${
            isSeeking ? "cursor-grabbing" : "cursor-pointer"
          }`}
          title="Drag or click to seek position"
        >
          {/* Glass Rail Background */}
          <div
            className={`relative w-full overflow-hidden rounded-full bg-white/15 transition-[height] duration-150 ${
              isSeeking ? "h-2" : "h-1.5 group-hover/track:h-2"
            }`}
          >
            {/* Filled Caribbean Turquoise Progress Line */}
            <div
              className={`h-full rounded-full ${isPlaying ? "liquid-scrubber-progress" : ""}`}
              style={{
                width: `${progressPercent}%`,
                background: isPlaying
                  ? undefined
                  : "linear-gradient(90deg, #00CEC8 0%, #00CEC8 100%)",
                boxShadow: "0 0 12px rgba(0, 206, 200, 0.55)",
              }}
            />
          </div>

          {/* Glowing Scrubber Thumb Knob */}
          <div
            className={`pointer-events-none absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full bg-white shadow-[0_0_12px_#00CEC8] transition-transform duration-75 ${
              isSeeking
                ? "scale-125 opacity-100 shadow-[0_0_16px_#00CEC8]"
                : "opacity-0 group-hover/track:scale-110 group-hover/track:opacity-100"
            }`}
            style={{
              left: `${progressPercent}%`,
            }}
          />
        </div>

        {/* Active Crossfade / NOVA Auto-Ducking Status Indicator */}
        {(isCrossfading || isDucked) && (
          <div className="hidden sm:flex shrink-0 items-center gap-1.5">
            {isCrossfading && (
              <span
                className="rounded-full border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-2 py-0.5 text-[10px] font-semibold text-[#00CEC8]"
                title={`Smooth ${effectiveCrossfadeSeconds.toFixed(1)}s crossfade active`}
              >
                Crossfade
              </span>
            )}
            {isDucked && (
              <span
                className="rounded-full border border-[#FF9C5F]/45 bg-[#FF9C5F]/15 px-2 py-0.5 text-[10px] font-semibold text-[#FF9C5F]"
                title={`Music ducked to ${duckVolumePercent}% during NOVA voice`}
              >
                Duck {duckVolumePercent}%
              </span>
            )}
          </div>
        )}

        {/* Options 3-Dots Menu */}
        <div ref={triggerWrapRef} className="relative shrink-0">
          <button
            ref={triggerBtnRef}
            type="button"
            onClick={toggleMenu}
            aria-haspopup="menu"
            aria-expanded={showMenu}
            className={`grid h-8 w-8 cursor-pointer place-items-center rounded-full transition-all duration-200 active:scale-90 ${
              showMenu
                ? "rotate-90 bg-white/15 text-white"
                : "text-slate-400 hover:bg-white/10 hover:text-white"
            }`}
            title="Audio options"
            aria-label="Audio options"
          >
            <MoreVertical size={16} />
          </button>
        </div>
      </div>

      {menuPortalNode && createPortal(menuPortalNode, document.body)}
    </div>
  );
}

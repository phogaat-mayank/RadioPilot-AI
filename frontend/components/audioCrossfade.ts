"use client";

export const DEFAULT_CROSSFADE_SECONDS = 3.0;
export const MIN_CROSSFADE_SECONDS = 2.0;
export const MAX_CROSSFADE_SECONDS = 3.0;
export const DEFAULT_DUCK_PERCENT = 25;

/** Clamp crossfade duration: 0 disables, otherwise keeps within 2.0-3.0 seconds. */
export function clampCrossfadeSeconds(seconds?: number): number {
  if (typeof seconds !== "number" || Number.isNaN(seconds)) {
    return DEFAULT_CROSSFADE_SECONDS;
  }
  if (seconds <= 0) return 0;
  return Math.max(MIN_CROSSFADE_SECONDS, Math.min(MAX_CROSSFADE_SECONDS, seconds));
}

/**
 * Compute target linear audio volume (0..1) when NOVA speaks over music.
 * Normal playback levels reduce cleanly to 20-30% (default 25%), while very quiet
 * sliders scale proportionally so volume never jumps upward during ducking.
 */
export function computeDuckedVolume(baseLinear: number, duckPercent = DEFAULT_DUCK_PERCENT): number {
  const safeBase = Math.max(0, Math.min(1, baseLinear));
  if (safeBase <= 0) return 0;
  const clampedDuckRatio = Math.max(0.2, Math.min(0.3, duckPercent / 100));
  if (safeBase >= clampedDuckRatio) {
    return clampedDuckRatio;
  }
  return Math.max(0.01, safeBase * clampedDuckRatio);
}

type RampOptions = {
  fromVolume?: number;
  curve?: "smooth" | "equalPowerIn" | "equalPowerOut";
  onComplete?: () => void;
};

/**
 * Smoothly animate an HTMLAudioElement's volume toward a live target getter.
 * Uses rAF when visible paired with background-safe interval, timeupdate, visibilitychange,
 * and hard deadline timers so browser background-tab rAF suspension never leaves volume at 0.
 */
export function rampElementVolume(
  audio: HTMLAudioElement,
  targetGetter: () => number,
  durationMs: number,
  options: RampOptions = {}
): () => void {
  const { fromVolume = audio.volume, curve = "smooth", onComplete } = options;
  const clampedStart = Math.max(0, Math.min(1, fromVolume));
  const safeDuration = Math.max(16, durationMs);

  let cancelled = false;
  let completed = false;
  let rafId = 0;
  let intervalId = 0;
  let deadlineTimer = 0;
  const startedAt = Date.now();

  const applyGain = (progress: number) => {
    const target = Math.max(0, Math.min(1, targetGetter()));
    let factor = progress;
    if (curve === "equalPowerIn") {
      factor = Math.sin((progress * Math.PI) / 2);
    } else if (curve === "equalPowerOut") {
      factor = 1 - Math.cos((progress * Math.PI) / 2);
    } else {
      factor = 0.5 - 0.5 * Math.cos(Math.PI * progress);
    }
    const nextVol = clampedStart + (target - clampedStart) * factor;
    audio.volume = Math.max(0, Math.min(1, nextVol));
  };

  const onVisibility = () => {
    if (!cancelled && !completed) {
      tick();
      scheduleRaf();
    }
  };

  const cleanupDrivers = () => {
    if (rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    }
    if (intervalId) {
      window.clearInterval(intervalId);
      intervalId = 0;
    }
    if (deadlineTimer) {
      window.clearTimeout(deadlineTimer);
      deadlineTimer = 0;
    }
    audio.removeEventListener("timeupdate", tick);
    if (typeof document !== "undefined") {
      document.removeEventListener("visibilitychange", onVisibility);
    }
  };

  const finish = () => {
    if (cancelled || completed) return;
    completed = true;
    applyGain(1);
    cleanupDrivers();
    onComplete?.();
  };

  function tick() {
    if (cancelled || completed) return;
    const elapsed = Math.max(0, Date.now() - startedAt);
    const progress = Math.min(1, elapsed / safeDuration);
    applyGain(progress);
    if (progress >= 1) {
      finish();
    }
  }

  const scheduleRaf = () => {
    if (cancelled || completed) return;
    if (typeof document !== "undefined" && document.hidden) return;
    rafId = window.requestAnimationFrame(() => {
      rafId = 0;
      tick();
      if (!cancelled && !completed) {
        scheduleRaf();
      }
    });
  };

  applyGain(0);
  scheduleRaf();
  intervalId = window.setInterval(tick, 50);
  deadlineTimer = window.setTimeout(finish, safeDuration + 120);
  audio.addEventListener("timeupdate", tick);
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", onVisibility);
  }

  return () => {
    cancelled = true;
    cleanupDrivers();
  };
}

type OutgoingCrossfadeParams = {
  url: string;
  currentTime: number;
  startVolume: number;
  playbackRate: number;
  durationSeconds: number;
  onComplete?: () => void;
};

/**
 * Play out an outgoing track on a detached HTMLAudioElement while fading its
 * volume smoothly to zero over 2-3 seconds, then tear down resources.
 */
export function launchOutgoingCrossfade({
  url,
  currentTime,
  startVolume,
  playbackRate,
  durationSeconds,
  onComplete,
}: OutgoingCrossfadeParams): () => void {
  if (typeof window === "undefined" || !url || durationSeconds <= 0 || startVolume <= 0.005) {
    onComplete?.();
    return () => undefined;
  }

  let disposed = false;
  let stopFade: (() => void) | null = null;
  const outgoing = new Audio(url);
  outgoing.preload = "auto";
  outgoing.playbackRate = playbackRate || 1;
  outgoing.volume = Math.max(0, Math.min(1, startVolume));

  const dispose = () => {
    if (disposed) return;
    disposed = true;
    stopFade?.();
    stopFade = null;
    try {
      outgoing.pause();
      outgoing.removeAttribute("src");
      outgoing.load();
    } catch {
      // Ignore cleanup errors
    }
    onComplete?.();
  };

  const beginFade = () => {
    if (disposed) return;
    if (currentTime > 0 && Number.isFinite(outgoing.duration) && outgoing.duration > 0) {
      if (currentTime >= Math.max(0, outgoing.duration - 0.15)) {
        dispose();
        return;
      }
      try {
        outgoing.currentTime = currentTime;
      } catch {
        // Ignore seek failure
      }
    }
    void outgoing.play().catch(() => undefined);
    stopFade = rampElementVolume(
      outgoing,
      () => 0,
      Math.max(1500, durationSeconds * 1000),
      {
        fromVolume: outgoing.volume,
        curve: "equalPowerOut",
        onComplete: dispose,
      }
    );
  };

  if (outgoing.readyState >= 1) {
    beginFade();
  } else {
    outgoing.addEventListener("loadedmetadata", beginFade, { once: true });
    outgoing.addEventListener("error", dispose, { once: true });
  }

  const safetyTimer = window.setTimeout(dispose, Math.round(durationSeconds * 1000) + 450);

  return () => {
    window.clearTimeout(safetyTimer);
    outgoing.removeEventListener("loadedmetadata", beginFade);
    outgoing.removeEventListener("error", dispose);
    dispose();
  };
}

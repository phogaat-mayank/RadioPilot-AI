"use client";

import { useEffect, useRef, useState } from "react";
import { Activity, AudioWaveform } from "lucide-react";

type VisualizerMode = "bars" | "wave";

type Props = {
  analyser: AnalyserNode | null;
  isPlaying: boolean;
  isNewsBroadcasting?: boolean;
  className?: string;
};

const BAR_COUNT = 38;
const VISUALIZER_MODE_KEY = "radiopilot_visualizer_mode";

function drawRoundedBar(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
) {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + width - r, y);
  ctx.quadraticCurveTo(x + width, y, x + width, y + r);
  ctx.lineTo(x + width, y + height - r);
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
  ctx.lineTo(x + r, y + height);
  ctx.quadraticCurveTo(x, y + height, x, y + height - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
  ctx.fill();
}

/**
 * Lightweight Web Audio API frequency spectrum and waveform visualizer for
 * live music playback and spoken news bulletins inside Now Playing cards.
 */
export default function AudioVisualizer({
  analyser,
  isPlaying,
  isNewsBroadcasting = false,
  className = "",
}: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const smoothedBinsRef = useRef<Float32Array>(new Float32Array(BAR_COUNT));
  const [mode, setMode] = useState<VisualizerMode>("bars");

  useEffect(() => {
    try {
      const saved = localStorage.getItem(VISUALIZER_MODE_KEY);
      if (saved === "bars" || saved === "wave") {
        setMode(saved);
      }
    } catch {
      // Ignore storage access restrictions
    }
  }, []);

  const changeMode = (nextMode: VisualizerMode) => {
    setMode(nextMode);
    try {
      localStorage.setItem(VISUALIZER_MODE_KEY, nextMode);
    } catch {
      // Ignore storage access restrictions
    }
  };

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let cssWidth = canvas.clientWidth || 320;
    let cssHeight = canvas.clientHeight || 48;

    const updateSize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      cssWidth = canvas.clientWidth || 320;
      cssHeight = canvas.clientHeight || 48;
      canvas.width = Math.max(1, Math.floor(cssWidth * dpr));
      canvas.height = Math.max(1, Math.floor(cssHeight * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    updateSize();

    const observer =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(updateSize) : null;
    observer?.observe(canvas);

    const freqData = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    const timeData = analyser ? new Uint8Array(analyser.fftSize) : null;
    const smoothed = smoothedBinsRef.current;
    let rafId: number | null = null;
    let settledFrames = 0;

    const renderFrame = (nowMs: number) => {
      const w = cssWidth;
      const h = cssHeight;
      ctx.clearRect(0, 0, w, h);

      const t = nowMs * 0.001;
      const activeAudio = isPlaying || isNewsBroadcasting;
      let maxEnergy = 0;

      if (mode === "bars") {
        const useRealFft = Boolean(analyser && freqData && isPlaying && !isNewsBroadcasting);
        if (useRealFft && analyser && freqData) {
          analyser.getByteFrequencyData(freqData);
        }

        const usableBins = freqData ? Math.max(BAR_COUNT, Math.floor(freqData.length * 0.72)) : BAR_COUNT;
        const barStep = w / BAR_COUNT;
        const gap = Math.max(2, barStep * 0.28);
        const barWidth = Math.max(2.5, barStep - gap);

        const grad = ctx.createLinearGradient(0, h, 0, 0);
        if (isNewsBroadcasting) {
          grad.addColorStop(0, "rgba(0, 206, 200, 0.85)");
          grad.addColorStop(0.55, "rgba(255, 156, 95, 0.95)");
          grad.addColorStop(1, "rgba(235, 66, 3, 0.98)");
        } else {
          grad.addColorStop(0, "rgba(0, 206, 200, 0.92)");
          grad.addColorStop(0.58, "rgba(252, 239, 195, 0.95)");
          grad.addColorStop(1, "rgba(255, 156, 95, 0.95)");
        }
        ctx.fillStyle = grad;

        for (let i = 0; i < BAR_COUNT; i += 1) {
          let target = 0.04;
          if (isNewsBroadcasting) {
            // Spoken-word voice cadence envelope centered across vocal midrange
            const centerWeight = 1 - Math.abs((i - (BAR_COUNT - 1) / 2) / ((BAR_COUNT - 1) / 2)) * 0.55;
            const cadence = Math.max(0.15, Math.sin(t * 4.4 + i * 0.45) * 0.35 + Math.cos(t * 7.8 - i * 0.3) * 0.3 + 0.55);
            target = Math.min(0.96, cadence * centerWeight * (prefersReducedMotion ? 0.5 : 0.92));
          } else if (useRealFft && freqData) {
            const startIdx = Math.floor((i / BAR_COUNT) * usableBins);
            const endIdx = Math.max(startIdx + 1, Math.floor(((i + 1) / BAR_COUNT) * usableBins));
            let sum = 0;
            for (let b = startIdx; b < endIdx; b += 1) {
              sum += freqData[b];
            }
            const avg = sum / ((endIdx - startIdx) * 255);
            target = Math.max(0.06, Math.min(1, avg * 1.15));
          } else if (isPlaying) {
            const wave =
              0.42 +
              0.24 * Math.sin(t * 3.8 + i * 0.38) +
              0.16 * Math.cos(t * 6.2 - i * 0.25);
            target = Math.max(0.08, Math.min(0.88, prefersReducedMotion ? 0.35 : wave));
          }

          smoothed[i] = smoothed[i] * 0.72 + target * 0.28;
          const level = smoothed[i];
          maxEnergy = Math.max(maxEnergy, level);

          const barHeight = Math.max(3, level * (h - 4));
          const x = i * barStep + gap / 2;
          const y = h - barHeight - 1;
          drawRoundedBar(ctx, x, y, barWidth, barHeight, barWidth / 2);
        }
      } else {
        const useRealTimeDomain = Boolean(analyser && timeData && isPlaying && !isNewsBroadcasting);
        if (useRealTimeDomain && analyser && timeData) {
          analyser.getByteTimeDomainData(timeData);
        }

        const sampleCount = 72;
        const stepX = w / (sampleCount - 1);
        const midY = h / 2;

        const strokeGrad = ctx.createLinearGradient(0, 0, w, 0);
        if (isNewsBroadcasting) {
          strokeGrad.addColorStop(0, "#00CEC8");
          strokeGrad.addColorStop(0.5, "#FF9C5F");
          strokeGrad.addColorStop(1, "#EB4203");
        } else {
          strokeGrad.addColorStop(0, "#00CEC8");
          strokeGrad.addColorStop(0.5, "#FCEFC3");
          strokeGrad.addColorStop(1, "#FF9C5F");
        }

        const points: Array<{ x: number; y: number }> = [];
        for (let i = 0; i < sampleCount; i += 1) {
          const normX = i / (sampleCount - 1);
          const taper = Math.sin(normX * Math.PI);
          let amp = 0;
          if (isNewsBroadcasting) {
            amp =
              (Math.sin(t * 8.5 + normX * 14) * 0.5 + Math.cos(t * 5.2 - normX * 9) * 0.35) *
              taper *
              (prefersReducedMotion ? 0.35 : 0.78);
          } else if (useRealTimeDomain && timeData) {
            const idx = Math.floor(normX * (timeData.length - 1));
            const centered = (timeData[idx] - 128) / 128;
            amp = Math.max(-0.95, Math.min(0.95, centered * 1.45 * (0.4 + 0.6 * taper)));
          } else if (isPlaying) {
            amp =
              (Math.sin(t * 6.4 + normX * 12) * 0.45 + Math.sin(t * 3.1 - normX * 7) * 0.25) *
              taper *
              (prefersReducedMotion ? 0.3 : 0.65);
          }

          maxEnergy = Math.max(maxEnergy, Math.abs(amp));
          points.push({ x: i * stepX, y: midY + amp * (midY - 4) });
        }

        ctx.beginPath();
        ctx.moveTo(points[0].x, points[0].y);
        for (let i = 1; i < points.length - 1; i += 1) {
          const xc = (points[i].x + points[i + 1].x) / 2;
          const yc = (points[i].y + points[i + 1].y) / 2;
          ctx.quadraticCurveTo(points[i].x, points[i].y, xc, yc);
        }
        ctx.lineTo(points[points.length - 1].x, points[points.length - 1].y);

        ctx.lineWidth = 2.2;
        ctx.strokeStyle = strokeGrad;
        ctx.shadowColor = isNewsBroadcasting ? "rgba(235, 66, 3, 0.55)" : "rgba(0, 206, 200, 0.55)";
        ctx.shadowBlur = activeAudio ? 8 : 0;
        ctx.stroke();
        ctx.shadowBlur = 0;

        // Soft ambient fill under waveform
        ctx.lineTo(w, midY);
        ctx.lineTo(0, midY);
        ctx.closePath();
        const fillGrad = ctx.createLinearGradient(0, 0, 0, h);
        fillGrad.addColorStop(0, isNewsBroadcasting ? "rgba(255, 156, 95, 0.22)" : "rgba(0, 206, 200, 0.22)");
        fillGrad.addColorStop(1, "rgba(0, 206, 200, 0.0)");
        ctx.fillStyle = fillGrad;
        ctx.fill();
      }

      if (!activeAudio && maxEnergy < 0.055) {
        settledFrames += 1;
      } else {
        settledFrames = 0;
      }

      if (activeAudio || settledFrames < 18) {
        rafId = window.requestAnimationFrame(renderFrame);
      } else {
        rafId = null;
      }
    };

    rafId = window.requestAnimationFrame(renderFrame);

    return () => {
      observer?.disconnect();
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
      }
    };
  }, [analyser, isNewsBroadcasting, isPlaying, mode]);

  const statusText = isNewsBroadcasting
    ? "On-Air News Bulletin"
    : isPlaying
    ? analyser
      ? "Live Audio Spectrum"
      : "Live Broadcast Sync"
    : "Audio Standby";

  return (
    <div
      className={`glass-subcard relative overflow-hidden px-3.5 py-2.5 ${className}`}
      aria-label="Real-time audio frequency visualizer"
    >
      <div className="mb-1.5 flex items-center justify-between gap-2 text-[10px]">
        <div className="flex items-center gap-1.5 font-semibold uppercase tracking-wider">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              isNewsBroadcasting
                ? "bg-[#EB4203] shadow-[0_0_8px_#EB4203] motion-safe:animate-pulse"
                : isPlaying
                ? "bg-[#00CEC8] shadow-[0_0_8px_#00CEC8] motion-safe:animate-pulse"
                : "bg-slate-500"
            }`}
          />
          <span
            className={
              isNewsBroadcasting
                ? "text-[#FF9C5F]"
                : isPlaying
                ? "text-[#00CEC8]"
                : "text-slate-400"
            }
          >
            {statusText}
          </span>
        </div>

        <div className="inline-flex items-center gap-0.5 rounded-full border border-white/15 bg-white/[0.04] p-0.5">
          <button
            type="button"
            onClick={() => changeMode("bars")}
            aria-pressed={mode === "bars"}
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold transition ${
              mode === "bars"
                ? "bg-[#00CEC8]/25 text-[#00CEC8]"
                : "text-slate-400 hover:text-slate-200"
            }`}
            title="Frequency bars view"
          >
            <Activity size={10} aria-hidden="true" />
            <span>Bars</span>
          </button>
          <button
            type="button"
            onClick={() => changeMode("wave")}
            aria-pressed={mode === "wave"}
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold transition ${
              mode === "wave"
                ? "bg-[#00CEC8]/25 text-[#00CEC8]"
                : "text-slate-400 hover:text-slate-200"
            }`}
            title="Waveform view"
          >
            <AudioWaveform size={10} aria-hidden="true" />
            <span>Wave</span>
          </button>
        </div>
      </div>

      <canvas ref={canvasRef} className="block h-11 w-full" />
    </div>
  );
}

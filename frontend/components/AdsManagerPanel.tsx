"use client";

import { ChangeEvent, FormEvent, useEffect, useRef, useState } from "react";
import { CalendarClock, Megaphone, Pause, Play, Power, Sparkles, Trash2, Upload } from "lucide-react";
import GlassDateTimePicker from "./GlassDateTimePicker";
import GlassSelect from "./GlassSelect";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type AdItem = {
  id: number;
  name: string;
  duration_seconds: number;
  active: boolean;
  created_at?: string | null;
};

type AdBreakPlan = {
  spots: AdItem[];
  total_duration_seconds: number;
  max_back_to_back: number;
  warnings: string[];
};

type Props = {
  token: string;
  onNotice: (message: string) => void;
  onScheduled: () => Promise<void>;
};

const VIDEO_EXTENSIONS = [".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".wmv", ".m4v", ".3gp", ".mpeg", ".mpg"];

function isVideoFile(file: File | null): boolean {
  if (!file) return false;
  if (file.type.startsWith("video/")) return true;
  const lower = file.name.toLowerCase();
  return VIDEO_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "";
  const total = Math.round(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

/**
 * Ad Inventory & Smart Auto-DJ Ad Break Planner panel.
 * Supports uploading ad spots, toggling campaign status, audio preview,
 * collision-free break planning (max_back_to_back=1), and scheduling ad breaks.
 */
export default function AdsManagerPanel({ token, onNotice, onScheduled }: Props) {
  const [ads, setAds] = useState<AdItem[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [adName, setAdName] = useState("");
  const [uploading, setUploading] = useState(false);
  const [playingAdId, setPlayingAdId] = useState<number | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);

  const [maxSpots, setMaxSpots] = useState<"1" | "2" | "3">("2");
  const [breakName, setBreakName] = useState("");
  const [breakTime, setBreakTime] = useState("");
  const [plan, setPlan] = useState<AdBreakPlan | null>(null);
  const [planning, setPlanning] = useState(false);
  const [scheduling, setScheduling] = useState(false);
  const [airingNow, setAiringNow] = useState(false);

  const loadAds = async () => {
    try {
      const res = await fetch(`${API}/ads`, { headers: { Authorization: `Bearer ${token}` } });
      if (!res.ok) return;
      const data = await res.json();
      setAds(Array.isArray(data) ? data : []);
    } catch {
      // Non-blocking refresh
    }
  };

  useEffect(() => {
    void loadAds();
    const handleRefresh = () => void loadAds();
    window.addEventListener("ads-refresh", handleRefresh);
    window.addEventListener("station-refresh", handleRefresh);
    return () => {
      window.removeEventListener("ads-refresh", handleRefresh);
      window.removeEventListener("station-refresh", handleRefresh);
    };
  }, [token]);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const stopPreview = () => {
    if (previewAudioRef.current) {
      previewAudioRef.current.pause();
    }
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      setPreviewUrl(null);
    }
    setPlayingAdId(null);
  };

  const togglePreview = async (ad: AdItem) => {
    if (playingAdId === ad.id) {
      stopPreview();
      return;
    }
    stopPreview();
    try {
      const res = await fetch(`${API}/ads/${ad.id}/stream`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error("Could not load ad audio preview");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      setPreviewUrl(url);
      setPlayingAdId(ad.id);
      window.setTimeout(() => {
        void previewAudioRef.current?.play().catch(() => undefined);
      }, 30);
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Could not preview ad");
    }
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const selected = e.target.files?.[0] ?? null;
    setFile(selected);
    if (selected && !adName.trim()) {
      setAdName(selected.name.replace(/\.[^.]+$/, "").replace(/[_]+/g, " ").trim());
    }
  };

  const uploadAd = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || uploading) return onNotice("Choose an advertisement audio file first.");
    setUploading(true);
    try {
      const form = new FormData();
      form.append("file", file);
      if (adName.trim()) form.append("name", adName.trim());
      form.append("active", "true");
      const res = await fetch(`${API}/ads`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: form,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Ad upload failed");
      onNotice(
        isVideoFile(file)
          ? `Converted video to MP3 & uploaded ad spot: ${data.name}`
          : `Uploaded ad spot: ${data.name}`
      );
      setFile(null);
      setAdName("");
      await loadAds();
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Ad upload failed");
    } finally {
      setUploading(false);
    }
  };

  const toggleActive = async (ad: AdItem) => {
    try {
      const res = await fetch(`${API}/ads/${ad.id}`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ active: !ad.active }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not update campaign");
      onNotice(`${data.name} is now ${data.active ? "ACTIVE" : "PAUSED"}.`);
      await loadAds();
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Could not update campaign");
    }
  };

  const deleteAd = async (ad: AdItem) => {
    if (!window.confirm(`Delete advertisement “${ad.name}”?`)) return;
    if (playingAdId === ad.id) stopPreview();
    try {
      const res = await fetch(`${API}/ads/${ad.id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error("Could not delete advertisement");
      onNotice(`Deleted ad: ${ad.name}`);
      setPlan(null);
      await loadAds();
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Could not delete advertisement");
    }
  };

  const generatePlan = async () => {
    setPlanning(true);
    try {
      const res = await fetch(`${API}/ads/plan`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ max_spots: Number(maxSpots), max_back_to_back: 1 }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not plan ad break");
      setPlan(data as AdBreakPlan);
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Could not plan ad break");
    } finally {
      setPlanning(false);
    }
  };

  const airBreakNow = async () => {
    if (airingNow || activeCount === 0) return;
    setAiringNow(true);
    try {
      const res = await fetch(`${API}/ads/break/start`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          max_spots: Number(maxSpots),
          max_back_to_back: 1,
          ad_ids: plan?.spots.map((s) => s.id) ?? [],
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not start live ad break");
      window.dispatchEvent(new CustomEvent("station-state-update", { detail: data }));
      onNotice("Ad break is now playing live on air! Music queue will resume automatically after.");
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Could not start live ad break");
    } finally {
      setAiringNow(false);
    }
  };

  const scheduleAdBreak = async (e: FormEvent) => {
    e.preventDefault();
    if (!breakTime) return onNotice("Choose airtime for the ad break.");
    const scheduledDt = new Date(breakTime);
    if (Number.isNaN(scheduledDt.getTime())) return onNotice("Invalid ad break airtime.");
    setScheduling(true);
    try {
      const res = await fetch(`${API}/schedules`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          name: breakName.trim() || `Smart Ad Break (${maxSpots} spot${maxSpots === "1" ? "" : "s"})`,
          event_type: "advertisement",
          playlist_id: null,
          run_at: scheduledDt.toISOString(),
          enabled: true,
          metadata_json: {
            max_spots: Number(maxSpots),
            max_back_to_back: 1,
            ad_ids: plan?.spots.map((s) => s.id) ?? [],
          },
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not schedule ad break");
      const localTime = scheduledDt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
      onNotice(`Smart Ad Break scheduled for ${localTime} (non-consecutive).`);
      setBreakName("");
      setBreakTime("");
      await onScheduled();
    } catch (err) {
      onNotice(err instanceof Error ? err.message : "Could not schedule ad break");
    } finally {
      setScheduling(false);
    }
  };

  const activeCount = ads.filter((a) => a.active).length;

  return (
    <div className="mt-5 space-y-5">
      {previewUrl && (
        <audio
          ref={previewAudioRef}
          src={previewUrl}
          onEnded={stopPreview}
          className="hidden"
        />
      )}

      {/* Upload Ad Spot */}
      <form onSubmit={uploadAd} className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Megaphone size={18} className="text-[#FF9C5F]" />
            <h2 className="font-bold text-white">Ad inventory</h2>
          </div>
          <span className="glass-capsule px-2.5 py-0.5 text-[11px] text-[#00CEC8]">
            {activeCount} active / {ads.length} total
          </span>
        </div>

        <input
          value={adName}
          onChange={(e) => setAdName(e.target.value)}
          placeholder="Campaign / sponsor name"
          className="glass-input w-full px-4 py-2 text-xs sm:text-sm text-white placeholder-slate-400 focus:outline-none"
        />
        <label className="glass-subcard flex cursor-pointer items-center justify-center gap-2 rounded-xl border-dashed p-3 text-xs text-slate-300 hover:border-[#FF9C5F]/50">
          <Upload size={15} className="text-[#FF9C5F]" />
          <span className="truncate">
            {file ? file.name : "Choose ad audio or video (auto-converts video to MP3)"}
          </span>
          <input type="file" accept="audio/*,video/*" onChange={handleFileChange} className="sr-only" />
        </label>
        {isVideoFile(file) && (
          <p className="rounded-lg border border-[#00CEC8]/30 bg-[#00CEC8]/10 px-3 py-1.5 text-[11px] text-[#00CEC8]">
            Video detected — audio will be extracted &amp; converted to MP3 automatically (ads menu only).
          </p>
        )}
        <button
          type="submit"
          disabled={!file || uploading}
          className="w-full rounded-xl bg-[#FF9C5F] py-2 text-xs sm:text-sm font-bold text-[#2b1102] shadow-md shadow-[#FF9C5F]/25 transition hover:bg-[#ff8a42] disabled:opacity-50"
        >
          {uploading
            ? isVideoFile(file)
              ? "Converting video to MP3 & uploading..."
              : "Uploading ad..."
            : isVideoFile(file)
            ? "Convert to Audio & Upload Ad"
            : "Upload Ad Spot"}
        </button>
      </form>

      {/* Existing Ad Campaigns */}
      <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
        {ads.length ? (
          ads.map((ad) => {
            const dur = formatDuration(ad.duration_seconds);
            const isPlaying = playingAdId === ad.id;
            return (
              <div key={ad.id} className="glass-subcard flex items-center justify-between gap-2 p-2.5 text-xs">
                <div className="flex min-w-0 items-center gap-2.5">
                  <button
                    type="button"
                    onClick={() => void togglePreview(ad)}
                    className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-white/15 bg-white/5 text-[#00CEC8] transition hover:bg-[#00CEC8]/20"
                    title={isPlaying ? "Stop preview" : "Preview ad audio"}
                  >
                    {isPlaying ? <Pause size={13} /> : <Play size={13} className="ml-0.5" />}
                  </button>
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <p className="truncate font-semibold text-white">{ad.name}</p>
                      {dur && (
                        <span className="shrink-0 font-mono text-[10px] text-[#00CEC8]">{dur}</span>
                      )}
                    </div>
                    <span
                      className={`text-[10px] font-bold uppercase ${
                        ad.active ? "text-emerald-400" : "text-slate-500"
                      }`}
                    >
                      {ad.active ? "Active" : "Paused"}
                    </span>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => void toggleActive(ad)}
                    className={`rounded-lg border px-2 py-1 text-[10px] font-bold transition ${
                      ad.active
                        ? "border-emerald-400/35 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                        : "border-white/15 bg-white/5 text-slate-400 hover:text-white"
                    }`}
                    title={ad.active ? "Pause campaign" : "Activate campaign"}
                  >
                    <Power size={12} />
                  </button>
                  <button
                    type="button"
                    onClick={() => void deleteAd(ad)}
                    className="rounded-lg p-1.5 text-rose-300 transition hover:bg-rose-500/20 hover:text-white"
                    title="Delete advertisement"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>
            );
          })
        ) : (
          <p className="muted py-3 text-center text-xs">
            No advertisement spots uploaded yet. Upload your first sponsor spot above.
          </p>
        )}
      </div>

      {/* Smart Auto-DJ Ad Break Planner */}
      <form onSubmit={scheduleAdBreak} className="space-y-3 border-t border-white/10 pt-4">
        <div className="flex items-center gap-2">
          <Sparkles size={16} className="text-[#00CEC8]" />
          <h3 className="font-bold text-sm text-white">Smart Auto-DJ Ad Break</h3>
          <span className="rounded-full border border-[#00CEC8]/30 bg-[#00CEC8]/10 px-2 py-0.5 text-[10px] font-semibold text-[#00CEC8]">
            No back-to-back repeats
          </span>
        </div>

        <div className="grid gap-2 sm:grid-cols-2">
          <input
            value={breakName}
            onChange={(e) => setBreakName(e.target.value)}
            placeholder="Break name (optional)"
            className="glass-input w-full px-3 py-2 text-xs text-white placeholder-slate-400 focus:outline-none"
          />
          <GlassSelect<"1" | "2" | "3">
            value={maxSpots}
            onChange={(val) => setMaxSpots(val)}
            options={[
              { value: "1", label: "1 ad spot" },
              { value: "2", label: "Up to 2 non-consecutive spots" },
              { value: "3", label: "Up to 3 non-consecutive spots" },
            ]}
          />
        </div>

        <GlassDateTimePicker
          value={breakTime}
          onChange={(val) => setBreakTime(val)}
          placeholder="Choose ad break airtime"
        />

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => void generatePlan()}
            disabled={planning || activeCount === 0}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-3 py-2 text-xs font-bold text-[#00CEC8] transition hover:bg-[#00CEC8]/25 disabled:opacity-50"
          >
            <Sparkles size={13} /> {planning ? "Planning..." : "Preview Rotation"}
          </button>
          <button
            type="button"
            onClick={() => void airBreakNow()}
            disabled={airingNow || activeCount === 0}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-[#FF9C5F] px-3 py-2 text-xs font-bold text-[#2b1102] shadow-md shadow-[#FF9C5F]/25 transition hover:bg-[#ff8a42] disabled:opacity-50"
          >
            <Play size={13} /> {airingNow ? "Starting..." : "Air Now"}
          </button>
          <button
            type="submit"
            disabled={scheduling || !breakTime || activeCount === 0}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-[#00CEC8] px-3 py-2 text-xs font-bold text-[#032023] shadow-md shadow-[#00CEC8]/25 transition hover:bg-[#00b5af] disabled:opacity-50"
          >
            <CalendarClock size={13} /> {scheduling ? "Scheduling..." : "Schedule Break"}
          </button>
        </div>

        {plan && (
          <div className="glass-subcard space-y-1.5 p-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-white">
                Planned spots ({plan.spots.length})
              </span>
              <span className="font-mono text-[10px] text-[#00CEC8]">
                {formatDuration(plan.total_duration_seconds) || "0:00"} total
              </span>
            </div>
            {plan.spots.length ? (
              plan.spots.map((s, idx) => (
                <p key={s.id} className="muted text-[11px]">
                  {idx + 1}. {s.name} {s.duration_seconds > 0 ? `(${formatDuration(s.duration_seconds)})` : ""}
                </p>
              ))
            ) : (
              <p className="muted text-[11px]">{plan.warnings[0] ?? "No active ads available."}</p>
            )}
          </div>
        )}
      </form>
    </div>
  );
}

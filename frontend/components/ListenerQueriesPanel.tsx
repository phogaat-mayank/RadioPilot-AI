"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, ListPlus, MessageSquareHeart, Play, Sparkles, Trash2, XCircle } from "lucide-react";
import GlassSelect from "./GlassSelect";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

type Song = { id: number; title: string; artist: string; duration_seconds: number };

export type ListenerRequestItem = {
  id: number;
  user_id: number;
  user_email: string;
  source: string;
  query_text: string;
  requested_song?: string | null;
  nova_reply?: string | null;
  status: string;
  admin_reply?: string | null;
  resolved_song_id?: number | null;
  resolved_song_title?: string | null;
  resolved_by?: string | null;
  created_at: string;
  resolved_at?: string | null;
  suggested_songs?: Song[];
  missing_from_library?: boolean;
  fallback_artist?: string | null;
  external_listen_url?: string | null;
};

type RequestApprovalSettings = {
  auto_approve_enabled: boolean;
  recent_play_cooldown_minutes: number;
  max_queue_depth: number;
  queue_position: "next" | "end";
};

const DEFAULT_APPROVAL_SETTINGS: RequestApprovalSettings = {
  auto_approve_enabled: false,
  recent_play_cooldown_minutes: 30,
  max_queue_depth: 20,
  queue_position: "end",
};

type Props = {
  token: string;
  songs: Song[];
  onResolved: () => Promise<void> | void;
  onPendingCountChange?: (count: number) => void;
};

export default function ListenerQueriesPanel({ token, songs, onResolved, onPendingCountChange }: Props) {
  const [requests, setRequests] = useState<ListenerRequestItem[]>([]);
  const [filter, setFilter] = useState<"pending" | "all">("pending");
  const [selectedSongs, setSelectedSongs] = useState<Record<number, string>>({});
  const [replies, setReplies] = useState<Record<number, string>>({});
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [approvalSettings, setApprovalSettings] = useState<RequestApprovalSettings>(DEFAULT_APPROVAL_SETTINGS);
  const [togglingAutoQueue, setTogglingAutoQueue] = useState(false);

  const loadRequests = async (activeFilter = filter) => {
    try {
      const qs = activeFilter === "pending" ? "?status=pending" : "";
      const res = await fetch(`${API}/requests${qs}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) return;
      const data: ListenerRequestItem[] = await res.json();
      setRequests(Array.isArray(data) ? data : []);

      // Pre-select the top suggested library match for pending items if admin hasn't chosen yet
      setSelectedSongs((prev) => {
        const next = { ...prev };
        for (const item of data) {
          if (next[item.id] === undefined && item.suggested_songs && item.suggested_songs.length > 0) {
            next[item.id] = String(item.suggested_songs[0].id);
          }
        }
        return next;
      });

      if (activeFilter === "pending") {
        onPendingCountChange?.(data.length);
      } else {
        onPendingCountChange?.(data.filter((r) => r.status === "pending").length);
      }
    } catch {
      // Non-blocking poll
    }
  };

  const loadApprovalSettings = async () => {
    try {
      const res = await fetch(`${API}/requests/settings`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) return;
      const data: RequestApprovalSettings = await res.json();
      if (data && typeof data.auto_approve_enabled === "boolean") {
        setApprovalSettings(data);
      }
    } catch {
      // Non-blocking settings load
    }
  };

  useEffect(() => {
    void loadApprovalSettings();
  }, [token]);

  useEffect(() => {
    void loadRequests(filter);
    // Primary updates arrive instantly over WebSocket; slow interval is a safety fallback
    const timer = window.setInterval(() => void loadRequests(filter), 30000);
    const handleRefresh = (event: Event) => {
      const detail = (event as CustomEvent<{ action?: string } | undefined>)?.detail;
      if (detail?.action === "settings") {
        void loadApprovalSettings();
      }
      void loadRequests(filter);
    };
    window.addEventListener("station-refresh", handleRefresh);
    window.addEventListener("requests-refresh", handleRefresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("station-refresh", handleRefresh);
      window.removeEventListener("requests-refresh", handleRefresh);
    };
  }, [token, filter]);

  const toggleAutoQueue = async () => {
    if (togglingAutoQueue) return;
    setError("");
    setTogglingAutoQueue(true);
    try {
      const res = await fetch(`${API}/requests/settings`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ auto_approve_enabled: !approvalSettings.auto_approve_enabled }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not toggle Auto-Queue");
      setApprovalSettings(data as RequestApprovalSettings);
      await loadRequests(filter);
      await onResolved();
      window.dispatchEvent(new Event("station-refresh"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not toggle Auto-Queue");
    } finally {
      setTogglingAutoQueue(false);
    }
  };

  const resolveItem = async (
    item: ListenerRequestItem,
    action: "queue_song" | "play_song" | "solve" | "dismiss"
  ) => {
    setError("");
    const pickedSongId = selectedSongs[item.id] ? Number(selectedSongs[item.id]) : null;
    if ((action === "queue_song" || action === "play_song") && !pickedSongId) {
      setError("Pick a song from the library dropdown first to queue or play.");
      return;
    }

    setBusyId(item.id);
    try {
      const res = await fetch(`${API}/requests/${item.id}/resolve`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          song_id: pickedSongId,
          admin_reply: replies[item.id]?.trim() || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data?.detail || "Could not resolve query");
      await loadRequests(filter);
      await onResolved();
      window.dispatchEvent(new Event("station-refresh"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Resolution failed");
    } finally {
      setBusyId(null);
    }
  };

  const deleteItem = async (id: number) => {
    setError("");
    try {
      const res = await fetch(`${API}/requests/${id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error("Delete failed");
      await loadRequests(filter);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete item");
    }
  };

  return (
    <section id="admin-queries-section" className="panel p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-[#FF9C5F] text-[#2b1102]">
            <MessageSquareHeart size={18} />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="font-bold text-sm text-white">Listener Queries & Song Requests</h2>
              <span className="badge-coral px-2 py-0.5 text-[11px]">{requests.length}</span>
            </div>
            <p className="text-[11px] text-slate-400">
              Live user questions & song requests from Listener Dashboards & NOVA chat
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            role="switch"
            aria-checked={approvalSettings.auto_approve_enabled}
            disabled={togglingAutoQueue}
            onClick={() => void toggleAutoQueue()}
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] font-semibold transition disabled:opacity-60 ${
              approvalSettings.auto_approve_enabled
                ? "border-[#00CEC8]/60 bg-[#00CEC8]/20 text-[#00CEC8] shadow-[0_0_14px_rgba(0,206,200,0.22)]"
                : "border-white/15 bg-white/[0.05] text-slate-300 hover:border-white/30 hover:text-white"
            }`}
            title="Toggle automatic queueing for safe matching song requests"
          >
            <Sparkles size={12} />
            <span>Auto-Queue: {approvalSettings.auto_approve_enabled ? "ON" : "OFF"}</span>
          </button>

          <div className="glass-capsule-bar flex items-center gap-1 p-1 text-xs">
            <button
              type="button"
              onClick={() => setFilter("pending")}
              className={`glass-capsule-btn px-3 py-1 ${filter === "pending" ? "glass-capsule-btn-active" : ""}`}
            >
              Pending
            </button>
            <button
              type="button"
              onClick={() => setFilter("all")}
              className={`glass-capsule-btn px-3 py-1 ${filter === "all" ? "glass-capsule-btn-active" : ""}`}
            >
              All History
            </button>
          </div>
        </div>
      </div>

      {error && (
        <p className="mb-3 rounded-xl border border-rose-500/35 bg-rose-500/15 px-3 py-2 text-xs text-rose-300">
          {error}
        </p>
      )}

      {requests.length === 0 ? (
        <p className="py-6 text-center text-xs text-slate-400">
          {filter === "pending"
            ? "No pending listener queries right now. New requests from users appear here live."
            : "No listener queries logged yet."}
        </p>
      ) : (
        <div className="max-h-[420px] space-y-3 overflow-y-auto pr-1">
          {requests.map((item) => {
            const isPending = item.status === "pending";
            const matchedIds = new Set((item.suggested_songs ?? []).map((s) => s.id));
            const remainingSongs = songs.filter((s) => !matchedIds.has(s.id));

            return (
              <div key={item.id} className="glass-subcard space-y-2.5 p-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-[#00CEC8]">{item.user_email}</span>
                    <span className="rounded-full border border-white/15 bg-white/10 px-2 py-0.5 text-[10px] text-slate-300">
                      {item.source === "nova_chat" ? "NOVA Chat" : "Direct Query"}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                        item.status === "solved"
                          ? "bg-[#00CEC8]/20 text-[#00CEC8]"
                          : item.status === "dismissed"
                          ? "bg-rose-500/20 text-rose-300"
                          : "bg-amber-500/20 text-amber-300"
                      }`}
                    >
                      {item.status}
                    </span>
                    {item.resolved_by === "auto_moderator" && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-2 py-0.5 text-[10px] font-semibold text-[#00CEC8]">
                        <Sparkles size={10} /> Auto-Approved
                      </span>
                    )}
                    {item.missing_from_library && (
                      <span className="rounded-full border border-[#FF9C5F]/40 bg-[#FF9C5F]/15 px-2 py-0.5 text-[10px] font-semibold text-[#FF9C5F]">
                        Not in Library
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-slate-400">
                      {new Date(item.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                    </span>
                    <button
                      type="button"
                      onClick={() => void deleteItem(item.id)}
                      className="rounded-md p-1 text-slate-500 hover:bg-rose-500/20 hover:text-rose-300 transition"
                      title="Delete request entry"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>

                <p className="text-sm font-medium text-white">{item.query_text}</p>

                {item.requested_song && (
                  <p className="text-[11px] text-[#FCEFC3]">
                    Requested Song: <span className="font-semibold">{item.requested_song}</span>
                  </p>
                )}

                {item.nova_reply && (
                  <p className="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-[11px] text-slate-300">
                    <span className="font-semibold text-[#00CEC8]">NOVA:</span> {item.nova_reply}
                  </p>
                )}

                {isPending ? (
                  <div className="space-y-2 border-t border-white/10 pt-2.5">
                    {item.suggested_songs && item.suggested_songs.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[11px] text-slate-400">Library Matches:</span>
                        {item.suggested_songs.map((s) => (
                          <button
                            key={s.id}
                            type="button"
                            onClick={() => setSelectedSongs((prev) => ({ ...prev, [item.id]: String(s.id) }))}
                            className={`rounded-full px-2.5 py-0.5 text-[11px] transition ${
                              selectedSongs[item.id] === String(s.id)
                                ? "bg-[#00CEC8] font-semibold text-[#032023]"
                                : "border border-white/15 bg-white/5 text-slate-200 hover:border-[#00CEC8]/50"
                            }`}
                          >
                            {s.title} — {s.artist}
                          </button>
                        ))}
                      </div>
                    )}

                    <div className="grid grid-cols-1 gap-2">
                      <GlassSelect<string>
                        value={selectedSongs[item.id] ?? ""}
                        onChange={(val) => setSelectedSongs((prev) => ({ ...prev, [item.id]: val }))}
                        size="sm"
                        placeholder="— Pick song from library (optional) —"
                        ariaLabel={`Select song for request ${item.id}`}
                        options={[
                          { value: "", label: "— Pick song from library (optional) —" },
                          ...(item.suggested_songs?.map((s) => ({
                            value: String(s.id),
                            label: `★ ${s.title} — ${s.artist}`,
                          })) ?? []),
                          ...remainingSongs.map((s) => ({
                            value: String(s.id),
                            label: `${s.title} — ${s.artist}`,
                          })),
                        ]}
                      />

                      <input
                        value={replies[item.id] ?? ""}
                        onChange={(e) => setReplies((prev) => ({ ...prev, [item.id]: e.target.value }))}
                        placeholder="Reply to user (e.g. Playing next for you!)"
                        className="glass-input px-2.5 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none"
                      />
                    </div>

                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={busyId === item.id || !selectedSongs[item.id]}
                        onClick={() => void resolveItem(item, "queue_song")}
                        title="Add song to the top of the queue (plays next after current track)"
                        className="flex items-center gap-1 rounded-lg bg-[#00CEC8] px-3 py-1.5 text-xs font-bold text-[#032023] hover:bg-[#00b5af] transition disabled:opacity-40"
                      >
                        <ListPlus size={13} /> Queue & Solve
                      </button>

                      <button
                        type="button"
                        disabled={busyId === item.id || !selectedSongs[item.id]}
                        onClick={() => void resolveItem(item, "play_song")}
                        className="flex items-center gap-1 rounded-lg bg-[#FF9C5F] px-3 py-1.5 text-xs font-bold text-[#2b1102] hover:opacity-90 transition disabled:opacity-40"
                      >
                        <Play size={13} /> Play Now & Solve
                      </button>

                      <button
                        type="button"
                        disabled={busyId === item.id}
                        onClick={() => void resolveItem(item, "solve")}
                        className="flex items-center gap-1 rounded-lg border border-[#00CEC8]/40 bg-[#00CEC8]/15 px-3 py-1.5 text-xs font-semibold text-[#00CEC8] hover:bg-[#00CEC8]/25 transition disabled:opacity-40"
                      >
                        <CheckCircle2 size={13} /> Mark Solved
                      </button>

                      <button
                        type="button"
                        disabled={busyId === item.id}
                        onClick={() => void resolveItem(item, "dismiss")}
                        className="flex items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/15 px-3 py-1.5 text-xs font-semibold text-rose-300 hover:bg-rose-500/25 transition disabled:opacity-40"
                      >
                        <XCircle size={13} /> Dismiss
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="border-t border-white/10 pt-2 text-[11px] text-slate-300 space-y-1">
                    {item.resolved_song_title && (
                      <p className="text-[#00CEC8]">
                        Song Fulfilled: <span className="font-semibold">{item.resolved_song_title}</span>
                      </p>
                    )}
                    {item.admin_reply && (
                      <p>
                        <span className="font-semibold text-white">Admin Reply:</span> {item.admin_reply}
                      </p>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

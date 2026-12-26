"use client";

import { useState } from "react";
import { ArrowBigUp, ChevronDown, ChevronUp, Flame, GripVertical, ListMusic, ThumbsUp, Trash2, X } from "lucide-react";
import SongArtwork from "./SongArtwork";

export type QueueSongItem = {
  id: number;
  title: string;
  artist: string;
  duration_seconds: number;
  file_path: string;
};

export type SongEngagementSummary = {
  likes: number;
  fires: number;
  upvotes: number;
  score: number;
};

type Props = {
  queue: QueueSongItem[];
  engagement?: Record<number, SongEngagementSummary>;
  formatDuration: (seconds: number) => string;
  onClearQueue: () => void | Promise<void>;
  onMoveItem: (fromIndex: number, toIndex: number, song: QueueSongItem) => void | Promise<void>;
  onRemoveItem: (index: number, song: QueueSongItem) => void | Promise<void>;
  onSortByVotes?: () => void | Promise<void>;
};

/**
 * Interactive Live Queue management panel supporting drag-and-drop reordering,
 * accessible Move Up / Move Down buttons, live listener vote badges, and single-item removal.
 */
export default function LiveQueuePanel({
  queue,
  engagement,
  formatDuration,
  onClearQueue,
  onMoveItem,
  onRemoveItem,
  onSortByVotes,
}: Props) {
  const [draggedIndex, setDraggedIndex] = useState<number | null>(null);
  const [dropTargetIndex, setDropTargetIndex] = useState<number | null>(null);
  const [busyIndex, setBusyIndex] = useState<number | null>(null);

  const occurrenceCounts = new Map<number, number>();
  const rowKeys = queue.map((song) => {
    const count = occurrenceCounts.get(song.id) ?? 0;
    occurrenceCounts.set(song.id, count + 1);
    return `${song.id}-occ-${count}`;
  });

  const resetDrag = () => {
    setDraggedIndex(null);
    setDropTargetIndex(null);
  };

  const handleMove = async (fromIndex: number, toIndex: number, song: QueueSongItem) => {
    if (fromIndex === toIndex || fromIndex < 0 || toIndex < 0 || toIndex >= queue.length) return;
    setBusyIndex(toIndex);
    try {
      await onMoveItem(fromIndex, toIndex, song);
    } finally {
      setBusyIndex(null);
    }
  };

  const handleRemove = async (index: number, song: QueueSongItem) => {
    setBusyIndex(index);
    try {
      await onRemoveItem(index, song);
    } finally {
      setBusyIndex(null);
    }
  };

  const hasUpvotes = queue.some((song) => (engagement?.[song.id]?.upvotes ?? 0) > 0);

  return (
    <section className="panel p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <ListMusic size={19} className="text-[#00CEC8]" />
          <h2 className="font-bold text-white">Live queue</h2>
          {Boolean(queue.length) && (
            <span className="badge-turquoise px-2 py-0.5 text-[11px]">{queue.length}</span>
          )}
          {queue.length > 1 && (
            <span className="hidden sm:inline text-[11px] text-slate-400">
              Drag tracks or use arrows to reorder
            </span>
          )}
        </div>
        {Boolean(queue.length) && (
          <div className="flex items-center gap-2">
            {onSortByVotes && queue.length > 1 && hasUpvotes && (
              <button
                type="button"
                onClick={() => void onSortByVotes()}
                className="flex items-center gap-1 rounded-lg border border-[#00CEC8]/35 bg-[#00CEC8]/15 px-2.5 py-1 text-xs font-semibold text-[#00CEC8] transition hover:bg-[#00CEC8]/25"
                title="Promote upcoming tracks with the most listener upvotes"
              >
                <ArrowBigUp size={13} /> Sort by votes
              </button>
            )}
            <button
              type="button"
              onClick={() => void onClearQueue()}
              className="flex items-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/25"
            >
              <Trash2 size={13} /> Clear queue
            </button>
          </div>
        )}
      </div>

      {queue.length ? (
        <div className="max-h-64 space-y-2 overflow-y-auto pr-1">
          {queue.map((song, i) => {
            const qDur = formatDuration(song.duration_seconds);
            const stats = engagement?.[song.id];
            const isDragging = draggedIndex === i;
            const isDropTarget = dropTargetIndex === i && draggedIndex !== null && draggedIndex !== i;
            const isFirst = i === 0;
            const isLast = i === queue.length - 1;

            return (
              <div
                key={rowKeys[i]}
                draggable={queue.length > 1}
                onDragStart={(e) => {
                  if (queue.length <= 1) return;
                  e.dataTransfer.effectAllowed = "move";
                  e.dataTransfer.setData("text/plain", String(i));
                  setDraggedIndex(i);
                  setDropTargetIndex(i);
                }}
                onDragOver={(e) => {
                  if (draggedIndex === null) return;
                  e.preventDefault();
                  e.dataTransfer.dropEffect = "move";
                  if (dropTargetIndex !== i) {
                    setDropTargetIndex(i);
                  }
                }}
                onDragLeave={() => {
                  if (dropTargetIndex === i) {
                    setDropTargetIndex(null);
                  }
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  const rawFrom = draggedIndex ?? Number(e.dataTransfer.getData("text/plain"));
                  resetDrag();
                  if (!Number.isNaN(rawFrom) && rawFrom !== i) {
                    void handleMove(rawFrom, i, queue[rawFrom] ?? song);
                  }
                }}
                onDragEnd={resetDrag}
                className={`glass-subcard group flex items-center gap-2.5 px-3 py-2.5 text-xs transition-all duration-150 ${
                  queue.length > 1 ? "cursor-grab active:cursor-grabbing" : ""
                } ${isDragging ? "opacity-45 scale-[0.98] border-[#00CEC8]/50" : ""} ${
                  isDropTarget
                    ? "!border-[#00CEC8]/85 !bg-[#00CEC8]/15 shadow-[0_0_18px_rgba(0,206,200,0.24)]"
                    : ""
                } ${busyIndex === i ? "opacity-75" : ""}`}
              >
                {queue.length > 1 && (
                  <span
                    aria-hidden="true"
                    title="Drag to reorder"
                    className="shrink-0 text-slate-500 transition-colors group-hover:text-[#00CEC8]"
                  >
                    <GripVertical size={14} />
                  </span>
                )}

                <span className="w-5 shrink-0 text-center font-mono font-bold text-[#00CEC8]">
                  {i + 1}
                </span>

                <SongArtwork songId={song.id} title={song.title} size="sm" />

                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <p className="truncate font-medium text-slate-200">{song.title}</p>
                    {qDur && (
                      <span className="shrink-0 rounded-full border border-white/15 bg-white/10 px-2 py-0.5 font-mono text-[10px] font-semibold text-[#00CEC8]">
                        {qDur}
                      </span>
                    )}
                    {Boolean(stats?.upvotes) && (
                      <span
                        title={`${stats?.upvotes} listener upvote(s)`}
                        className="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-[#00CEC8]/35 bg-[#00CEC8]/15 px-1.5 py-0.5 text-[10px] font-bold text-[#00CEC8]"
                      >
                        <ArrowBigUp size={11} />
                        {stats?.upvotes}
                      </span>
                    )}
                    {Boolean(stats?.fires) && (
                      <span
                        title={`${stats?.fires} Fire reaction(s)`}
                        className="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-[#FF9C5F]/35 bg-[#FF9C5F]/15 px-1.5 py-0.5 text-[10px] font-bold text-[#FF9C5F]"
                      >
                        <Flame size={10} />
                        {stats?.fires}
                      </span>
                    )}
                    {Boolean(stats?.likes) && (
                      <span
                        title={`${stats?.likes} Like(s)`}
                        className="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-white/15 bg-white/10 px-1.5 py-0.5 text-[10px] font-bold text-slate-200"
                      >
                        <ThumbsUp size={10} />
                        {stats?.likes}
                      </span>
                    )}
                  </div>
                  <p className="truncate text-[11px] text-slate-400">{song.artist}</p>
                </div>

                <div
                  className="flex shrink-0 items-center gap-1"
                  onMouseDown={(e) => e.stopPropagation()}
                >
                  {queue.length > 1 && (
                    <>
                      <button
                        type="button"
                        disabled={isFirst}
                        onClick={() => void handleMove(i, i - 1, song)}
                        aria-label={`Move ${song.title} up`}
                        title="Move up"
                        className="rounded-lg border border-white/10 bg-white/[0.04] p-1 text-slate-300 transition hover:border-[#00CEC8]/45 hover:bg-[#00CEC8]/15 hover:text-[#00CEC8] disabled:cursor-not-allowed disabled:opacity-30 disabled:hover:!transform-none disabled:hover:border-white/10 disabled:hover:bg-white/[0.04] disabled:hover:text-slate-300"
                      >
                        <ChevronUp size={14} />
                      </button>
                      <button
                        type="button"
                        disabled={isLast}
                        onClick={() => void handleMove(i, i + 1, song)}
                        aria-label={`Move ${song.title} down`}
                        title="Move down"
                        className="rounded-lg border border-white/10 bg-white/[0.04] p-1 text-slate-300 transition hover:border-[#00CEC8]/45 hover:bg-[#00CEC8]/15 hover:text-[#00CEC8] disabled:cursor-not-allowed disabled:opacity-30 disabled:hover:!transform-none disabled:hover:border-white/10 disabled:hover:bg-white/[0.04] disabled:hover:text-slate-300"
                      >
                        <ChevronDown size={14} />
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleRemove(i, song)}
                    aria-label={`Remove ${song.title} from live queue`}
                    title="Remove from queue"
                    className="rounded-lg border border-white/10 bg-white/[0.04] p-1 text-slate-400 transition hover:border-rose-500/40 hover:bg-rose-500/20 hover:text-rose-300"
                  >
                    <X size={13} />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <p className="muted text-sm">Add a song from the library to begin.</p>
      )}
    </section>
  );
}

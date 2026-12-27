"""Thread-safe playback controller; the only audio-command authority."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import socket
from pathlib import Path
from typing import Protocol

from models.entities import Song

logger = logging.getLogger(__name__)


def _deduplicate_preserve_order(
    items: Iterable[SongSnapshot],
    *,
    exclude_ids: set[int] | None = None,
) -> list[SongSnapshot]:
    """Return snapshots with duplicate song IDs removed in first-seen order."""
    seen: set[int] = set(exclude_ids) if exclude_ids else set()
    unique: list[SongSnapshot] = []
    for item in items:
        if item.id in seen:
            continue
        seen.add(item.id)
        unique.append(item)
    return unique


def _avoid_immediate_repeat(
    items: list[SongSnapshot],
    current_song: SongSnapshot | None,
) -> list[SongSnapshot]:
    """Rotate away from an immediate repeat of current_song when alternatives exist."""
    if current_song is None or len(items) <= 1 or items[0].id != current_song.id:
        return items
    has_alternative = any(item.id != current_song.id for item in items[1:])
    if not has_alternative:
        return items
    reordered = list(items)
    repeated = reordered.pop(0)
    reordered.insert(1, repeated)
    return reordered


@dataclass
class SongSnapshot:
    """Session-decoupled song representation that prevents DetachedInstanceError."""
    id: int
    title: str
    artist: str
    album: str | None
    genre: str | None
    duration_seconds: float
    file_path: str

    @classmethod
    def from_song(cls, song: object | None) -> SongSnapshot | None:
        """Create a detached snapshot from an ORM entity or dict."""
        if song is None:
            return None
        if isinstance(song, cls):
            return song
        return cls(
            id=int(getattr(song, "id")),
            title=str(getattr(song, "title", "Unknown Title")),
            artist=str(getattr(song, "artist", "Unknown Artist")),
            album=getattr(song, "album", None),
            genre=getattr(song, "genre", None),
            duration_seconds=float(getattr(song, "duration_seconds", 0.0) or 0.0),
            file_path=str(getattr(song, "file_path", "")),
        )



class AudioEngine(Protocol):
    """Minimal audio-engine contract for VLC and future Liquidsoap adapters."""

    def play(self, path: str) -> None: ...
    def pause(self) -> None: ...
    def stop(self) -> None: ...
    def set_volume(self, volume: int) -> None: ...


class NullAudioEngine:
    """Safe development engine that tracks commands but emits no audio."""

    def play(self, path: str) -> None:
        """Accept a playback request without producing output."""
        logger.info("Null audio engine play", extra={"path": path})

    def pause(self) -> None:
        """Accept a pause request."""

    def stop(self) -> None:
        """Accept a stop request."""

    def set_volume(self, volume: int) -> None:
        """Accept a volume request."""

    def crossfade(self, prev_path: str, next_path: str, duration_seconds: float) -> None:
        """Accept a crossfade transition request without producing output."""
        logger.info("Null audio engine crossfade", extra={"prev": prev_path, "next": next_path, "duration": duration_seconds})


class VlcAudioEngine:
    """VLC adapter for real audio output, isolated from station policy."""

    def __init__(self, output: str = "") -> None:
        """Create one VLC media player, optionally targeting a VLC output module."""
        try:
            import vlc
        except ImportError as error:
            raise RuntimeError("python-vlc is unavailable; install VLC and python-vlc") from error
        options = [f"--aout={output}"] if output else []
        self._vlc = vlc.Instance(*options)
        self._player = self._vlc.media_player_new()

    def play(self, path: str) -> None:
        """Load and play a local media path."""
        media = self._vlc.media_new_path(path)
        self._player.set_media(media)
        self._player.play()

    def crossfade(self, prev_path: str, next_path: str, duration_seconds: float) -> None:
        """Transition VLC playback to the next track while recording crossfade duration."""
        logger.info("VLC track crossfade", extra={"prev": prev_path, "next": next_path, "duration": duration_seconds})
        self.play(next_path)

    def pause(self) -> None:
        """Toggle VLC pause state."""
        self._player.pause()

    def stop(self) -> None:
        """Stop VLC output."""
        self._player.stop()

    def set_volume(self, volume: int) -> None:
        """Set VLC output volume."""
        self._player.audio_set_volume(volume)


class LiquidsoapAudioEngine:
    """Queue-only Liquidsoap adapter that never exposes engine control to AI."""

    def __init__(self, host: str, port: int, media_prefix: str) -> None:
        """Configure the private Liquidsoap command endpoint and media mount."""
        self._host, self._port, self._media_prefix = host, port, Path(media_prefix)

    def play(self, path: str) -> None:
        """Push a shared-media request to Liquidsoap's dedicated queue."""
        mapped_path = self._media_prefix / Path(path).name
        self._command(f"queue.push {mapped_path}")

    def crossfade(self, prev_path: str, next_path: str, duration_seconds: float) -> None:
        """Push the next track for Liquidsoap crossfade output."""
        logger.info("Liquidsoap crossfade transition", extra={"prev": prev_path, "next": next_path, "duration": duration_seconds})
        self.play(next_path)

    def pause(self) -> None:
        """Pause is intentionally not mapped: broadcast outputs stay continuous."""
        logger.warning("Liquidsoap pause requested; preserving continuous broadcast output")

    def stop(self) -> None:
        """Skip the queued request without tearing down the encoder connection."""
        self._command("queue.skip")

    def set_volume(self, volume: int) -> None:
        """Keep volume state in RadioPilot; production gain belongs in Liquidsoap DSP."""
        logger.info("Liquidsoap gain update recorded", extra={"volume": volume})

    def _command(self, command: str) -> None:
        """Send one bounded command to the internal, unauthenticated control socket."""
        try:
            with socket.create_connection((self._host, self._port), timeout=2) as connection:
                connection.sendall(f"{command}\nexit\n".encode("utf-8"))
                reply = connection.recv(4096).decode("utf-8", errors="replace")
                if "ERROR" in reply.upper():
                    raise RuntimeError(reply.strip())
        except OSError as error:
            raise RuntimeError("Liquidsoap output service is unavailable") from error


class PlaybackController:
    """Serialize all playback operations and maintain broadcast state."""

    def __init__(self, engine: AudioEngine | None = None, crossfade_seconds: float = 3.0) -> None:
        """Create a controller backed by a safely swappable audio engine."""
        self._engine = engine or NullAudioEngine()
        self._queue: deque[SongSnapshot] = deque()
        self._history: deque[SongSnapshot] = deque(maxlen=100)
        self._current: SongSnapshot | None = None
        self._status = "stopped"
        self._position_seconds = 0.0
        self._started_at: datetime | None = None
        self._volume = 75
        self._playback_revision = 0
        self._crossfade_seconds = max(0.0, min(3.0, float(crossfade_seconds)))
        self._crossfade_until: datetime | None = None
        self._crossfading_from_id: int | None = None
        self._ducked = False
        self._duck_target_percent = 15
        self._duck_until: datetime | None = None
        self._active_announcement: dict | None = None
        self._pending_news_schedules: deque[int] = deque()
        self._news_broadcasting_until: datetime | None = None
        self._active_news_started_at: datetime | None = None
        self._active_news_payload: dict | None = None
        self._pending_ad_breaks: deque[list[dict]] = deque()
        self._active_ad_spots: deque[dict] = deque()
        self._active_ad: dict | None = None
        self._active_ad_total: int = 0
        self._active_ad_index: int = 0
        self._active_ad_started_at: datetime | None = None
        self._active_ad_break_revision: int = 0
        self._lock = asyncio.Lock()

    async def queue(
        self,
        song: Song | SongSnapshot,
        *,
        front: bool = False,
        allow_duplicate: bool = False,
        exclude_current: bool = False,
    ) -> str:
        """Append or promote an asset without stacking duplicate live queue entries.

        Returns one of 'queued', 'promoted', 'already_queued', or 'skipped'.
        """
        snapshot = SongSnapshot.from_song(song)
        if not snapshot:
            return "skipped"
        async with self._lock:
            if allow_duplicate:
                if front:
                    self._queue.appendleft(snapshot)
                else:
                    self._queue.append(snapshot)
                return "queued"

            items = list(self._queue)
            if exclude_current and self._current is not None and self._current.id == snapshot.id:
                return "skipped"

            existing_indices = [idx for idx, item in enumerate(items) if item.id == snapshot.id]
            if front:
                filtered = [item for item in items if item.id != snapshot.id]
                # Avoid playing the exact same track back-to-back if another queued song can go first.
                insert_at = 1 if (self._current is not None and self._current.id == snapshot.id and filtered) else 0
                filtered.insert(insert_at, snapshot)
                self._queue = deque(filtered)
                return "promoted" if existing_indices else "queued"

            if existing_indices:
                return "already_queued"

            self._queue.append(snapshot)
            return "queued"

    async def queue_many(self, songs: list[Song | SongSnapshot]) -> None:
        """Append a validated sequence of assets, dropping immediate back-to-back duplicates."""
        snapshots = [s for s in (SongSnapshot.from_song(song) for song in songs) if s]
        async with self._lock:
            last_id = self._queue[-1].id if self._queue else (self._current.id if self._current else None)
            filtered: list[SongSnapshot] = []
            for snapshot in snapshots:
                if last_id is not None and snapshot.id == last_id:
                    continue
                filtered.append(snapshot)
                last_id = snapshot.id
            self._queue.extend(filtered)

    async def queue_unique_many(
        self,
        songs: Iterable[Song | SongSnapshot],
        *,
        exclude_current: bool = False,
        max_total: int | None = None,
    ) -> list[SongSnapshot]:
        """Atomically append unseen assets under lock without creating duplicates or exceeding max_total."""
        snapshots = [s for s in (SongSnapshot.from_song(song) for song in songs) if s]
        async with self._lock:
            deduped_existing = _deduplicate_preserve_order(self._queue)
            if len(deduped_existing) != len(self._queue):
                self._queue = deque(deduped_existing)
            seen_ids = {item.id for item in self._queue}
            if exclude_current and self._current is not None:
                seen_ids.add(self._current.id)
            accepted: list[SongSnapshot] = []
            for snapshot in snapshots:
                if max_total is not None and len(self._queue) >= max_total:
                    break
                if snapshot.id in seen_ids:
                    continue
                seen_ids.add(snapshot.id)
                self._queue.append(snapshot)
                accepted.append(snapshot)
            return accepted

    async def clear_queue(self) -> int:
        """Clear all pending items from the playback queue."""
        async with self._lock:
            count = len(self._queue)
            self._queue.clear()
            return count

    async def move_queue_item(self, from_index: int, to_index: int, song_id: int | None = None) -> SongSnapshot:
        """Move one queued item to a new zero-based index without touching active playback."""
        async with self._lock:
            items = list(self._queue)
            size = len(items)
            if from_index < 0 or from_index >= size or to_index < 0 or to_index >= size:
                raise ValueError("Queue position is out of range; the live queue may have updated")
            if song_id is not None and items[from_index].id != song_id:
                raise ValueError("Queue order changed concurrently; please refresh and try again")
            moved = items.pop(from_index)
            items.insert(to_index, moved)
            self._queue = deque(items)
            return moved

    async def remove_queue_item(self, index: int, song_id: int | None = None) -> SongSnapshot:
        """Remove a single queued item by zero-based index without clearing other queued items."""
        async with self._lock:
            items = list(self._queue)
            if index < 0 or index >= len(items):
                raise ValueError("Queue position is out of range; the live queue may have updated")
            if song_id is not None and items[index].id != song_id:
                raise ValueError("Queue order changed concurrently; please refresh and try again")
            removed = items.pop(index)
            self._queue = deque(items)
            return removed

    async def prioritize_by_upvotes(self, upvote_counts: dict[int, int]) -> bool:
        """Stably promote higher-upvoted unique tracks without placing duplicates or current track back-to-back."""
        async with self._lock:
            items = list(self._queue)
            if not items:
                return False
            deduped = _deduplicate_preserve_order(items)
            reordered = sorted(deduped, key=lambda item: upvote_counts.get(item.id, 0), reverse=True)
            reordered = _avoid_immediate_repeat(reordered, self._current)
            if reordered == items:
                return False
            self._queue = deque(reordered)
            return True

    async def interrupt_with_playlist(self, songs: list[Song | SongSnapshot]) -> None:
        """Start a priority playlist and retain unique interrupted queue tracks for resumption."""
        if not songs:
            raise ValueError("Cannot interrupt playback with an empty playlist")
        raw_snapshots = [s for s in (SongSnapshot.from_song(song) for song in songs) if s]
        snapshots = _deduplicate_preserve_order(raw_snapshots)
        if not snapshots:
            raise ValueError("No valid songs found in playlist")
        async with self._lock:
            target, remaining = snapshots[0], snapshots[1:]
            resume_candidates = list(self._queue)
            if self._current is not None:
                resume_candidates.insert(0, self._current)
            resume_queue = _deduplicate_preserve_order(
                resume_candidates,
                exclude_ids={target.id, *(item.id for item in remaining)},
            )
            now = datetime.now(timezone.utc)
            self._queue = deque([*remaining, *resume_queue])
            self._start_track_unlocked(target, now)

    async def enqueue_scheduled_playlist(self, songs: list[Song | SongSnapshot]) -> bool:
        """Play a scheduled playlist now when idle, or queue unique items right after any playing track finishes.

        Returns True when playback started immediately, False when deferred behind an active track/news.
        """
        if not songs:
            raise ValueError("Cannot enqueue an empty scheduled playlist")
        raw_snapshots = [s for s in (SongSnapshot.from_song(song) for song in songs) if s]
        snapshots = _deduplicate_preserve_order(raw_snapshots)
        if not snapshots:
            raise ValueError("No valid songs found in playlist")
        async with self._lock:
            now = datetime.now(timezone.utc)
            news_active = self._news_broadcasting_until is not None and now < self._news_broadcasting_until
            if self._status == "playing" or news_active:
                remaining_existing = _deduplicate_preserve_order(
                    self._queue,
                    exclude_ids={item.id for item in snapshots},
                )
                combined = _avoid_immediate_repeat([*snapshots, *remaining_existing], self._current)
                self._queue = deque(combined)
                return False

            target, remaining = snapshots[0], snapshots[1:]
            if self._current and self._current.id != target.id:
                self._history.append(self._current)
            remaining_existing = _deduplicate_preserve_order(
                self._queue,
                exclude_ids={target.id, *(item.id for item in remaining)},
            )
            self._queue = deque([*remaining, *remaining_existing])
            self._start_track_unlocked(target, now)
            return True

    async def queue_pending_news_if_playing(self, schedule_id: int) -> tuple[bool, int, float, float]:
        """Defer a news bulletin when a track is actively playing.

        Returns (deferred, playback_revision, track_duration_seconds, remaining_seconds).
        """
        async with self._lock:
            if self._status == "playing":
                if schedule_id not in self._pending_news_schedules:
                    self._pending_news_schedules.append(schedule_id)
                dur = self._current.duration_seconds if self._current else 0.0
                pos = self._current_position_unlocked()
                remaining = max(0.0, dur - pos) if dur > 0 else 0.0
                return True, self._playback_revision, dur, remaining
            return False, self._playback_revision, 0.0, 0.0

    async def remove_pending_news(self, schedule_id: int) -> None:
        """Remove a cancelled news schedule from the pending-after-track queue."""
        async with self._lock:
            self._pending_news_schedules = deque(sid for sid in self._pending_news_schedules if sid != schedule_id)

    async def set_news_broadcasting(self, duration_seconds: int, news_payload: dict | None = None) -> None:
        """Mark an active spoken news bulletin window so music pauses and news stays synced across sessions."""
        async with self._lock:
            now = datetime.now(timezone.utc)
            self._news_broadcasting_until = now + timedelta(seconds=max(1, duration_seconds))
            self._active_news_started_at = now
            self._active_news_payload = dict(news_payload) if news_payload is not None else None

    async def clear_news_broadcasting(self) -> None:
        """Clear the active spoken news bulletin window and active bulletin state."""
        async with self._lock:
            self._news_broadcasting_until = None
            self._active_news_started_at = None
            self._active_news_payload = None

    async def is_news_broadcasting(self) -> bool:
        """Return whether a spoken news bulletin is currently airing."""
        async with self._lock:
            return self._news_broadcasting_until is not None and datetime.now(timezone.utc) < self._news_broadcasting_until

    async def active_news_state(self) -> dict | None:
        """Return currently airing bulletin details with server elapsed/remaining seconds."""
        async with self._lock:
            now = datetime.now(timezone.utc)
            if (
                self._active_news_payload is None
                or self._news_broadcasting_until is None
                or now >= self._news_broadcasting_until
            ):
                if self._news_broadcasting_until is not None and now >= self._news_broadcasting_until:
                    self._news_broadcasting_until = None
                    self._active_news_started_at = None
                    self._active_news_payload = None
                return None
            started = self._active_news_started_at or now
            elapsed = max(0.0, (now - started).total_seconds())
            remaining = max(0.0, (self._news_broadcasting_until - now).total_seconds())
            return {
                **self._active_news_payload,
                "elapsed_seconds": round(elapsed, 1),
                "remaining_seconds": round(remaining, 1),
            }

    def _serialize_active_ad_unlocked(self, now: datetime) -> dict | None:
        if self._active_ad is None:
            return None
        started = self._active_ad_started_at or now
        dur = max(0.0, float(self._active_ad.get("duration_seconds", 0.0) or 0.0))
        elapsed = max(0.0, (now - started).total_seconds())
        remaining = max(0.0, dur - elapsed) if dur > 0 else 0.0
        return {
            "id": int(self._active_ad["id"]),
            "name": str(self._active_ad["name"]),
            "duration_seconds": dur,
            "spot_index": self._active_ad_index,
            "total_spots": self._active_ad_total,
            "break_revision": self._active_ad_break_revision,
            "elapsed_seconds": round(elapsed, 1),
            "remaining_seconds": round(remaining, 1),
        }

    def _start_ad_spot_unlocked(self, spot: dict, now: datetime) -> dict:
        self._crossfade_until = None
        self._crossfading_from_id = None
        self._news_broadcasting_until = None
        self._active_news_started_at = None
        self._active_news_payload = None
        self._ducked = False
        self._duck_until = None
        self._active_announcement = None
        self._active_ad = dict(spot)
        self._active_ad_started_at = now
        self._active_ad_break_revision += 1
        self._status = "playing"
        self._position_seconds = 0.0
        self._started_at = None
        self._playback_revision += 1
        file_path = spot.get("file_path")
        if file_path:
            self._engine.play(str(file_path))
        return self._serialize_active_ad_unlocked(now) or {}

    def _clear_active_ad_unlocked(self) -> None:
        self._active_ad = None
        self._active_ad_spots.clear()
        self._active_ad_total = 0
        self._active_ad_index = 0
        self._active_ad_started_at = None

    async def queue_or_start_ad_break(
        self,
        spots: list[dict],
        *,
        immediate: bool = False,
    ) -> tuple[bool, dict | None]:
        """Queue an ad break behind the current song, or start it right away if idle/immediate."""
        clean_spots = [dict(s) for s in spots if s and s.get("id") and s.get("file_path")]
        if not clean_spots:
            return False, None
        async with self._lock:
            now = datetime.now(timezone.utc)
            if not immediate and (self._status == "playing" or self._active_ad is not None):
                self._pending_ad_breaks.append(clean_spots)
                return False, None
            # Keep any current song ready in history so music queue continues smoothly after the break
            if self._current and self._active_ad is None:
                self._history.append(self._current)
            self._active_ad_spots = deque(clean_spots[1:])
            self._active_ad_total = len(clean_spots)
            self._active_ad_index = 1
            ad_info = self._start_ad_spot_unlocked(clean_spots[0], now)
            return True, ad_info

    async def complete_ad_spot(self, break_revision: int | None = None) -> tuple[dict | None, bool]:
        """Advance to the next spot in the active ad break, or resume the music queue when done.

        Returns (next_ad_info, break_finished).
        """
        async with self._lock:
            if self._active_ad is None:
                return None, False
            if break_revision is not None and break_revision != self._active_ad_break_revision:
                return None, False
            now = datetime.now(timezone.utc)
            if self._active_ad_spots:
                next_spot = self._active_ad_spots.popleft()
                self._active_ad_index += 1
                return self._start_ad_spot_unlocked(next_spot, now), False
            # All spots finished — clear ad state and immediately start next song in queue
            self._clear_active_ad_unlocked()
            if self._queue:
                target = self._queue.popleft()
                self._start_track_unlocked(target, now)
            else:
                self._engine.stop()
                self._current, self._status = None, "stopped"
                self._position_seconds, self._started_at = 0.0, None
                self._playback_revision += 1
            return None, True

    async def is_ad_id_on_air(self, ad_id: int) -> bool:
        """Return True strictly when the given ad ID is currently airing live."""
        async with self._lock:
            return self._active_ad is not None and int(self._active_ad.get("id", -1)) == int(ad_id)

    async def advance_or_trigger_pending_news(self, expected_revision: int | None = None) -> tuple[int | None, bool]:
        """Finish current track; hold queue and return pending news ID if due, else play next queued track.

        Returns (pending_news_schedule_id, handled).
        """
        async with self._lock:
            if expected_revision is not None and (expected_revision != self._playback_revision or self._status != "playing"):
                return None, False
            if self._pending_ad_breaks and self._active_ad is None:
                if self._current:
                    self._history.append(self._current)
                spots = self._pending_ad_breaks.popleft()
                self._active_ad_spots = deque(spots[1:])
                self._active_ad_total = len(spots)
                self._active_ad_index = 1
                self._start_ad_spot_unlocked(spots[0], datetime.now(timezone.utc))
                return None, True
            if self._pending_news_schedules:
                if self._current:
                    self._history.append(self._current)
                self._engine.stop()
                self._current, self._status = None, "stopped"
                self._position_seconds, self._started_at = 0.0, None
                self._playback_revision += 1
                news_schedule_id = self._pending_news_schedules.popleft()
                return news_schedule_id, True
            self._skip_unlocked()
            return None, True

    async def play(self, song: Song | SongSnapshot | None = None) -> None:
        """Start a supplied asset or the next queued asset."""
        async with self._lock:
            explicit = song is not None
            target = SongSnapshot.from_song(song) if explicit else (self._queue.popleft() if self._queue else None)
            if target is None:
                raise ValueError("Cannot play: queue is empty")
            if explicit and self._queue:
                # Playing a song explicitly removes any pending duplicate copy from the live queue.
                self._queue = deque(item for item in self._queue if item.id != target.id)
            self._news_broadcasting_until = None
            self._active_news_started_at = None
            self._active_news_payload = None
            self._clear_active_ad_unlocked()
            if self._current and self._current.id != target.id:
                self._history.append(self._current)
            self._start_track_unlocked(target, datetime.now(timezone.utc))

    async def pause(self) -> None:
        """Pause the current asset."""
        async with self._lock:
            if self._status != "playing":
                raise ValueError("Playback is not active")
            self._position_seconds = self._current_position_unlocked()
            self._crossfade_until = None
            self._crossfading_from_id = None
            self._engine.pause()
            self._status = "paused"

    async def resume(self) -> None:
        """Resume a paused asset."""
        async with self._lock:
            if self._status != "paused":
                raise ValueError("Playback is not paused")
            self._news_broadcasting_until = None
            self._active_news_started_at = None
            self._active_news_payload = None
            self._engine.pause()
            self._started_at = datetime.now(timezone.utc)
            self._status = "playing"

    async def stop(self) -> None:
        """Stop playback while retaining the queue."""
        async with self._lock:
            self._crossfade_until = None
            self._crossfading_from_id = None
            self._ducked = False
            self._duck_until = None
            self._active_announcement = None
            self._clear_active_ad_unlocked()
            self._engine.stop()
            self._position_seconds, self._status, self._started_at = 0.0, "stopped", None

    async def skip(self) -> None:
        """End the current item and begin the next queued item."""
        async with self._lock:
            self._skip_unlocked()

    async def skip_if_revision(self, playback_revision: int) -> bool:
        """Advance only once for the browser event belonging to the current track."""
        async with self._lock:
            if playback_revision != self._playback_revision or self._status != "playing":
                return False
            self._skip_unlocked()
            return True

    async def advance_if_elapsed(self) -> tuple[int | None, bool]:
        """Advance expired tracks using server wall-clock elapsed time even when no clients are logged in.

        Returns (pending_news_schedule_id, advanced).
        """
        advanced = False
        async with self._lock:
            now = datetime.now(timezone.utc)
            if self._active_ad is not None:
                return None, False
            while self._status == "playing" and self._current is not None and self._current.duration_seconds > 0:
                elapsed = self._current_position_unlocked()
                if elapsed < self._current.duration_seconds:
                    break
                overshoot = max(0.0, elapsed - self._current.duration_seconds)
                self._history.append(self._current)
                advanced = True

                if self._pending_ad_breaks:
                    spots = self._pending_ad_breaks.popleft()
                    self._active_ad_spots = deque(spots[1:])
                    self._active_ad_total = len(spots)
                    self._active_ad_index = 1
                    self._start_ad_spot_unlocked(spots[0], now)
                    return None, True

                if self._pending_news_schedules:
                    self._crossfade_until = None
                    self._crossfading_from_id = None
                    self._engine.stop()
                    self._current, self._status = None, "stopped"
                    self._position_seconds, self._started_at = 0.0, None
                    self._playback_revision += 1
                    news_schedule_id = self._pending_news_schedules.popleft()
                    return news_schedule_id, True

                if not self._queue:
                    self._crossfade_until = None
                    self._crossfading_from_id = None
                    self._engine.stop()
                    self._current, self._status = None, "stopped"
                    self._position_seconds, self._started_at = 0.0, None
                    self._playback_revision += 1
                    break

                target = self._queue.popleft()
                self._start_track_unlocked(target, now, started_at=now - timedelta(seconds=overshoot))
        return None, advanced

    async def previous(self) -> None:
        """Replay the last completed asset."""
        async with self._lock:
            if not self._history:
                raise ValueError("Playback history is empty")
            target = self._history.pop()
            if self._current:
                filtered = [item for item in self._queue if item.id != self._current.id and item.id != target.id]
                self._queue = deque([self._current, *filtered])
            else:
                self._queue = deque(item for item in self._queue if item.id != target.id)
            self._start_track_unlocked(target, datetime.now(timezone.utc))

    async def set_volume(self, volume: int) -> None:
        """Set output volume after range validation by the caller."""
        async with self._lock:
            self._volume = volume
            self._engine.set_volume(self._effective_engine_volume_unlocked())

    async def set_crossfade(self, seconds: float) -> float:
        """Configure track transition crossfade duration (0 disables, else 2.0-3.0s)."""
        async with self._lock:
            val = float(seconds)
            self._crossfade_seconds = 0.0 if val <= 0 else max(2.0, min(3.0, val))
            if self._crossfade_seconds == 0.0:
                self._crossfade_until = None
                self._crossfading_from_id = None
            return self._crossfade_seconds

    async def set_ducking(
        self,
        enabled: bool,
        *,
        duck_percent: int = 15,
        duration_seconds: float | None = None,
        announcement: dict | None = None,
    ) -> dict:
        """Temporarily lower background music volume (default 15%, range 15-30%) during live announcements without stopping playback."""
        async with self._lock:
            now = datetime.now(timezone.utc)
            if enabled:
                self._ducked = True
                self._duck_target_percent = max(15, min(30, int(duck_percent)))
                self._duck_until = now + timedelta(seconds=max(1.0, float(duration_seconds))) if duration_seconds else None
                if announcement is not None:
                    self._active_announcement = {**announcement, "started_at": now.isoformat()}
                self._engine.set_volume(self._effective_engine_volume_unlocked())
            else:
                self._ducked = False
                self._duck_until = None
                self._active_announcement = None
                self._engine.set_volume(self._volume)
        return await self.state()

    async def active_announcement_state(self) -> dict | None:
        """Return currently airing short RJ intro, weather, or time announcement with elapsed seconds."""
        async with self._lock:
            now = datetime.now(timezone.utc)
            if not self._ducked or self._active_announcement is None:
                return None
            if self._duck_until is not None and now >= self._duck_until:
                self._ducked = False
                self._duck_until = None
                self._active_announcement = None
                self._engine.set_volume(self._volume)
                return None
            started_raw = self._active_announcement.get("started_at")
            try:
                started = datetime.fromisoformat(str(started_raw).replace("Z", "+00:00")) if started_raw else now
            except ValueError:
                started = now
            elapsed = max(0.0, (now - started).total_seconds())
            remaining = max(0.0, (self._duck_until - now).total_seconds()) if self._duck_until else 0.0
            return {
                **self._active_announcement,
                "duck_volume": self._effective_engine_volume_unlocked(),
                "elapsed_seconds": round(elapsed, 1),
                "remaining_seconds": round(remaining, 1),
            }

    async def export_snapshot(self) -> dict:
        """Export a JSON-serializable snapshot of live queue and playback state for restart recovery."""
        async with self._lock:
            return {
                "current_song_id": self._current.id if self._current else None,
                "queue_song_ids": [item.id for item in self._queue],
                "history_song_ids": [item.id for item in list(self._history)[-50:]],
                "status": self._status,
                "position_seconds": round(self._current_position_unlocked(), 2),
                "volume": self._volume,
                "crossfade_seconds": self._crossfade_seconds,
                "playback_revision": self._playback_revision,
            }

    async def restore_snapshot(
        self,
        *,
        current_song: Song | SongSnapshot | None,
        queue_songs: Iterable[Song | SongSnapshot],
        history_songs: Iterable[Song | SongSnapshot] = (),
        status: str = "stopped",
        position_seconds: float = 0.0,
        volume: int | None = None,
        crossfade_seconds: float | None = None,
        playback_revision: int = 0,
        resume_playing: bool = False,
    ) -> dict:
        """Restore queue, active track, position, history, and audio settings after a process restart."""
        current_snap = SongSnapshot.from_song(current_song)
        exclude = {current_snap.id} if current_snap is not None else None
        queue_snaps = _deduplicate_preserve_order(
            (s for s in (SongSnapshot.from_song(item) for item in queue_songs) if s),
            exclude_ids=exclude,
        )
        history_snaps = [s for s in (SongSnapshot.from_song(item) for item in history_songs) if s][-50:]

        async with self._lock:
            self._news_broadcasting_until = None
            self._active_news_started_at = None
            self._active_news_payload = None
            self._crossfade_until = None
            self._crossfading_from_id = None
            self._ducked = False
            self._duck_until = None
            self._active_announcement = None
            self._pending_news_schedules.clear()
            self._pending_ad_breaks.clear()
            self._clear_active_ad_unlocked()

            self._current = current_snap
            self._queue = deque(queue_snaps)
            self._history = deque(history_snaps, maxlen=50)

            if volume is not None:
                self._volume = max(0, min(100, int(volume)))
            if crossfade_seconds is not None:
                val = float(crossfade_seconds)
                self._crossfade_seconds = 0.0 if val <= 0 else max(2.0, min(3.0, val))

            self._playback_revision = max(self._playback_revision, int(playback_revision or 0))
            self._engine.set_volume(self._effective_engine_volume_unlocked())

            pos = max(0.0, float(position_seconds or 0.0))
            if self._current is not None and self._current.duration_seconds > 0:
                pos = min(pos, self._current.duration_seconds)

            if self._current is None:
                self._status = "stopped"
                self._position_seconds = 0.0
                self._started_at = None
            elif status == "playing" and resume_playing:
                self._status = "playing"
                self._position_seconds = pos
                self._started_at = datetime.now(timezone.utc)
                self._engine.play(self._current.file_path)
            elif status in ("playing", "paused"):
                self._status = "paused"
                self._position_seconds = pos
                self._started_at = None
            else:
                self._status = "stopped"
                self._position_seconds = 0.0
                self._started_at = None

        return await self.state()

    async def state(self) -> dict:
        """Return a snapshot suitable for serialization."""
        async with self._lock:
            now = datetime.now(timezone.utc)
            if self._news_broadcasting_until is not None and now >= self._news_broadcasting_until:
                self._news_broadcasting_until = None
                self._active_news_started_at = None
                self._active_news_payload = None
            if self._crossfade_until is not None and now >= self._crossfade_until:
                self._crossfade_until = None
                self._crossfading_from_id = None
            if self._duck_until is not None and now >= self._duck_until:
                self._ducked = False
                self._duck_until = None
                self._active_announcement = None
                self._engine.set_volume(self._volume)
            return {
                "status": self._status,
                "volume": self._volume,
                "crossfade_seconds": self._crossfade_seconds,
                "crossfade_active": self._crossfade_until is not None and now < self._crossfade_until,
                "ducked": self._ducked,
                "duck_volume": self._effective_engine_volume_unlocked() if self._ducked else None,
                "current_song": self._current,
                "current_position_seconds": round(self._current_position_unlocked(), 1),
                "playback_revision": self._playback_revision,
                "news_broadcasting": self._news_broadcasting_until is not None,
                "ad_broadcasting": self._active_ad is not None,
                "pending_ad_break": bool(self._pending_ad_breaks),
                "current_ad": self._serialize_active_ad_unlocked(now),
                "queue": list(self._queue),
                "updated_at": now,
            }

    def _effective_engine_volume_unlocked(self) -> int:
        """Compute current engine volume keeping user master volume intact while ducking (default 15%, range 15-30%)."""
        if not self._ducked:
            return self._volume
        if self._volume <= 0:
            return 0
        if self._volume >= self._duck_target_percent:
            return min(self._volume, self._duck_target_percent)
        return max(1, round(self._volume * (self._duck_target_percent / 100.0)))

    def _start_track_unlocked(
        self,
        target: SongSnapshot,
        now: datetime,
        *,
        started_at: datetime | None = None,
    ) -> None:
        """Start or crossfade cleanly into target while clearing any active news window."""
        self._news_broadcasting_until = None
        self._active_news_started_at = None
        self._active_news_payload = None
        self._clear_active_ad_unlocked()
        should_crossfade = (
            self._status == "playing"
            and self._current is not None
            and self._current.id != target.id
            and self._crossfade_seconds > 0
        )
        if should_crossfade and self._current is not None:
            crossfade_fn = getattr(self._engine, "crossfade", None)
            if callable(crossfade_fn):
                crossfade_fn(self._current.file_path, target.file_path, self._crossfade_seconds)
            else:
                self._engine.play(target.file_path)
            self._crossfading_from_id = self._current.id
            self._crossfade_until = now + timedelta(seconds=self._crossfade_seconds)
        else:
            self._crossfading_from_id = None
            self._crossfade_until = None
            self._engine.play(target.file_path)
        self._current, self._status = target, "playing"
        self._position_seconds = 0.0
        self._started_at = started_at or now
        self._playback_revision += 1

    def _current_position_unlocked(self) -> float:
        """Calculate elapsed position without waiting on the audio backend."""
        if self._status == "playing" and self._started_at:
            return self._position_seconds + (datetime.now(timezone.utc) - self._started_at).total_seconds()
        return self._position_seconds

    def _skip_unlocked(self) -> None:
        if self._current:
            self._history.append(self._current)
        if not self._queue:
            self._news_broadcasting_until = None
            self._active_news_started_at = None
            self._active_news_payload = None
            self._crossfade_until = None
            self._crossfading_from_id = None
            self._engine.stop()
            self._current, self._status = None, "stopped"
            return
        target = self._queue.popleft()
        self._start_track_unlocked(target, datetime.now(timezone.utc))


def create_audio_engine() -> AudioEngine:
    """Select a configured execution adapter without exposing it to agents."""
    from core.config import settings
    if settings.audio_engine.lower() == "vlc":
        return VlcAudioEngine(settings.vlc_output)
    if settings.audio_engine.lower() == "liquidsoap":
        return LiquidsoapAudioEngine(settings.liquidsoap_host, settings.liquidsoap_port, settings.liquidsoap_media_prefix)
    return NullAudioEngine()


playback_controller = PlaybackController(create_audio_engine())

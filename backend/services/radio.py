"""Station application service coordinating repositories and playback."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import logging
from sqlalchemy.ext.asyncio import AsyncSession

from models.entities import AIMemory, AuditLog, PlaybackHistory, Playlist, Schedule, Song, StationMode
from playback.controller import playback_controller
from repositories.ai import AIRepository
from repositories.radio import RadioRepository
from schemas.radio import (
    EngagementKind,
    EngagementStateOut,
    PlaybackState,
    PlaylistCreate,
    ReactionToggleOut,
    RecommendedSongOut,
    ScheduleCreate,
    SongCreate,
    SongEngagementStats,
    SongOut,
)
from websocket.manager import manager

logger = logging.getLogger(__name__)
_NEWS_WATCHERS: dict[int, asyncio.Task[None]] = {}
PLAYBACK_STATE_NAMESPACE = "playback"
PLAYBACK_STATE_KEY = "live_state"


class RadioService:
    """Implement station behaviors independently of HTTP transport."""

    def __init__(self, session: AsyncSession) -> None:
        """Create a service scoped to a database unit of work."""
        self.session = session
        self.repository = RadioRepository(session)

    async def state(self) -> PlaybackState:
        """Combine controller state, engagement counts, and station mode, advancing elapsed tracks automatically."""
        pending_news_id, advanced = await playback_controller.advance_if_elapsed()
        if pending_news_id is not None:
            await self.broadcast_pending_news(pending_news_id, actor="scheduler_news")
        elif advanced:
            st_now = await playback_controller.state()
            if st_now.get("ad_broadcasting") and st_now.get("current_ad"):
                from scheduler.service import schedule_ad_resume
                cur_ad = st_now["current_ad"]
                schedule_ad_resume(max(5.0, float(cur_ad.get("duration_seconds") or 20.0) + 4.0), int(cur_ad["break_revision"]))
                await self.persist_playback_state()
            else:
                current = st_now["current_song"]
                self.session.add(PlaybackHistory(song_id=current.id if current else None, action="auto_advance", performed_by="station_clock"))
                await self.session.commit()
                await self.persist_playback_state()
        controller_state = await playback_controller.state()
        system = await self.repository.get_state()

        track_ids: list[int] = []
        if controller_state["current_song"] is not None:
            track_ids.append(int(controller_state["current_song"].id))
        track_ids.extend(int(song.id) for song in controller_state["queue"])

        engagement_map: dict[int, SongEngagementStats] = {}
        if track_ids:
            raw_counts, _ = await self.repository.get_engagement_map(track_ids)
            for sid, stats in raw_counts.items():
                engagement_map[sid] = SongEngagementStats(**stats)

        return PlaybackState(mode=system.mode.value, engagement=engagement_map, **controller_state)

    async def persist_playback_state(self) -> None:
        """Persist the live queue, current track, position, and settings to durable storage."""
        try:
            snapshot = await playback_controller.export_snapshot()
            await AIRepository(self.session).upsert_memory(
                PLAYBACK_STATE_NAMESPACE,
                PLAYBACK_STATE_KEY,
                snapshot,
            )
        except Exception as exc:
            logger.warning("Could not persist live playback state: %s", exc)

    async def restore_playback_state(self) -> bool:
        """Restore the last persisted live queue and playback state after a restart."""
        from sqlalchemy import select

        try:
            row = await self.session.scalar(
                select(AIMemory).where(
                    AIMemory.namespace == PLAYBACK_STATE_NAMESPACE,
                    AIMemory.memory_key == PLAYBACK_STATE_KEY,
                )
            )
            if not row or not isinstance(row.value_json, dict):
                return False
            data = row.value_json
            songs = await self.repository.list_songs()
            song_by_id = {song.id: song for song in songs}

            current_id = data.get("current_song_id")
            current_song = song_by_id.get(int(current_id)) if isinstance(current_id, int) else None

            raw_queue = data.get("queue_song_ids") or []
            queue_songs = [song_by_id[int(sid)] for sid in raw_queue if isinstance(sid, int) and int(sid) in song_by_id]

            raw_history = data.get("history_song_ids") or []
            history_songs = [song_by_id[int(sid)] for sid in raw_history if isinstance(sid, int) and int(sid) in song_by_id]

            system = await self.repository.get_state()
            saved_status = str(data.get("status") or "stopped").lower()
            saved_position = float(data.get("position_seconds") or 0.0)
            saved_crossfade = data.get("crossfade_seconds")
            saved_revision = int(data.get("playback_revision") or 0)

            await playback_controller.restore_snapshot(
                current_song=current_song,
                queue_songs=queue_songs,
                history_songs=history_songs,
                status=saved_status,
                position_seconds=saved_position,
                volume=system.volume,
                crossfade_seconds=float(saved_crossfade) if isinstance(saved_crossfade, (int, float)) else None,
                playback_revision=saved_revision,
                resume_playing=(system.mode == StationMode.AUTOPILOT),
            )
            logger.info(
                "Restored live playback state: status=%s current_song_id=%s queued=%d",
                saved_status,
                current_song.id if current_song else None,
                len(queue_songs),
            )
            return True
        except Exception as exc:
            logger.warning("Could not restore live playback state: %s", exc)
            return False

    async def emit_state(self) -> PlaybackState:
        """Broadcast the latest state after a successful station change and persist queue snapshot."""
        state = await self.state()
        await self.persist_playback_state()
        await manager.broadcast(state.model_dump(mode="json"))
        return state

    async def log(self, category: str, message: str, actor: str = "system", details: dict | None = None) -> None:
        """Write an audit record without making station actions fail on logging."""
        self.session.add(AuditLog(category=category, message=message, actor=actor, details=details or {}))
        await self.session.commit()
        logger.info(message, extra={"category": category, "actor": actor})

    async def add_song(self, payload: SongCreate, file_path: str) -> Song:
        """Register an uploaded sound asset."""
        return await self.repository.add_song(Song(**payload.model_dump(), file_path=file_path))

    async def create_playlist(self, payload: PlaylistCreate) -> Playlist:
        """Create a named playlist."""
        return await self.repository.add_playlist(Playlist(**payload.model_dump()))

    async def enqueue_song(self, song_id: int, actor: str, *, front: bool = False) -> PlaybackState:
        """Place a library asset in the broadcast queue without creating duplicates."""
        song = await self._require_song(song_id)
        outcome = await playback_controller.queue(song, front=front, allow_duplicate=False)
        if outcome == "promoted":
            await self.log("playback", f"Moved {song.title} to top of live queue", actor, {"song_id": song.id, "front": front, "promoted": True})
        elif outcome == "already_queued":
            await self.log("playback", f"{song.title} is already in live queue", actor, {"song_id": song.id, "front": front, "duplicate_skipped": True})
        else:
            detail = "top of live queue" if front else "live queue"
            await self.log("playback", f"Queued {song.title} ({detail})", actor, {"song_id": song.id, "front": front})
        return await self.emit_state()

    async def enqueue_songs_unique(
        self,
        song_ids: Iterable[int],
        actor: str,
        *,
        exclude_current: bool = True,
        max_total: int | None = None,
    ) -> list[int]:
        """Resolve and atomically enqueue unique songs without duplicates or race interleaving."""
        ordered_unique_ids = list(dict.fromkeys(int(sid) for sid in song_ids if isinstance(sid, int) and sid > 0))
        if not ordered_unique_ids:
            return []
        all_songs = await self.repository.list_songs()
        song_map = {song.id: song for song in all_songs}
        candidates = [song_map[sid] for sid in ordered_unique_ids if sid in song_map]
        if not candidates:
            return []
        accepted = await playback_controller.queue_unique_many(
            candidates,
            exclude_current=exclude_current,
            max_total=max_total,
        )
        if accepted:
            await self.log(
                "playback",
                f"Queued {len(accepted)} unique track(s)",
                actor,
                {"song_ids": [item.id for item in accepted]},
            )
            await self.emit_state()
        return [item.id for item in accepted]

    async def clear_queue(self, actor: str) -> PlaybackState:
        """Clear all pending assets from the broadcast queue."""
        count = await playback_controller.clear_queue()
        await self.log("playback", f"Cleared live queue ({count} items)", actor, {"cleared_count": count})
        return await self.emit_state()

    async def move_queue_item(
        self,
        from_index: int,
        to_index: int,
        actor: str,
        *,
        song_id: int | None = None,
    ) -> PlaybackState:
        """Move one live queue item to a new position and broadcast the updated queue."""
        moved = await playback_controller.move_queue_item(from_index, to_index, song_id=song_id)
        if from_index != to_index:
            await self.log(
                "playback",
                f"Moved {moved.title} from position {from_index + 1} to {to_index + 1}",
                actor,
                {"song_id": moved.id, "from_index": from_index, "to_index": to_index},
            )
        return await self.emit_state()

    async def remove_queue_item(self, index: int, actor: str, *, song_id: int | None = None) -> PlaybackState:
        """Remove a single item from the live queue and broadcast the updated queue."""
        removed = await playback_controller.remove_queue_item(index, song_id=song_id)
        await self.log(
            "playback",
            f"Removed {removed.title} from queue position {index + 1}",
            actor,
            {"song_id": removed.id, "index": index},
        )
        return await self.emit_state()

    async def toggle_reaction(
        self,
        user_id: int,
        actor: str,
        song_id: int,
        kind: EngagementKind,
    ) -> ReactionToggleOut:
        """Toggle a listener Like/Fire reaction or queue Upvote, boosting Autopilot rotation."""
        song = await self._require_song(song_id)
        active = await self.repository.toggle_song_engagement(user_id, song.id, kind)

        system = await self.repository.get_state()
        if kind == "upvote" and active and system.mode == StationMode.AUTOPILOT:
            controller_state = await playback_controller.state()
            queue_ids = [int(item.id) for item in controller_state["queue"]]
            if song.id in queue_ids and len(queue_ids) > 1:
                raw_counts, _ = await self.repository.get_engagement_map(queue_ids)
                upvote_map = {sid: int(vals["upvotes"]) for sid, vals in raw_counts.items()}
                await playback_controller.prioritize_by_upvotes(upvote_map)

        await self.log(
            "engagement",
            f"{'Added' if active else 'Removed'} {kind} for {song.title}",
            actor,
            {"song_id": song.id, "kind": kind, "active": active},
        )
        state = await self.emit_state()

        raw_counts, user_map = await self.repository.get_engagement_map([song.id], user_id=user_id)
        raw_stats = raw_counts.get(song.id, {"likes": 0, "fires": 0, "upvotes": 0, "score": 0.0})
        return ReactionToggleOut(
            song_id=song.id,
            kind=kind,
            active=active,
            stats=SongEngagementStats(**raw_stats),
            user_reactions=[k for k in user_map.get(song.id, []) if k in {"like", "fire", "upvote"}],  # type: ignore[misc]
            station=state,
        )

    async def sort_queue_by_upvotes(self, actor: str) -> PlaybackState:
        """Reorder upcoming queued tracks descending by listener upvotes."""
        controller_state = await playback_controller.state()
        queue_ids = [int(item.id) for item in controller_state["queue"]]
        if len(queue_ids) > 1:
            raw_counts, _ = await self.repository.get_engagement_map(queue_ids)
            upvote_map = {sid: int(vals["upvotes"]) for sid, vals in raw_counts.items()}
            changed = await playback_controller.prioritize_by_upvotes(upvote_map)
            if changed:
                await self.log("playback", "Sorted live queue by listener upvotes", actor, {"upvotes": upvote_map})
        return await self.emit_state()

    async def get_engagement_state(self, user_id: int | None = None, limit: int = 8) -> EngagementStateOut:
        """Return song engagement totals, active reactions for this user, and ranked tracks."""
        raw_counts, user_map = await self.repository.get_engagement_map(user_id=user_id)
        counts = {sid: SongEngagementStats(**vals) for sid, vals in raw_counts.items()}
        ranked = await self.repository.list_recommended_songs(limit=limit)
        recommendations = [
            RecommendedSongOut(
                song=SongOut.model_validate(song, from_attributes=True),
                likes=int(stats["likes"]),
                fires=int(stats["fires"]),
                upvotes=int(stats["upvotes"]),
                score=float(stats["score"]),
            )
            for song, stats in ranked
        ]
        scoped_reactions: dict[int, list[EngagementKind]] = {
            sid: [k for k in kinds if k in {"like", "fire", "upvote"}]  # type: ignore[misc]
            for sid, kinds in user_map.items()
        }
        return EngagementStateOut(
            counts=counts,
            user_reactions=scoped_reactions,
            recommendations=recommendations,
        )

    async def play(self, song_id: int | None, actor: str) -> PlaybackState:
        """Execute playback via the controller, never via an AI workflow."""
        song = await self._require_song(song_id) if song_id is not None else None
        await playback_controller.play(song)
        current = (await playback_controller.state())["current_song"]
        self.session.add(PlaybackHistory(song_id=current.id if current else None, action="play", performed_by=actor))
        await self.session.commit()
        await self.log("playback", "Playback started", actor)
        return await self.emit_state()

    async def command(self, command: str, actor: str) -> PlaybackState:
        """Execute a safe named playback command."""
        if command == "skip":
            pending_news_id, _ = await playback_controller.advance_or_trigger_pending_news(None)
            current = (await playback_controller.state())["current_song"]
            self.session.add(PlaybackHistory(song_id=current.id if current else None, action=command, performed_by=actor))
            await self.session.commit()
            if pending_news_id is not None:
                await self.broadcast_pending_news(pending_news_id, actor="scheduler_news")
            else:
                await self.log("playback", "Playback skip", actor)
            return await self.emit_state()

        actions = {"pause": playback_controller.pause, "resume": playback_controller.resume, "stop": playback_controller.stop, "previous": playback_controller.previous}
        if command not in actions:
            raise ValueError("Unsupported playback command")
        await actions[command]()
        current = (await playback_controller.state())["current_song"] if command == "previous" else None
        self.session.add(PlaybackHistory(song_id=current.id if current else None, action=command, performed_by=actor))
        await self.session.commit()
        await self.log("playback", f"Playback {command}", actor)
        return await self.emit_state()

    async def track_ended(self, playback_revision: int, actor: str) -> PlaybackState:
        """Advance after track ends: broadcast any pending news first, otherwise start next queued track."""
        pending_news_id, handled = await playback_controller.advance_or_trigger_pending_news(playback_revision)
        if handled:
            current = (await playback_controller.state())["current_song"] if pending_news_id is None else None
            self.session.add(PlaybackHistory(song_id=current.id if current else None, action="ended", performed_by=actor))
            await self.session.commit()
            if pending_news_id is not None:
                await self.broadcast_pending_news(pending_news_id, actor="scheduler_news")
            else:
                await self.log("playback", "Playback advanced after track ended", actor, {"playback_revision": playback_revision})
        return await self.emit_state()

    async def set_volume(self, volume: int, actor: str) -> PlaybackState:
        """Change playback and persistent station volume."""
        await playback_controller.set_volume(volume)
        state = await self.repository.get_state()
        state.volume = volume
        await self.session.commit()
        await self.log("playback", f"Volume changed to {volume}", actor)
        return await self.emit_state()

    async def set_crossfade(self, seconds: float, actor: str) -> PlaybackState:
        """Configure track-to-track crossfade duration (0 disables, else 2.0-3.0s)."""
        applied = await playback_controller.set_crossfade(seconds)
        await self.log("playback", f"Crossfade set to {applied:.1f}s", actor, {"crossfade_seconds": applied})
        return await self.emit_state()

    async def set_music_ducking(
        self,
        enabled: bool,
        *,
        duck_percent: int = 15,
        duration_seconds: float | None = None,
        actor: str = "nova_voice",
    ) -> PlaybackState:
        """Reduce background music volume (default 15%, range 15-30%) during short NOVA voiceovers without stopping music."""
        await playback_controller.set_ducking(
            enabled,
            duck_percent=duck_percent,
            duration_seconds=duration_seconds,
        )
        await self.log(
            "playback",
            f"Music ducked to {duck_percent}%" if enabled else "Music volume restored from ducking",
            actor,
            {"ducked": enabled, "duck_percent": duck_percent},
        )
        return await self.emit_state()

    async def start_announcement(
        self,
        text: str,
        *,
        kind: str = "announcement",
        duration_seconds: int | None = None,
        duck_percent: int = 15,
        actor: str = "nova_rj",
    ) -> dict[str, object]:
        """Deliver a short RJ intro, weather update, or time announcement while ducking music (default 15%, range 15-30%)."""
        from scheduler.service import schedule_announcement_unduck
        import uuid

        clean_text = text.strip()
        if not clean_text:
            raise ValueError("Announcement text cannot be empty")
        clamped_duck = max(15, min(30, int(duck_percent)))
        if duration_seconds is None:
            effective_duration = max(5, min(45, int(round(len(clean_text) / 11.5)) + 3))
        else:
            effective_duration = max(3, min(90, int(duration_seconds)))

        payload = {
            "announcement_id": uuid.uuid4().hex[:12],
            "kind": kind,
            "text": clean_text,
            "duration_seconds": effective_duration,
            "duck_percent": clamped_duck,
        }
        await playback_controller.set_ducking(
            True,
            duck_percent=clamped_duck,
            duration_seconds=float(effective_duration),
            announcement=payload,
        )
        schedule_announcement_unduck(float(effective_duration))
        await self.log(
            "announcement",
            f"NOVA delivering {kind} over music ducked to {clamped_duck}%",
            actor,
            payload,
        )
        await self.emit_state()
        return payload

    async def complete_announcement(
        self,
        actor: str = "nova_voice",
    ) -> PlaybackState:
        """Restore music to normal station volume immediately once NOVA finishes the announcement."""
        from scheduler.service import cancel_announcement_unduck

        cancel_announcement_unduck()
        await playback_controller.set_ducking(False)
        await self.log("announcement", "NOVA announcement finished; music volume restored", actor)
        return await self.emit_state()

    async def set_mode(self, mode: str, actor: str) -> PlaybackState:
        """Switch control ownership and automatically resume paused playback when enabling Autopilot."""
        state = await self.repository.get_state()
        state.mode = StationMode(mode)
        await self.session.commit()
        await self.log("mode", f"Mode changed to {mode}", actor)
        if state.mode == StationMode.AUTOPILOT and not await self.is_news_broadcasting():
            current_state = await self.state()
            if current_state.status == "paused":
                await playback_controller.resume()
                self.session.add(
                    PlaybackHistory(
                        song_id=current_state.current_song.id if current_state.current_song else None,
                        action="resume",
                        performed_by=actor,
                    )
                )
                await self.session.commit()
                await self.log("playback", "Playback automatically resumed for AUTOPILOT mode", actor)
        return await self.emit_state()

    async def trigger_scheduled_ad_break(
        self,
        schedule_id: int,
        metadata: dict | None = None,
        *,
        actor: str = "scheduler_ads",
    ) -> list[dict]:
        """Plan and air a non-consecutive ad break right after the current track finishes (or immediately if idle)."""
        from sqlalchemy import select
        from models.entities import Advertisement, Notification
        from scheduler.service import schedule_ad_resume
        from tools.ad_tool import AdvertisementTool

        meta = metadata or {}
        max_spots = max(1, min(5, int(meta.get("max_spots", 2) or 2)))
        max_back_to_back = max(1, min(3, int(meta.get("max_back_to_back", 1) or 1)))
        requested_ids = {int(x) for x in (meta.get("ad_ids") or []) if isinstance(x, int)}

        rows = (await self.session.scalars(select(Advertisement).where(Advertisement.active.is_(True)).order_by(Advertisement.id.asc()))).all()
        if requested_ids:
            rows = [ad for ad in rows if ad.id in requested_ids]

        by_id = {ad.id: ad for ad in rows}
        candidates = [
            {"id": ad.id, "name": ad.name, "active": ad.active, "duration_seconds": ad.duration_seconds, "priority": 10}
            for ad in rows
        ]
        chosen = AdvertisementTool.placement(candidates, max_spots=max_spots, max_back_to_back=max_back_to_back)
        spot_payloads = [
            {
                "id": by_id[item["id"]].id,
                "name": by_id[item["id"]].name,
                "duration_seconds": by_id[item["id"]].duration_seconds,
                "file_path": by_id[item["id"]].file_path,
            }
            for item in chosen
            if item["id"] in by_id
        ]
        spot_names = [s["name"] for s in spot_payloads]

        schedule = await self.repository.get_schedule(schedule_id)
        if schedule:
            schedule.enabled = False

        if spot_payloads:
            started_now, active_ad = await playback_controller.queue_or_start_ad_break(
                spot_payloads,
                immediate=bool(meta.get("immediate", False)),
            )
            if started_now and active_ad:
                schedule_ad_resume(max(5.0, float(active_ad.get("duration_seconds") or 20.0) + 4.0), int(active_ad["break_revision"]))
                summary = f"Airing ad break #{schedule_id}: {', '.join(spot_names)}"
            else:
                summary = f"Ad break #{schedule_id} queued after current track: {', '.join(spot_names)}"
            self.session.add(Notification(severity="info", message=summary))
        else:
            summary = f"Scheduled ad break #{schedule_id} skipped: no active advertisements"
            self.session.add(Notification(severity="warning", message=summary))

        await self.session.commit()
        await self.log("ads", summary, actor, {"schedule_id": schedule_id, "spots": chosen, "max_back_to_back": max_back_to_back})
        await manager.broadcast({"type": "ads_updated", "action": "break_triggered", "schedule_id": schedule_id})
        await self.emit_state()
        return chosen

    async def start_ad_break_now(
        self,
        *,
        max_spots: int = 2,
        max_back_to_back: int = 1,
        ad_ids: list[int] | None = None,
        actor: str = "operator",
    ) -> PlaybackState:
        """Immediately air a planned non-consecutive ad break on live broadcast and resume music queue afterwards."""
        from sqlalchemy import select
        from models.entities import Advertisement
        from scheduler.service import schedule_ad_resume
        from tools.ad_tool import AdvertisementTool

        rows = (await self.session.scalars(select(Advertisement).where(Advertisement.active.is_(True)).order_by(Advertisement.id.asc()))).all()
        if ad_ids:
            wanted = set(ad_ids)
            rows = [ad for ad in rows if ad.id in wanted]
        if not rows:
            raise ValueError("No active advertisements available to air.")

        by_id = {ad.id: ad for ad in rows}
        candidates = [
            {"id": ad.id, "name": ad.name, "active": ad.active, "duration_seconds": ad.duration_seconds, "priority": 10}
            for ad in rows
        ]
        chosen = AdvertisementTool.placement(candidates, max_spots=max_spots, max_back_to_back=max_back_to_back)
        spot_payloads = [
            {
                "id": by_id[item["id"]].id,
                "name": by_id[item["id"]].name,
                "duration_seconds": by_id[item["id"]].duration_seconds,
                "file_path": by_id[item["id"]].file_path,
            }
            for item in chosen
            if item["id"] in by_id
        ]
        started_now, active_ad = await playback_controller.queue_or_start_ad_break(spot_payloads, immediate=True)
        if not started_now or not active_ad:
            raise ValueError("Could not start ad break.")
        schedule_ad_resume(max(5.0, float(active_ad.get("duration_seconds") or 20.0) + 4.0), int(active_ad["break_revision"]))
        await self.log("ads", f"Started live ad break: {', '.join(s['name'] for s in spot_payloads)}", actor, {"spots": [s["id"] for s in spot_payloads]})
        await manager.broadcast({"type": "ads_updated", "action": "break_started"})
        return await self.emit_state()

    async def complete_ad_spot(
        self,
        break_revision: int | None = None,
        *,
        actor: str = "ad_player",
    ) -> PlaybackState:
        """Advance to the next ad spot in the active break, or resume the music queue with zero dead air."""
        from scheduler.service import cancel_ad_resume, schedule_ad_resume

        next_ad, finished = await playback_controller.complete_ad_spot(break_revision=break_revision)
        if next_ad is not None:
            schedule_ad_resume(max(5.0, float(next_ad.get("duration_seconds") or 20.0) + 4.0), int(next_ad["break_revision"]))
            await self.log("ads", f"Airing next ad spot: {next_ad['name']}", actor, {"ad_id": next_ad["id"]})
        elif finished:
            cancel_ad_resume()
            await self.log("ads", "Ad break finished; resumed music queue", actor)
        return await self.emit_state()

    async def schedule(self, payload: ScheduleCreate) -> Schedule:
        """Persist a schedule; scheduler registration is handled by caller."""
        data = payload.model_dump()
        station_tz = ZoneInfo("Asia/Kolkata")
        run_at: datetime = data["run_at"]
        if run_at.tzinfo is None:
            data["run_at"] = run_at.replace(tzinfo=station_tz).astimezone(timezone.utc)
        else:
            data["run_at"] = run_at.astimezone(timezone.utc)
        return await self.repository.add_schedule(Schedule(**data))

    async def run_playlist(self, playlist_id: int, actor: str = "scheduler", interrupt_current: bool = False) -> PlaybackState:
        """Queue a playlist or play it immediately while preserving the prior queue."""
        playlist = await self.repository.get_playlist(playlist_id)
        if not playlist or not playlist.items:
            raise ValueError("Playlist is unavailable or empty")
        songs = [item.song for item in playlist.items]
        if interrupt_current:
            await playback_controller.interrupt_with_playlist(songs)
        else:
            await playback_controller.queue_unique_many(songs)
        state = await playback_controller.state()
        if not interrupt_current and state["status"] == "stopped":
            await playback_controller.play()
        action = "Interrupted with" if interrupt_current else "Started"
        await self.log("scheduler", f"{action} playlist {playlist.name}", actor, {"playlist_id": playlist.id, "interrupt_current": interrupt_current})
        return await self.emit_state()

    async def run_scheduled_playlist(self, schedule_id: int | None, playlist_id: int, actor: str = "scheduler") -> PlaybackState:
        """Play a scheduled playlist after any currently playing track finishes."""
        schedule = await self.repository.get_schedule(schedule_id) if schedule_id is not None else None
        if schedule is not None and not schedule.enabled:
            return await self.state()

        playlist = await self.repository.get_playlist(playlist_id)
        if not playlist or not playlist.items:
            if schedule is not None:
                schedule.enabled = False
                await self.session.commit()
            raise ValueError("Playlist is unavailable or empty")

        songs = [item.song for item in playlist.items]
        started_now = await playback_controller.enqueue_scheduled_playlist(songs)
        if schedule is not None:
            schedule.enabled = False
            await self.session.commit()

        msg = (
            f"Started scheduled playlist {playlist.name}"
            if started_now
            else f"Queued scheduled playlist {playlist.name} after current track"
        )
        await self.log("scheduler", msg, actor, {"schedule_id": schedule_id, "playlist_id": playlist.id, "started_immediately": started_now})
        return await self.emit_state()

    async def is_news_broadcasting(self) -> bool:
        """Return whether a scheduled spoken news bulletin is currently airing."""
        return await playback_controller.is_news_broadcasting()

    @staticmethod
    async def _ensure_hindi_news_meta(meta: dict, duration: int) -> dict:
        """Ensure scheduled news bullets exist and are formatted in simple Hindi."""
        from tools.news_tool import NewsTool

        updated = dict(meta)
        raw_bullets = [str(b).strip() for b in (updated.get("bullets") or []) if str(b).strip()]
        if not raw_bullets:
            mix = updated.get("mix", ["headlines", "weather", "station"])
            updated.update(await NewsTool.automatic_bulletin(duration, mix if isinstance(mix, list) else None))
            return updated
        if updated.get("language") != "hi":
            hindi_bullets = await NewsTool.to_simple_hindi_bullets(raw_bullets)
            updated["bullets"] = hindi_bullets
            updated["script"] = "\n".join(f"{idx}. {b}" for idx, b in enumerate(hindi_bullets, start=1))
            updated["language"] = "hi"
        return updated

    async def trigger_scheduled_news(
        self,
        schedule_id: int,
        metadata: dict | None = None,
        actor: str = "scheduler_news",
    ) -> bool:
        """Prepare a scheduled news bulletin; defer airing until active track completes if playing.

        Returns True if aired immediately, False if deferred behind an active track (or already aired).
        """
        schedule = await self.repository.get_schedule(schedule_id)
        if schedule is not None and (schedule.metadata_json or {}).get("broadcast_at"):
            return False

        merged_meta = {**((schedule.metadata_json or {}) if schedule else {}), **(metadata or {})}
        duration = max(30, min(120, int(merged_meta.get("duration_seconds", 60))))
        merged_meta = await self._ensure_hindi_news_meta(merged_meta, duration)

        if schedule is not None:
            schedule.metadata_json = merged_meta
            await self.session.commit()

        deferred, expected_rev, total_dur, remaining = await playback_controller.queue_pending_news_if_playing(schedule_id)
        if deferred:
            state = await self.state()
            track_name = state.current_song.title if state.current_song else "active track"
            await self.log(
                "news",
                f"Scheduled news queued until '{track_name}' finishes",
                actor,
                {"schedule_id": schedule_id, "playback_revision": expected_rev},
            )
            if total_dur > 0:
                existing_watcher = _NEWS_WATCHERS.pop(schedule_id, None)
                if existing_watcher and not existing_watcher.done():
                    existing_watcher.cancel()
                _NEWS_WATCHERS[schedule_id] = asyncio.create_task(
                    self._watch_track_end_for_news(schedule_id, expected_rev, remaining + 2.5)
                )
            await self.emit_state()
            return False

        await self._activate_news_broadcast(schedule, merged_meta, duration, actor)
        await self.emit_state()
        return True

    async def broadcast_pending_news(self, schedule_id: int, actor: str = "scheduler_news") -> None:
        """Air a previously deferred news bulletin immediately upon current track completion."""
        watcher = _NEWS_WATCHERS.pop(schedule_id, None)
        if watcher and not watcher.done():
            watcher.cancel()

        schedule = await self.repository.get_schedule(schedule_id)
        if schedule is not None and (schedule.metadata_json or {}).get("broadcast_at"):
            return

        meta = dict(schedule.metadata_json or {}) if schedule else {}
        duration = max(30, min(120, int(meta.get("duration_seconds", 60))))
        meta = await self._ensure_hindi_news_meta(meta, duration)

        await self._activate_news_broadcast(schedule, meta, duration, actor)

    @staticmethod
    def _estimate_news_speech_seconds(bullets: list[str], max_duration: int) -> int:
        """Bound server news timeout to actual spoken bulletin length so no 60s dead air occurs."""
        total_chars = sum(len(str(b).strip()) for b in bullets if str(b).strip())
        # Spoken TTS averages ~11.5 chars/sec; add 2s margin while honoring configured cap
        estimated = max(12, int(round(total_chars / 11.5)) + 2)
        return max(12, min(int(max_duration), estimated))

    async def start_live_news_broadcast(
        self,
        bullets: list[str],
        duration: int,
        actor: str = "nova_news",
    ) -> dict[str, object]:
        """Pause active music cleanly and publish an on-air bulletin synced across all dashboards."""
        from scheduler.service import schedule_news_resume

        clean_bullets = [str(b).strip() for b in bullets if str(b).strip()]
        capped_duration = max(12, min(120, int(duration)))
        effective_duration = self._estimate_news_speech_seconds(clean_bullets, capped_duration)
        state = await self.state()
        if state.status == "playing":
            await playback_controller.pause()
            self.session.add(PlaybackHistory(action="pause", performed_by=actor))
            await self.session.commit()

        broadcast_iso = datetime.now(timezone.utc).isoformat()
        payload = {
            "schedule_id": 0,
            "broadcast_at": broadcast_iso,
            "duration_seconds": effective_duration,
            "bullets": clean_bullets,
        }
        await playback_controller.set_news_broadcasting(effective_duration, payload)
        schedule_news_resume(effective_duration, schedule_id=None)
        await self.log(
            "news",
            f"Live news bulletin broadcasting ({effective_duration}s max window)",
            actor,
            {"duration_seconds": effective_duration, "bullet_count": len(clean_bullets)},
        )
        await self.emit_state()
        return payload

    async def _activate_news_broadcast(
        self,
        schedule: Schedule | None,
        metadata: dict,
        duration: int,
        actor: str,
    ) -> None:
        """Mark news active on air and schedule bounded fallback resumption matched to speech length."""
        from scheduler.service import schedule_news_resume

        broadcast_iso = datetime.now(timezone.utc).isoformat()
        clean_bullets = [str(b).strip() for b in (metadata.get("bullets") or []) if str(b).strip()]
        effective_duration = self._estimate_news_speech_seconds(clean_bullets, max(12, min(120, int(duration))))
        sched_id = schedule.id if schedule else 0
        if schedule is not None:
            meta = dict(metadata)
            meta.pop("completed_at", None)
            schedule.metadata_json = {
                **meta,
                "duration_seconds": effective_duration,
                "broadcast_at": broadcast_iso,
            }
            schedule.enabled = False
            await self.session.commit()

        await playback_controller.set_news_broadcasting(
            effective_duration,
            {
                "schedule_id": sched_id,
                "broadcast_at": broadcast_iso,
                "duration_seconds": effective_duration,
                "bullets": clean_bullets,
            },
        )
        schedule_news_resume(effective_duration, schedule_id=schedule.id if schedule else None)
        await self.log(
            "news",
            f"Scheduled news bulletin broadcasting ({effective_duration}s max window)",
            actor,
            {"schedule_id": schedule.id if schedule else None, "duration_seconds": effective_duration},
        )

    async def complete_news_broadcast(self, schedule_id: int | None = None, actor: str = "nova_voice") -> PlaybackState:
        """End the active news window immediately once NOVA finishes reading, then play next track."""
        from scheduler.service import cancel_news_resume

        cancel_news_resume()
        await playback_controller.clear_news_broadcasting()

        if schedule_id is not None and schedule_id > 0:
            schedule = await self.repository.get_schedule(schedule_id)
            if schedule is not None:
                meta = dict(schedule.metadata_json or {})
                if not meta.get("completed_at"):
                    meta["completed_at"] = datetime.now(timezone.utc).isoformat()
                    schedule.metadata_json = meta
                    schedule.enabled = False
                    await self.session.commit()

        state = await self.state()
        if state.status == "paused":
            await playback_controller.resume()
            self.session.add(PlaybackHistory(action="resume", performed_by=actor))
            await self.session.commit()
            await self.log("news", "News bulletin finished; playback resumed", actor, {"schedule_id": schedule_id})
        elif state.status != "playing":
            if not state.queue and state.mode == "AUTOPILOT":
                from autopilot.runtime import autopilot_runtime
                await autopilot_runtime.refill_songs_for_service(self)
                state = await self.state()
            if state.queue:
                await playback_controller.play(None)
                current = (await playback_controller.state())["current_song"]
                self.session.add(PlaybackHistory(song_id=current.id if current else None, action="play", performed_by=actor))
                await self.session.commit()
                await self.log("news", "News bulletin finished; next track started", actor, {"schedule_id": schedule_id})
            else:
                await self.log("news", "News bulletin finished", actor, {"schedule_id": schedule_id})
        else:
            await self.log("news", "News bulletin finished", actor, {"schedule_id": schedule_id})

        return await self.emit_state()

    @staticmethod
    async def _watch_track_end_for_news(schedule_id: int, expected_revision: int, wait_seconds: float) -> None:
        """Headless fallback timer: trigger deferred news if active track reaches duration without browser event."""
        try:
            await asyncio.sleep(max(1.0, wait_seconds))
            _NEWS_WATCHERS.pop(schedule_id, None)
            pending_news_id, handled = await playback_controller.advance_or_trigger_pending_news(expected_revision)
            if handled and pending_news_id is not None:
                from database.session import SessionLocal
                async with SessionLocal() as session:
                    service = RadioService(session)
                    await service.broadcast_pending_news(pending_news_id, actor="scheduler_news_fallback")
                    await service.emit_state()
        except asyncio.CancelledError:
            pass

    async def _require_song(self, song_id: int) -> Song:
        """Fetch a song or raise a transport-neutral not-found error."""
        song = await self.repository.get_song(song_id)
        if song is None:
            raise LookupError("Song not found")
        return song

"""APScheduler coordinator for scheduled broadcast events."""

import asyncio
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import logging
from typing import Any
from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)


class StationScheduler:
    """Own APScheduler lifecycle and dispatch validated station work."""

    def __init__(self) -> None:
        """Create the scheduler in paused state."""
        self._scheduler = AsyncIOScheduler(timezone="UTC")

    def start(self) -> None:
        """Start job processing once the application has initialized."""
        if not self._scheduler.running:
            self._scheduler.start()

    def shutdown(self) -> None:
        """Stop scheduler without blocking graceful application shutdown."""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def register_schedule(
        self,
        schedule_id: int,
        event_type: str,
        playlist_id: int | None,
        run_at: datetime,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Register a scheduled event (playlist or news) in APScheduler."""
        station_tz = ZoneInfo("Asia/Kolkata")
        timestamp = run_at.astimezone(timezone.utc) if run_at.tzinfo else run_at.replace(tzinfo=station_tz).astimezone(timezone.utc)
        clean_type = str(event_type).lower().strip()
        job_id = f"schedule-{schedule_id}"

        if clean_type == "playlist" and playlist_id:
            self._scheduler.add_job(
                _run_playlist,
                "date",
                run_date=timestamp,
                args=[schedule_id, playlist_id],
                id=job_id,
                replace_existing=True,
                misfire_grace_time=600,
            )
            logger.info("Registered scheduled playlist job", extra={"schedule_id": schedule_id, "playlist_id": playlist_id, "run_at": timestamp.isoformat()})
        elif clean_type == "news":
            self._scheduler.add_job(
                _run_news,
                "date",
                run_date=timestamp,
                args=[schedule_id, metadata or {}],
                id=job_id,
                replace_existing=True,
                misfire_grace_time=600,
            )
            logger.info("Registered scheduled news bulletin job", extra={"schedule_id": schedule_id, "run_at": timestamp.isoformat()})
        elif clean_type == "advertisement":
            self._scheduler.add_job(
                _run_ad_break,
                "date",
                run_date=timestamp,
                args=[schedule_id, metadata or {}],
                id=job_id,
                replace_existing=True,
                misfire_grace_time=600,
            )
            logger.info("Registered scheduled ad break job", extra={"schedule_id": schedule_id, "run_at": timestamp.isoformat()})

    def register_playlist(self, schedule_id: int, playlist_id: int, run_at: datetime) -> None:
        """Compatibility wrapper for legacy callers."""
        self.register_schedule(schedule_id, "playlist", playlist_id, run_at)

    def unregister(self, schedule_id: int) -> None:
        """Remove a job from APScheduler when deleted or cancelled."""
        job_id = f"schedule-{schedule_id}"
        try:
            if self._scheduler.get_job(job_id):
                self._scheduler.remove_job(job_id)
                logger.info("Unregistered schedule job", extra={"schedule_id": schedule_id})
        except Exception as ex:
            logger.warning("Could not unregister schedule %s: %s", schedule_id, ex)
        try:
            from playback.controller import playback_controller
            loop = asyncio.get_running_loop()
            loop.create_task(playback_controller.remove_pending_news(schedule_id))
        except RuntimeError:
            pass

    async def sync_database_schedules(self) -> int:
        """Sync and register all enabled upcoming schedules from the database."""
        from database.session import SessionLocal
        from repositories.radio import RadioRepository
        now = datetime.now(timezone.utc)
        count = 0
        async with SessionLocal() as session:
            repo = RadioRepository(session)
            schedules = await repo.list_schedules(upcoming_only=True)
            for s in schedules:
                run_at_utc = s.run_at.astimezone(timezone.utc) if s.run_at.tzinfo else s.run_at.replace(tzinfo=timezone.utc)
                if s.enabled and run_at_utc >= now:
                    self.register_schedule(s.id, s.event_type, s.playlist_id, run_at_utc, s.metadata_json)
                    count += 1
        logger.info("Synchronized %d upcoming schedule(s) from database into scheduler", count)
        return count


async def _run_playlist(schedule_id: int, playlist_id: int) -> None:
    """Execute a scheduled playlist after any currently playing track completes."""
    from database.session import SessionLocal
    from services.radio import RadioService
    async with SessionLocal() as session:
        try:
            service = RadioService(session)
            await service.run_scheduled_playlist(schedule_id, playlist_id, actor="scheduler")
            logger.info("Scheduled playlist processed", extra={"schedule_id": schedule_id, "playlist_id": playlist_id})
        except Exception:
            logger.exception("Scheduled playlist execution failed", extra={"schedule_id": schedule_id, "playlist_id": playlist_id})


async def _run_news(schedule_id: int, metadata: dict[str, Any]) -> None:
    """Prepare and broadcast a scheduled news bulletin once any active track completes."""
    from database.session import SessionLocal
    from services.radio import RadioService
    async with SessionLocal() as session:
        try:
            service = RadioService(session)
            await service.trigger_scheduled_news(schedule_id, metadata, actor="scheduler_news")
        except Exception:
            logger.exception("Scheduled news execution failed", extra={"schedule_id": schedule_id})


async def _run_ad_break(schedule_id: int, metadata: dict[str, Any]) -> None:
    """Execute a scheduled non-consecutive advertisement break via RadioService."""
    from database.session import SessionLocal
    from services.radio import RadioService
    async with SessionLocal() as session:
        try:
            service = RadioService(session)
            await service.trigger_scheduled_ad_break(schedule_id, metadata, actor="scheduler_ads")
        except Exception:
            logger.exception("Scheduled ad break execution failed", extra={"schedule_id": schedule_id})


async def _resume_after_news(duration_seconds: int, schedule_id: int | None = None) -> None:
    """Safety-net timer to resume queue playback if browser TTS completion event does not arrive."""
    global _RESUME_TASK
    try:
        await asyncio.sleep(duration_seconds)
    except asyncio.CancelledError:
        return
    _RESUME_TASK = None
    from database.session import SessionLocal
    from services.radio import RadioService
    async with SessionLocal() as session:
        await RadioService(session).complete_news_broadcast(schedule_id=schedule_id, actor="scheduler_news")


_RESUME_TASK: asyncio.Task[None] | None = None
_UNDUCK_TASK: asyncio.Task[None] | None = None
_AD_RESUME_TASK: asyncio.Task[None] | None = None


async def _advance_after_ad(duration_seconds: float, break_revision: int) -> None:
    """Safety-net timer advancing ad spots or resuming music if browser onEnded event is missed."""
    global _AD_RESUME_TASK
    try:
        await asyncio.sleep(max(2.0, float(duration_seconds)))
    except asyncio.CancelledError:
        return
    _AD_RESUME_TASK = None
    from database.session import SessionLocal
    from services.radio import RadioService
    async with SessionLocal() as session:
        await RadioService(session).complete_ad_spot(break_revision=break_revision, actor="scheduler_ad_fallback")


def schedule_ad_resume(duration_seconds: float, break_revision: int) -> None:
    """Start a bounded safety-net timer for an active on-air ad spot."""
    global _AD_RESUME_TASK
    cancel_ad_resume()
    _AD_RESUME_TASK = asyncio.create_task(_advance_after_ad(duration_seconds, break_revision))


def cancel_ad_resume() -> None:
    """Cancel the safety-net ad timer when the ad spot completes normally."""
    global _AD_RESUME_TASK
    if _AD_RESUME_TASK and not _AD_RESUME_TASK.done():
        _AD_RESUME_TASK.cancel()
    _AD_RESUME_TASK = None


def schedule_news_resume(duration_seconds: int, schedule_id: int | None = None) -> None:
    """Start a bounded safety-net timer that resumes playback after news."""
    global _RESUME_TASK
    cancel_news_resume()
    _RESUME_TASK = asyncio.create_task(_resume_after_news(duration_seconds, schedule_id=schedule_id))


def cancel_news_resume() -> None:
    """Cancel the safety-net resume timer when NOVA finishes reading the news early."""
    global _RESUME_TASK
    if _RESUME_TASK and not _RESUME_TASK.done():
        _RESUME_TASK.cancel()
    _RESUME_TASK = None


async def _unduck_after_announcement(duration_seconds: float) -> None:
    """Safety-net timer restoring normal music volume if browser announcement completion is missed."""
    global _UNDUCK_TASK
    try:
        await asyncio.sleep(max(1.0, float(duration_seconds)))
    except asyncio.CancelledError:
        return
    _UNDUCK_TASK = None
    from database.session import SessionLocal
    from services.radio import RadioService
    async with SessionLocal() as session:
        await RadioService(session).complete_announcement(actor="scheduler_duck_fallback")


def schedule_announcement_unduck(duration_seconds: float) -> None:
    """Start a bounded timer to restore music volume after a ducked NOVA announcement."""
    global _UNDUCK_TASK
    cancel_announcement_unduck()
    _UNDUCK_TASK = asyncio.create_task(_unduck_after_announcement(duration_seconds))


def cancel_announcement_unduck() -> None:
    """Cancel the safety-net announcement unduck timer when voice delivery completes."""
    global _UNDUCK_TASK
    if _UNDUCK_TASK and not _UNDUCK_TASK.done():
        _UNDUCK_TASK.cancel()
    _UNDUCK_TASK = None


station_scheduler = StationScheduler()

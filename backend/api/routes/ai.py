"""Authenticated multi-agent AI routes."""

from datetime import datetime, timedelta, timezone
import logging
import re
from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from api.deps import AdminDep, STUDIO_ROLES, SessionDep, StudioDep, UserDep
from models.entities import UserRole
from schemas.ai import AIDecisionUpdate, AIRequest, AIResponse, AIStatus, TTSRequest, TTSStatus, TTSVoiceSelect
from schemas.radio import AnnouncementRequest, PlaybackState
from services.ai import AIService
from services.radio import RadioService
from services.tts import TTSError, tts_service
from repositories.radio import RadioRepository
from tools.music_discovery_tool import MusicDiscoveryTool
from tools.youtube_tool import YouTubeTool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai", tags=["RJ AI"])


def _scoped_session_id(requested_session_id: str, user) -> str:
    """Force non-studio accounts to use their own isolated chat session."""
    if user.role in STUDIO_ROLES:
        return requested_session_id
    return f"user-{user.id}"


async def _execute(action: str, payload: AIRequest, session: SessionDep, user) -> AIResponse:
    """Route a specialist action through the shared AI service."""
    is_listener = user.role not in STUDIO_ROLES
    scoped_payload = payload.model_copy(update={"session_id": _scoped_session_id(payload.session_id, user)})
    try:
        return await AIService(session).execute(
            action,
            scoped_payload,
            user.email,
            listener_user=user if is_listener else None,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/chat", response_model=AIResponse)
async def chat(payload: AIRequest, session: SessionDep, user: UserDep) -> AIResponse:
    """Talk to RJ AI (full operator tools for studio users, request-linked chat for listeners)."""
    return await _execute("chat", payload, session, user)


@router.get("/chat/history")
async def get_chat_history(session: SessionDep, user: UserDep, session_id: str = Query(default="dashboard"), limit: int = Query(default=30, ge=1, le=100)) -> list[dict]:
    """Retrieve recent multi-turn conversation messages."""
    return await AIService(session).chat_history(session_id=_scoped_session_id(session_id, user), limit=limit)


@router.delete("/chat/history")
async def clear_chat_history(session: SessionDep, user: UserDep, session_id: str = Query(default="dashboard")) -> dict[str, int]:
    """Clear chat messages for the specified session."""
    deleted_count = await AIService(session).clear_chat(session_id=_scoped_session_id(session_id, user))
    return {"deleted": deleted_count}


@router.post("/schedule", response_model=AIResponse)
async def schedule(payload: AIRequest, session: SessionDep, user: StudioDep) -> AIResponse:
    """Request a schedule recommendation."""
    return await _execute("schedule", payload, session, user)


@router.post("/playlist", response_model=AIResponse)
async def playlist(payload: AIRequest, session: SessionDep, user: StudioDep) -> AIResponse:
    """Request a curated playlist proposal."""
    return await _execute("playlist", payload, session, user)


@router.post("/script", response_model=AIResponse)
async def script(payload: AIRequest, session: SessionDep, user: StudioDep) -> AIResponse:
    """Generate a presenter script."""
    return await _execute("script", payload, session, user)


@router.post("/news", response_model=AIResponse)
async def news(payload: AIRequest, session: SessionDep, user: StudioDep) -> AIResponse:
    """Format a verified-headline news bulletin."""
    return await _execute("news", payload, session, user)


@router.post("/ads", response_model=AIResponse)
async def ads(payload: AIRequest, session: SessionDep, user: StudioDep) -> AIResponse:
    """Request advertisement placement advice."""
    return await _execute("ads", payload, session, user)


@router.post("/analyze", response_model=AIResponse)
async def analyze(payload: AIRequest, session: SessionDep, user: StudioDep) -> AIResponse:
    """Analyze provided aggregate station metrics."""
    return await _execute("analyze", payload, session, user)


@router.get("/music/search")
async def music_search(
    session: SessionDep,
    _: StudioDep,
    q: str = Query(min_length=2, max_length=120),
    limit: int = Query(default=10, ge=1, le=25),
) -> list[dict]:
    """Search online music metadata; results never include unlicensed audio files."""
    try:
        results = await MusicDiscoveryTool().search(q, limit)
        if results:
            return results
    except Exception as error:
        logger.warning("Online music search provider error for query %r: %s", q, error)

    # Fallback to local library matching songs if online returned no results
    try:
        local_songs = await RadioRepository(session).list_songs()
        q_lower = q.lower()
        matches = [
            {
                "id": f"local_{song.id}",
                "title": song.title,
                "artist": song.artist,
                "duration_seconds": song.duration_seconds,
                "release_date": None,
            }
            for song in local_songs
            if q_lower in song.title.lower() or q_lower in song.artist.lower()
        ]
        if matches:
            return matches[:limit]
    except Exception as local_err:
        logger.warning("Local library search fallback error: %s", local_err)

    return []


@router.get("/youtube/play-url")
async def youtube_play_url(_: StudioDep, q: str = Query(min_length=2, max_length=200)) -> dict[str, object]:
    """Resolve a spoken song request to a browser-safe YouTube destination."""
    try:
        url, autoplay = await YouTubeTool().play_url(q)
        return {"url": url, "autoplay": autoplay}
    except Exception as error:
        raise HTTPException(status_code=502, detail="YouTube search is temporarily unavailable") from error


@router.post("/voice/command", response_model=AIResponse)
async def voice_command(payload: AIRequest, session: SessionDep, user: UserDep) -> AIResponse:
    """Execute safe spoken station controls for studio operators, or route listeners to NOVA chat."""
    if user.role not in STUDIO_ROLES:
        return await _execute("chat", payload, session, user)
    command = payload.prompt.lower().strip()
    if any(phrase in command for phrase in ["start autopilot", "autopilot chalu", "autopilot start"]):
        await AIService(session).set_autopilot(True, user.email)
        return AIResponse(task_id=0, agent="voice_controller", status="completed", response="Autopilot started.")
    if any(phrase in command for phrase in ["stop autopilot", "manual mode", "manual chalu"]):
        await AIService(session).set_autopilot(False, user.email)
        return AIResponse(task_id=0, agent="voice_controller", status="completed", response="Manual mode started.")
    if command in {"play", "play music", "gaana chalao", "song chalao"}:
        try:
            await RadioService(session).play(None, user.email)
            return AIResponse(task_id=0, agent="voice_controller", status="completed", response="Playing the next queued song.")
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    if any(phrase in command for phrase in ["skip", "next song", "next track", "agla gaana"]):
        await RadioService(session).command("skip", user.email)
        return AIResponse(task_id=0, agent="voice_controller", status="completed", response="Skipped to the next song.")
    if any(phrase in command for phrase in ["pause", "stop music", "music rok", "gaana rok"]):
        await RadioService(session).command("pause", user.email)
        return AIResponse(task_id=0, agent="voice_controller", status="completed", response="Playback paused.")
    if any(phrase in command for phrase in ["resume", "continue music", "music chalao"]):
        await RadioService(session).command("resume", user.email)
        return AIResponse(task_id=0, agent="voice_controller", status="completed", response="Playback resumed.")
    volume = re.search(r"(?:volume|awaz|sound)\s*(?:to|ko|at)?\s*(\d{1,3})", command)
    if volume:
        value = max(0, min(100, int(volume.group(1))))
        await RadioService(session).set_volume(value, user.email)
        return AIResponse(task_id=0, agent="voice_controller", status="completed", response=f"Volume set to {value} percent.")
    if any(phrase in command for phrase in ["generate playlist", "playlist banao", "playlist bana"]):
        return await _execute("playlist", payload.model_copy(update={"mood": payload.mood or "balanced", "duration_minutes": payload.duration_minutes or 60}), session, user)
    if any(phrase in command for phrase in ["generate script", "script banao", "rj script"]):
        return await _execute("script", payload, session, user)
    if any(phrase in command for phrase in ["hourly news", "news bulletin", "news banao"]):
        return await _execute("news", payload, session, user)
    return await _execute("chat", payload, session, user)


@router.post("/autopilot/start", response_model=AIStatus)
async def start_autopilot(session: SessionDep, user: StudioDep) -> AIStatus:
    """Enable AI station ownership without interrupting playback."""
    return await AIService(session).set_autopilot(True, user.email)


@router.post("/autopilot/stop", response_model=AIStatus)
async def stop_autopilot(session: SessionDep, user: StudioDep) -> AIStatus:
    """Stop AI decisions and return ownership to manual control."""
    return await AIService(session).set_autopilot(False, user.email)


@router.post("/manual/start", response_model=AIStatus)
async def start_manual(session: SessionDep, user: StudioDep) -> AIStatus:
    """Explicitly enable manual RJ control."""
    return await AIService(session).set_autopilot(False, user.email)


@router.get("/status", response_model=AIStatus)
async def status(session: SessionDep, _: UserDep) -> AIStatus:
    """Return AI workload and station ownership status."""
    return await AIService(session).status()


@router.get("/news/on-air")
async def on_air_news(session: SessionDep, _: UserDep) -> dict[str, object] | None:
    """Return the currently airing news bulletin with elapsed seconds for Admin and Listener sync."""
    from playback.controller import playback_controller

    active = await playback_controller.active_news_state()
    if active is not None:
        return active

    now = datetime.now(timezone.utc)
    schedules = await RadioRepository(session).list_schedules()
    for schedule in reversed(schedules):
        if schedule.event_type != "news":
            continue
        metadata = dict(schedule.metadata_json or {})
        if metadata.get("completed_at"):
            continue
        broadcast_at = metadata.get("broadcast_at")
        bullets = metadata.get("bullets")
        if not isinstance(broadcast_at, str) or not isinstance(bullets, list):
            continue
        try:
            broadcast_time = datetime.fromisoformat(broadcast_at.replace("Z", "+00:00"))
            if broadcast_time.tzinfo is None:
                broadcast_time = broadcast_time.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        duration = max(15, min(120, int(metadata.get("duration_seconds", 60))))
        elapsed = (now - broadcast_time).total_seconds()
        if -5 <= elapsed < duration:
            clamped_elapsed = round(max(0.0, elapsed), 1)
            return {
                "schedule_id": schedule.id,
                "broadcast_at": broadcast_time.isoformat(),
                "duration_seconds": duration,
                "elapsed_seconds": clamped_elapsed,
                "remaining_seconds": round(max(0.0, duration - clamped_elapsed), 1),
                "bullets": [str(bullet) for bullet in bullets if str(bullet).strip()],
            }
    return None


class NewsCompletedPayload(BaseModel):
    """Optional identifier of the bulletin finished by voice synthesis."""
    schedule_id: int | None = None


@router.post("/news/completed", response_model=PlaybackState)
async def complete_on_air_news(
    session: SessionDep,
    user: StudioDep,
    payload: NewsCompletedPayload | None = Body(default=None),
) -> PlaybackState:
    """Signal that NOVA finished reading the active news bulletin so playback resumes without dead air."""
    schedule_id = payload.schedule_id if (payload and payload.schedule_id and payload.schedule_id > 0) else None
    return await RadioService(session).complete_news_broadcast(schedule_id=schedule_id, actor=user.email)


@router.post("/announcement")
async def trigger_announcement(payload: AnnouncementRequest, session: SessionDep, user: StudioDep) -> dict[str, object]:
    """Deliver a short on-air RJ intro, weather update, or time announcement while ducking music to 15% (range 15-30%)."""
    try:
        return await RadioService(session).start_announcement(
            payload.text,
            kind=payload.kind,
            duration_seconds=payload.duration_seconds,
            duck_percent=payload.duck_percent,
            actor=user.email,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/weather")
async def get_live_weather(
    _: UserDep,
    city: str | None = Query(default=None, max_length=100),
) -> dict[str, object]:
    """Return live weather metrics and Hindi/English radio summaries from Open-Meteo."""
    from tools.weather_tool import WeatherTool

    data = await WeatherTool.fetch(city)
    if not data:
        raise HTTPException(status_code=503, detail="Live weather data is currently unavailable")
    return data


@router.get("/announcement/on-air")
async def on_air_announcement(_: UserDep) -> dict[str, object] | None:
    """Return any currently airing short NOVA RJ intro, weather update, or time announcement."""
    from playback.controller import playback_controller

    return await playback_controller.active_announcement_state()


@router.post("/announcement/completed", response_model=PlaybackState)
async def complete_on_air_announcement(session: SessionDep, user: StudioDep) -> PlaybackState:
    """Restore music volume to normal once NOVA finishes delivering an on-air announcement."""
    return await RadioService(session).complete_announcement(actor=user.email)


@router.get("/history")
async def history(session: SessionDep, _: StudioDep) -> list[dict]:
    """Return recent multi-agent activity."""
    return await AIService(session).history()


@router.put("/decisions/{decision_id}", status_code=204)
async def decide(decision_id: int, payload: AIDecisionUpdate, session: SessionDep, user: StudioDep) -> None:
    """Approve or reject a proposed AI action."""
    if not await AIService(session).decide(decision_id, payload.approved, user.email):
        raise HTTPException(status_code=404, detail="AI decision not found")


@router.get("/tts/status", response_model=TTSStatus)
async def tts_status(session: SessionDep, _: UserDep) -> TTSStatus:
    """Report whether backend ElevenLabs voice synthesis is configured."""
    await tts_service.load_persisted_voice(session)
    return tts_service.status()


@router.get("/tts/voices")
async def tts_voices(_: AdminDep) -> list[dict]:
    """List the Sarah ElevenLabs voice option for admin selection."""
    return await tts_service.list_voices()


@router.put("/tts/voice", response_model=TTSStatus)
async def set_tts_voice(payload: TTSVoiceSelect, session: SessionDep, _: AdminDep) -> TTSStatus:
    """Persist the station-wide active ElevenLabs voice selection (admin only)."""
    try:
        return await tts_service.set_persisted_voice(session, payload.voice_id)
    except TTSError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail) from error


@router.post("/tts")
async def synthesize_speech(payload: TTSRequest, session: SessionDep, user: UserDep) -> Response:
    """Synthesize energetic female RJ speech audio using ElevenLabs (only admins may override voice settings)."""
    await tts_service.load_persisted_voice(session)
    effective_payload = payload
    if user.role != UserRole.ADMIN:
        effective_payload = TTSRequest(text=payload.text)
    try:
        audio_bytes = await tts_service.synthesize(effective_payload)
    except TTSError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail) from error
    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )

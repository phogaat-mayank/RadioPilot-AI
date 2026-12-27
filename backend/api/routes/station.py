"""Authenticated playback, mode, status, and real-time endpoints."""

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from api.deps import SessionDep, StudioDep, UserDep
from database.session import SessionLocal
from schemas.radio import (
    CrossfadeConfig,
    DuckingRequest,
    EngagementStateOut,
    ModeChange,
    PlaybackState,
    QueueMove,
    QueueSong,
    ReactionToggleOut,
    ReactionToggleRequest,
    TrackEnded,
    VolumeChange,
)
from services.radio import RadioService
from websocket.manager import manager
from workflows.autopilot import autopilot_graph

router = APIRouter(prefix="/station", tags=["station control"])


@router.get("/status", response_model=PlaybackState)
async def status(session: SessionDep, _: UserDep) -> PlaybackState:
    """Return the current broadcast and control state."""
    return await RadioService(session).state()


@router.post("/queue", response_model=PlaybackState)
async def queue(payload: QueueSong, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Add a library asset to the live queue."""
    try:
        return await RadioService(session).enqueue_song(payload.song_id, user.email)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.delete("/queue", response_model=PlaybackState)
async def clear_queue(session: SessionDep, user: StudioDep) -> PlaybackState:
    """Clear all assets currently in the live queue."""
    return await RadioService(session).clear_queue(user.email)


@router.put("/queue/order", response_model=PlaybackState)
async def reorder_queue(payload: QueueMove, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Reorder one asset in the live queue without altering active playback."""
    try:
        return await RadioService(session).move_queue_item(
            payload.from_index,
            payload.to_index,
            user.email,
            song_id=payload.song_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.delete("/queue/{index}", response_model=PlaybackState)
async def remove_queue_item(
    index: int,
    session: SessionDep,
    user: StudioDep,
    song_id: int | None = Query(default=None),
) -> PlaybackState:
    """Remove a single asset from the live queue without clearing remaining tracks."""
    try:
        return await RadioService(session).remove_queue_item(index, user.email, song_id=song_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/queue/sort-by-votes", response_model=PlaybackState)
async def sort_queue_by_votes(session: SessionDep, user: StudioDep) -> PlaybackState:
    """Sort upcoming live queue items descending by listener upvote counts."""
    return await RadioService(session).sort_queue_by_upvotes(user.email)


@router.get("/engagement", response_model=EngagementStateOut)
async def get_engagement(
    session: SessionDep,
    user: UserDep,
    limit: int = Query(default=8, ge=1, le=25),
) -> EngagementStateOut:
    """Return global track reaction/upvote counts, active user reactions, and top recommendations."""
    return await RadioService(session).get_engagement_state(user_id=user.id, limit=limit)


@router.post("/reactions", response_model=ReactionToggleOut)
async def toggle_reaction(
    payload: ReactionToggleRequest,
    session: SessionDep,
    user: UserDep,
) -> ReactionToggleOut:
    """Toggle Like, Fire, or Upvote for the current or upcoming song."""
    try:
        result = await RadioService(session).toggle_reaction(
            user_id=user.id,
            actor=user.email,
            song_id=payload.song_id,
            kind=payload.kind,
        )
        await manager.broadcast({"type": "engagement_updated", "song_id": payload.song_id})
        return result
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/play", response_model=PlaybackState)
async def play(session: SessionDep, user: StudioDep, song_id: int | None = Query(default=None)) -> PlaybackState:
    """Start one requested song or the next queued song."""
    try:
        return await RadioService(session).play(song_id, user.email)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/track-ended", response_model=PlaybackState)
async def track_ended(payload: TrackEnded, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Accept one browser completion event for the active playback revision."""
    return await RadioService(session).track_ended(payload.playback_revision, user.email)


@router.post("/{command}", response_model=PlaybackState)
async def playback_command(command: str, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Run a bounded pause, resume, stop, skip, or previous command."""
    try:
        return await RadioService(session).command(command, user.email)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.put("/volume", response_model=PlaybackState)
async def volume(payload: VolumeChange, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Set output volume."""
    return await RadioService(session).set_volume(payload.volume, user.email)


@router.put("/crossfade", response_model=PlaybackState)
async def crossfade(payload: CrossfadeConfig, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Configure crossfade duration between tracks (2.0-3.0 seconds, or 0 to disable)."""
    return await RadioService(session).set_crossfade(payload.seconds, user.email)


@router.put("/duck", response_model=PlaybackState)
async def duck_volume(payload: DuckingRequest, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Temporarily lower background music (default 15%, range 15-30%) during live announcements without stopping playback."""
    return await RadioService(session).set_music_ducking(
        payload.enabled,
        duck_percent=payload.duck_percent,
        duration_seconds=payload.duration_seconds,
        actor=user.email,
    )


@router.put("/mode", response_model=PlaybackState)
async def mode(payload: ModeChange, session: SessionDep, user: StudioDep) -> PlaybackState:
    """Switch manual/autopilot control ownership without stopping audio."""
    return await RadioService(session).set_mode(payload.mode, user.email)


@router.post("/autopilot/recommendation")
async def autopilot_recommendation(session: SessionDep, _: StudioDep) -> dict:
    """Run decision-only LangGraph and return an auditable recommendation."""
    state = await RadioService(session).state()
    if state.mode != "AUTOPILOT":
        raise HTTPException(status_code=409, detail="Autopilot recommendations are frozen in manual mode")
    result = await autopilot_graph.ainvoke({"mode": state.mode, "queue": [song.id for song in state.queue]})
    await RadioService(session).log("agent", "Autopilot recommendation generated", details=result["recommendation"])
    return result["recommendation"]


@router.websocket("/ws/state")
async def state_socket(websocket: WebSocket) -> None:
    """Stream state snapshots to dashboards; browser auth remains API-token based."""
    await manager.connect(websocket)
    try:
        async with SessionLocal() as session:
            state = await RadioService(session).state()
            await websocket.send_json(state.model_dump(mode="json"))
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await manager.disconnect(websocket)

"""Listener query & song request endpoints linked between listener dashboards and the admin panel."""

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status

from api.deps import SessionDep, StudioDep, UserDep
from repositories.radio import RadioRepository
from schemas.radio import (
    ListenerRequestCreate,
    ListenerRequestOut,
    ListenerRequestResolve,
    RequestApprovalSettings,
    RequestApprovalSettingsUpdate,
)
from services.radio import RadioService
from services.request_automation import RequestAutomationService
from websocket.manager import manager

router = APIRouter(prefix="/requests", tags=["listener requests"])


@router.get("/settings", response_model=RequestApprovalSettings)
async def get_request_approval_settings(
    session: SessionDep,
    _: StudioDep,
) -> RequestApprovalSettings:
    """Return automated listener request approval configuration."""
    return await RequestAutomationService(session).get_settings()


@router.put("/settings", response_model=RequestApprovalSettings)
async def update_request_approval_settings(
    payload: RequestApprovalSettingsUpdate,
    session: SessionDep,
    user: StudioDep,
) -> RequestApprovalSettings:
    """Update automated listener request approval configuration."""
    service = RequestAutomationService(session)
    current = await service.get_settings()
    merged = current.model_copy(update=payload.model_dump(exclude_none=True))
    updated = await service.update_settings(merged, user.email)
    await manager.broadcast({"type": "requests_updated", "action": "settings"})
    return updated


@router.get("/my", response_model=list[ListenerRequestOut])
async def list_my_requests(session: SessionDep, user: UserDep) -> list[ListenerRequestOut]:
    """Return queries and song requests submitted by the signed-in user."""
    rows = list(await RadioRepository(session).list_listener_requests(user_id=user.id, limit=50))
    return await RequestAutomationService(session).enrich_request_outputs(rows)


@router.post("", response_model=ListenerRequestOut, status_code=status.HTTP_201_CREATED)
async def create_listener_request(
    payload: ListenerRequestCreate,
    session: SessionDep,
    user: UserDep,
) -> ListenerRequestOut:
    """Send a song request or question; auto-queue matching or same-artist tracks when enabled."""
    query_text = payload.query_text.strip()
    if not query_text:
        raise HTTPException(status_code=422, detail="Query text cannot be empty")
    row, meta = await RequestAutomationService(session).submit_request(
        user=user,
        query_text=query_text,
        requested_song=payload.requested_song,
        source="direct",
    )
    return ListenerRequestOut.model_validate(row, from_attributes=True).model_copy(
        update={
            "missing_from_library": bool(meta.get("missing_from_library", False)),
            "fallback_artist": meta.get("fallback_artist"),
            "external_listen_url": meta.get("external_listen_url"),
        }
    )


@router.get("", response_model=list[ListenerRequestOut])
async def list_all_requests(
    session: SessionDep,
    _: StudioDep,
    status_filter: str | None = Query(default=None, alias="status"),
) -> list[ListenerRequestOut]:
    """Return all user queries and song requests with auto-matched library songs for admins."""
    repository = RadioRepository(session)
    rows = list(await repository.list_listener_requests(status_filter=status_filter, limit=100))
    songs = list(await repository.list_songs()) if rows else []
    return await RequestAutomationService(session).enrich_request_outputs(
        rows,
        include_suggestions=True,
        songs=songs,
    )


@router.post("/{request_id}/resolve", response_model=ListenerRequestOut)
async def resolve_listener_request(
    request_id: int,
    payload: ListenerRequestResolve,
    session: SessionDep,
    admin_user: StudioDep,
) -> ListenerRequestOut:
    """Resolve a user query by queuing/playing a song or posting an admin response."""
    repository = RadioRepository(session)
    row = await repository.get_listener_request(request_id)
    if not row:
        raise HTTPException(status_code=404, detail="Listener request not found")

    reply_text = payload.admin_reply.strip() if payload.admin_reply and payload.admin_reply.strip() else None

    if payload.action in {"queue_song", "play_song"}:
        if payload.song_id is None:
            raise HTTPException(status_code=422, detail="Select a song to queue or play")
        radio_service = RadioService(session)
        try:
            if payload.action == "queue_song":
                await radio_service.enqueue_song(payload.song_id, admin_user.email, front=True)
            else:
                await radio_service.play(payload.song_id, admin_user.email)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

        song = await repository.get_song(payload.song_id)
        if song:
            row.resolved_song_id = song.id
            row.resolved_song_title = f"{song.title} — {song.artist}"
            default_note = (
                f"Added '{song.title}' to the top of the live queue, playing next!"
                if payload.action == "queue_song"
                else f"Now playing '{song.title}' on air for you!"
            )
            row.admin_reply = reply_text or default_note
        else:
            row.admin_reply = reply_text or "Track queued for broadcast!"
        row.status = "solved"
    elif payload.action == "dismiss":
        row.status = "dismissed"
        row.admin_reply = reply_text or "Request could not be fulfilled right now."
    else:
        row.status = "solved"
        row.admin_reply = reply_text or "Resolved by station admin."

    row.resolved_by = admin_user.email
    row.resolved_at = datetime.now(timezone.utc)
    updated = await repository.update_listener_request(row)

    await RadioService(session).log(
        "requests",
        f"Resolved listener request #{row.id} ({payload.action})",
        admin_user.email,
        {"request_id": row.id, "status": row.status},
    )
    await manager.broadcast({
        "type": "requests_updated",
        "action": "resolved",
        "request_id": updated.id,
        "user_id": updated.user_id,
        "status": updated.status,
    })
    return (await RequestAutomationService(session).enrich_request_outputs([updated]))[0]


@router.delete("/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_listener_request(
    request_id: int,
    session: SessionDep,
    _: StudioDep,
) -> None:
    """Remove a listener request entry from the admin inbox."""
    repository = RadioRepository(session)
    row = await repository.get_listener_request(request_id)
    if not row:
        raise HTTPException(status_code=404, detail="Listener request not found")
    await repository.delete_listener_request(row)
    await manager.broadcast({
        "type": "requests_updated",
        "action": "deleted",
        "request_id": request_id,
        "user_id": row.user_id,
    })

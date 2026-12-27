"""Advertisement inventory CRUD, video-to-audio conversion, preview streaming, and Smart Auto-DJ ad-break planner."""

import asyncio
import logging
from pathlib import Path
import shutil
from uuid import uuid4

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select

from api.deps import STUDIO_ROLES, SessionDep, StudioDep, UserDep
from api.routes.library import _detect_metadata, _is_audio_file
from core.config import settings
from models.entities import Advertisement
from playback.controller import playback_controller
from schemas.radio import AdBreakPlanOut, AdBreakPlanRequest, AdvertisementOut, AdvertisementUpdate, PlaybackState
from services.radio import RadioService
from tools.ad_tool import AdvertisementTool
from websocket.manager import manager

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ads", tags=["advertisements"])

_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".wmv", ".m4v", ".3gp", ".mpeg", ".mpg"}
_CONVERT_TIMEOUT_SECONDS = 120


def _ads_dir() -> Path:
    path = settings.media_path / "ads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _is_video_file(file: UploadFile) -> bool:
    """Return True when the uploaded ad file is a video container/stream to convert to MP3."""
    extension = Path(file.filename or "").suffix.lower()
    content_type = (file.content_type or "").lower().strip()
    return content_type.startswith("video/") or extension in _VIDEO_EXTENSIONS


async def _convert_video_to_mp3(source_path: Path, target_path: Path) -> None:
    """Extract and transcode the audio track from an uploaded ad video into a 192kbps stereo MP3."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(
            status_code=503,
            detail="Video-to-audio conversion is unavailable because ffmpeg is not installed on the server.",
        )

    process = await asyncio.create_subprocess_exec(
        ffmpeg_bin,
        "-y",
        "-i",
        str(source_path),
        "-vn",
        "-acodec",
        "libmp3lame",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        str(target_path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr_bytes = await asyncio.wait_for(process.communicate(), timeout=_CONVERT_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise HTTPException(status_code=504, detail="Video-to-audio conversion timed out. Try a shorter video.")

    if process.returncode != 0 or not target_path.is_file() or target_path.stat().st_size == 0:
        err_text = (stderr_bytes or b"").decode("utf-8", errors="ignore").strip()
        logger.warning("ffmpeg ad conversion failed for %s: %s", source_path.name, err_text[-400:])
        lower_err = err_text.lower()
        if "does not contain any stream" in lower_err or "no audio" in lower_err or "matches no streams" in lower_err:
            raise HTTPException(status_code=422, detail="This video does not contain an audio track.")
        raise HTTPException(status_code=422, detail="Could not convert video to audio. Please upload a valid video with sound.")


@router.get("", response_model=list[AdvertisementOut])
async def list_ads(session: SessionDep, _: StudioDep) -> list[AdvertisementOut]:
    """List all advertiser audio spots, newest first."""
    rows = (await session.scalars(select(Advertisement).order_by(Advertisement.created_at.desc(), Advertisement.id.desc()))).all()
    return [AdvertisementOut.model_validate(ad, from_attributes=True) for ad in rows]


@router.post("", response_model=AdvertisementOut, status_code=201)
async def upload_ad(
    session: SessionDep,
    user: StudioDep,
    file: UploadFile = File(...),
    name: str | None = Form(None),
    active: bool = Form(True),
) -> AdvertisementOut:
    """Upload an advertisement audio file (or a video, automatically converted to MP3 for ads only)."""
    is_video = _is_video_file(file)
    is_audio = _is_audio_file(file)
    if not is_audio and not is_video:
        raise HTTPException(
            status_code=415,
            detail="Upload a valid audio (MP3, WAV, OGG, M4A, FLAC, AAC) or video file (MP4, MOV, MKV, WEBM, AVI).",
        )

    extension = Path(file.filename or "ad.mp3").suffix.lower() or (".mp4" if is_video else ".mp3")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=422, detail="Uploaded ad file is empty.")

    ads_folder = _ads_dir()
    temp_video_path: Path | None = None
    converted_from_video = False

    if is_video:
        temp_video_path = (ads_folder / f".tmp-{uuid4()}{extension}").resolve()
        destination = (ads_folder / f"{uuid4()}.mp3").resolve()
        try:
            temp_video_path.write_bytes(content)
            await _convert_video_to_mp3(temp_video_path, destination)
            converted_from_video = True
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        finally:
            if temp_video_path is not None:
                temp_video_path.unlink(missing_ok=True)
    else:
        destination = (ads_folder / f"{uuid4()}{extension}").resolve()
        destination.write_bytes(content)

    detected_title, _, detected_duration = _detect_metadata(destination, file.filename or "Advertisement")
    fallback_title = Path(file.filename or "Advertisement").stem.replace("_", " ").strip() or "Untitled Ad"
    resolved_name = (name or "").strip() or (fallback_title if converted_from_video else detected_title) or "Untitled Ad"

    ad = Advertisement(
        name=resolved_name[:255],
        file_path=str(destination),
        duration_seconds=max(0.0, float(detected_duration)),
        active=bool(active),
    )
    try:
        session.add(ad)
        await session.commit()
        await session.refresh(ad)
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    log_msg = (
        f"Converted video & uploaded ad spot '{ad.name}'"
        if converted_from_video
        else f"Uploaded ad spot '{ad.name}'"
    )
    await RadioService(session).log(
        "ads",
        log_msg,
        user.email,
        {"ad_id": ad.id, "converted_from_video": converted_from_video},
    )
    await manager.broadcast({"type": "ads_updated", "action": "uploaded", "ad_id": ad.id})
    return AdvertisementOut.model_validate(ad, from_attributes=True)


@router.patch("/{ad_id}", response_model=AdvertisementOut)
async def update_ad(
    ad_id: int,
    payload: AdvertisementUpdate,
    session: SessionDep,
    user: StudioDep,
) -> AdvertisementOut:
    """Activate/pause an ad campaign or rename it."""
    ad = await session.get(Advertisement, ad_id)
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found")
    if payload.name is not None:
        ad.name = payload.name.strip()
    if payload.active is not None:
        ad.active = payload.active
    await session.commit()
    await session.refresh(ad)
    await RadioService(session).log(
        "ads",
        f"Updated ad '{ad.name}' (active={ad.active})",
        user.email,
        {"ad_id": ad.id, "active": ad.active},
    )
    await manager.broadcast({"type": "ads_updated", "action": "updated", "ad_id": ad.id})
    return AdvertisementOut.model_validate(ad, from_attributes=True)


@router.delete("/{ad_id}", status_code=204)
async def delete_ad(ad_id: int, session: SessionDep, user: StudioDep) -> None:
    """Delete an advertisement record and its audio file."""
    ad = await session.get(Advertisement, ad_id)
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found")
    name = ad.name
    path = Path(ad.file_path).resolve()
    await session.delete(ad)
    await session.commit()
    if path.is_file() and settings.media_path in path.parents:
        path.unlink(missing_ok=True)
    await RadioService(session).log("ads", f"Deleted ad '{name}'", user.email, {"ad_id": ad_id})
    await manager.broadcast({"type": "ads_updated", "action": "deleted", "ad_id": ad_id})


@router.get("/{ad_id}/stream")
async def stream_ad(ad_id: int, session: SessionDep, _: StudioDep) -> FileResponse:
    """Stream an ad audio file for operator preview."""
    ad = await session.get(Advertisement, ad_id)
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found")
    path = Path(ad.file_path).resolve()
    if not path.is_file() or settings.media_path not in path.parents:
        raise HTTPException(status_code=404, detail="Advertisement audio file is unavailable")
    return FileResponse(path, media_type=None, filename=path.name)


class AdBreakCompletedPayload(BaseModel):
    break_revision: int | None = None


@router.get("/{ad_id}/on-air")
async def stream_on_air_ad(ad_id: int, session: SessionDep, user: UserDep) -> FileResponse:
    """Stream an ad spot to all authenticated listeners strictly while it is airing live."""
    if user.role not in STUDIO_ROLES:
        on_air = await playback_controller.is_ad_id_on_air(ad_id)
        if not on_air:
            raise HTTPException(status_code=403, detail="Listeners can only stream the currently airing ad spot")
    ad = await session.get(Advertisement, ad_id)
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found")
    path = Path(ad.file_path).resolve()
    if not path.is_file() or settings.media_path not in path.parents:
        raise HTTPException(status_code=404, detail="Advertisement audio file is unavailable")
    return FileResponse(path, media_type=None, filename=path.name)


@router.post("/break/start", response_model=PlaybackState)
async def start_ad_break_now(
    payload: AdBreakPlanRequest,
    session: SessionDep,
    user: StudioDep,
) -> PlaybackState:
    """Immediately air a collision-free ad break on live broadcast and resume music afterwards."""
    try:
        return await RadioService(session).start_ad_break_now(
            max_spots=payload.max_spots,
            max_back_to_back=payload.max_back_to_back,
            ad_ids=payload.ad_ids,
            actor=user.email,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/break/completed", response_model=PlaybackState)
async def complete_ad_break_spot(
    session: SessionDep,
    user: StudioDep,
    payload: AdBreakCompletedPayload | None = Body(default=None),
) -> PlaybackState:
    """Advance to the next ad spot or immediately resume the music queue when the current ad finishes."""
    rev = payload.break_revision if payload else None
    return await RadioService(session).complete_ad_spot(break_revision=rev, actor=user.email)


@router.post("/plan", response_model=AdBreakPlanOut)
async def plan_ad_break(payload: AdBreakPlanRequest, session: SessionDep, _: StudioDep) -> AdBreakPlanOut:
    """Compute a collision-free Smart Auto-DJ ad break plan using AdvertisementTool."""
    rows = (await session.scalars(select(Advertisement).where(Advertisement.active.is_(True)).order_by(Advertisement.id.asc()))).all()
    if payload.ad_ids:
        wanted = set(payload.ad_ids)
        rows = [ad for ad in rows if ad.id in wanted]

    candidates = [
        {"id": ad.id, "name": ad.name, "active": ad.active, "duration_seconds": ad.duration_seconds, "priority": 10}
        for ad in rows
    ]
    chosen = AdvertisementTool.placement(
        candidates,
        max_spots=payload.max_spots,
        max_back_to_back=payload.max_back_to_back,
    )
    by_id = {ad.id: ad for ad in rows}
    spots = [AdvertisementOut.model_validate(by_id[item["id"]], from_attributes=True) for item in chosen if item["id"] in by_id]
    total = round(sum(s.duration_seconds for s in spots), 1)
    warnings: list[str] = []
    if not spots:
        warnings.append("No active advertisements available to schedule.")
    elif len(spots) < payload.max_spots:
        warnings.append(f"Selected {len(spots)} non-consecutive spot(s) from active inventory.")
    return AdBreakPlanOut(
        spots=spots,
        total_duration_seconds=total,
        max_back_to_back=payload.max_back_to_back,
        warnings=warnings,
    )

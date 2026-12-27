"""Unit tests for Smart Auto-DJ ad placement rules and scheduled ad break execution."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from models.entities import Advertisement, Base, Notification, Schedule
from services.radio import RadioService
from tools.ad_tool import AdvertisementTool


def test_ad_placement_avoids_back_to_back_duplicates() -> None:
    ads = [
        {"id": 1, "name": "Brand A", "active": True, "priority": 10},
        {"id": 2, "name": "Brand A", "active": True, "priority": 9},
        {"id": 3, "name": "Brand B", "active": True, "priority": 8},
        {"id": 4, "name": "Paused Brand", "active": False, "priority": 100},
    ]
    chosen = AdvertisementTool.placement(ads, max_spots=3, max_back_to_back=1)
    assert [a["id"] for a in chosen] == [1, 3]

    # Respects recent history so the opening spot does not repeat the previous break's sponsor
    with_history = AdvertisementTool.placement(ads, max_spots=2, max_back_to_back=1, recent_ad_names=["Brand A"])
    assert [a["id"] for a in with_history] == [3]


@pytest.mark.asyncio
async def test_trigger_scheduled_ad_break_logs_and_disables_schedule() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        ad1 = Advertisement(name="Sponsor One", file_path="/tmp/ad1.mp3", duration_seconds=20.0, active=True)
        ad2 = Advertisement(name="Sponsor Two", file_path="/tmp/ad2.mp3", duration_seconds=15.0, active=True)
        ad_paused = Advertisement(name="Sponsor Off", file_path="/tmp/ad3.mp3", duration_seconds=30.0, active=False)
        session.add_all([ad1, ad2, ad_paused])
        sched = Schedule(
            name="Morning Break",
            event_type="advertisement",
            playlist_id=None,
            run_at=datetime.now(timezone.utc),
            enabled=True,
            metadata_json={"max_spots": 2, "max_back_to_back": 1},
        )
        session.add(sched)
        await session.commit()
        await session.refresh(sched)

        chosen = await RadioService(session).trigger_scheduled_ad_break(sched.id, sched.metadata_json, actor="test_scheduler")
        assert [c["name"] for c in chosen] == ["Sponsor One", "Sponsor Two"]

        await session.refresh(sched)
        assert sched.enabled is False

        from sqlalchemy import select
        note = await session.scalar(select(Notification))
        assert note is not None and "Sponsor One" in note.message and "Sponsor Two" in note.message

    await engine.dispose()


def test_ad_video_detection_is_scoped_to_ads() -> None:
    from io import BytesIO
    from starlette.datastructures import Headers, UploadFile
    from api.routes.ads import _is_video_file

    mp4 = UploadFile(file=BytesIO(b"x"), filename="promo.mp4", headers=Headers({"content-type": "video/mp4"}))
    mov = UploadFile(file=BytesIO(b"x"), filename="spot.MOV", headers=Headers({"content-type": "application/octet-stream"}))
    mp3 = UploadFile(file=BytesIO(b"x"), filename="jingle.mp3", headers=Headers({"content-type": "audio/mpeg"}))
    assert _is_video_file(mp4) is True
    assert _is_video_file(mov) is True
    assert _is_video_file(mp3) is False


@pytest.mark.asyncio
async def test_ad_break_defers_behind_playing_song_and_resumes_queue() -> None:
    """Scheduled ad breaks never interrupt an active song; spots play sequentially then resume music."""
    from models.entities import Song
    from playback.controller import NullAudioEngine, PlaybackController

    controller = PlaybackController(NullAudioEngine())
    song1 = Song(id=1, title="Song 1", artist="A", file_path="/tmp/s1.mp3", duration_seconds=180)
    song2 = Song(id=2, title="Song 2", artist="B", file_path="/tmp/s2.mp3", duration_seconds=180)
    await controller.queue_many([song1, song2])
    await controller.play()

    spots = [
        {"id": 101, "name": "Ad One", "duration_seconds": 15.0, "file_path": "/tmp/ad1.mp3"},
        {"id": 102, "name": "Ad Two", "duration_seconds": 20.0, "file_path": "/tmp/ad2.mp3"},
    ]
    # Song 1 is playing -> ad break MUST defer!
    started_now, info = await controller.queue_or_start_ad_break(spots, immediate=False)
    assert started_now is False and info is None
    st_mid = await controller.state()
    assert st_mid["pending_ad_break"] is True
    assert st_mid["ad_broadcasting"] is False
    assert st_mid["current_song"].id == 1

    # Song 1 ends -> Spot 1 starts immediately (Song 2 stays queued!)
    rev = st_mid["playback_revision"]
    pending_news, handled = await controller.advance_or_trigger_pending_news(rev)
    assert pending_news is None and handled is True
    st_ad1 = await controller.state()
    assert st_ad1["ad_broadcasting"] is True
    assert st_ad1["current_ad"]["id"] == 101
    assert st_ad1["current_ad"]["spot_index"] == 1
    assert st_ad1["current_ad"]["total_spots"] == 2
    assert await controller.is_ad_id_on_air(101) is True
    assert await controller.is_ad_id_on_air(102) is False
    assert [s.id for s in st_ad1["queue"]] == [2]

    # Spot 1 finishes -> Spot 2 starts immediately
    next_ad, finished = await controller.complete_ad_spot(st_ad1["current_ad"]["break_revision"])
    assert finished is False and next_ad is not None and next_ad["id"] == 102
    assert next_ad["spot_index"] == 2

    # Spot 2 finishes -> Song 2 plays immediately with zero dead air
    next_ad2, finished2 = await controller.complete_ad_spot(next_ad["break_revision"])
    assert next_ad2 is None and finished2 is True
    st_resumed = await controller.state()
    assert st_resumed["ad_broadcasting"] is False
    assert st_resumed["status"] == "playing"
    assert st_resumed["current_song"].id == 2
    assert st_resumed["queue"] == []

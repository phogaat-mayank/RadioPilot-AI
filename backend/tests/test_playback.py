"""Controller behavior tests."""

import pytest
from models.entities import Song
from playback.controller import PlaybackController


@pytest.mark.asyncio
async def test_queue_play_pause_resume() -> None:
    """Playback state transitions remain serialized and predictable."""
    controller = PlaybackController()
    song = Song(id=1, title="Test", artist="Artist", file_path="/tmp/test.mp3", duration_seconds=10)
    await controller.queue(song)
    await controller.play()
    assert (await controller.state())["status"] == "playing"
    await controller.pause()
    assert (await controller.state())["status"] == "paused"
    await controller.resume()
    assert (await controller.state())["current_song"].id == 1


@pytest.mark.asyncio
async def test_clear_queue() -> None:
    """Queue items can be cleared in bulk."""
    controller = PlaybackController()
    song1 = Song(id=1, title="Song 1", artist="Artist 1", file_path="/tmp/1.mp3")
    song2 = Song(id=2, title="Song 2", artist="Artist 2", file_path="/tmp/2.mp3")
    await controller.queue(song1)
    await controller.queue(song2)
    assert len((await controller.state())["queue"]) == 2
    cleared = await controller.clear_queue()
    assert cleared == 2
    assert len((await controller.state())["queue"]) == 0


@pytest.mark.asyncio
async def test_repository_delete_all_songs() -> None:
    """Deleting all songs clears playlist associations and nullifies playback history."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base, Playlist, PlaybackHistory
    from repositories.radio import RadioRepository

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        song1 = await repo.add_song(Song(title="Track A", artist="Artist A", file_path="/tmp/a.mp3"))
        song2 = await repo.add_song(Song(title="Track B", artist="Artist B", file_path="/tmp/b.mp3"))
        playlist = await repo.add_playlist(Playlist(name="Main"))
        await repo.add_to_playlist(playlist, song1)
        await repo.add_to_playlist(playlist, song2)

        session.add(PlaybackHistory(song_id=song1.id, action="play", performed_by="tester"))
        await session.commit()

        songs_before = await repo.list_songs()
        assert len(songs_before) == 2

        deleted = await repo.delete_all_songs()
        assert deleted == 2

        songs_after = await repo.list_songs()
        assert len(songs_after) == 0

        # Check playlist songs were removed
        pl = await repo.get_playlist(playlist.id)
        assert len(pl.items) == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_repository_duplicate_song_detection() -> None:
    """Duplicate songs with case-insensitive matching on title and artist are detected."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base
    from repositories.radio import RadioRepository

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        await repo.add_song(Song(title="Bohemian Rhapsody", artist="Queen", file_path="/tmp/bohemian.mp3"))

        # Exact match
        dup1 = await repo.find_duplicate_song("Bohemian Rhapsody", "Queen")
        assert dup1 is not None

        # Case-insensitive and trimmed match
        dup2 = await repo.find_duplicate_song("  bohemian rhapsody  ", "queen")
        assert dup2 is not None

        # Non-duplicate
        non_dup = await repo.find_duplicate_song("Another One Bites the Dust", "Queen")
        assert non_dup is None

    await engine.dispose()


def test_detect_audio_duration(tmp_path) -> None:
    """Detect duration accurately for WAV, MP3 (Xing and raw MPEG frames), and safely fall back to 0."""
    import struct
    import wave
    from api.routes.library import detect_audio_duration

    wav_path = tmp_path / "sample.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 16000)
    assert detect_audio_duration(wav_path) == 2.0

    # Minimal MPEG1 Layer III 128kbps 44100Hz frame (417 bytes per 1152 samples)
    frame_hdr = struct.pack(">I", 0xFFFB9000)
    mp3_frame = frame_hdr + b"\x00" * (417 - 4)
    mp3_path = tmp_path / "sample.mp3"
    mp3_path.write_bytes(mp3_frame * 38)  # 38 * 1152 / 44100 ~= 0.99s
    assert 0.95 <= detect_audio_duration(mp3_path) <= 1.05

    bad_path = tmp_path / "broken.mp3"
    bad_path.write_bytes(b"not valid audio data")
    assert detect_audio_duration(bad_path) == 0.0

    # Minimal ADTS AAC-LC 44100Hz frame (16 bytes total, 1024 samples per frame)
    # Header bytes: 0xFF 0xF1 (sync+layer0+noCRC), 0x50 (AAC-LC, sr_idx=4 -> 44100),
    # 0x80 0x02 0x1F 0xFC (channel=2, frame_length=16, buffer=0x7FF, rdb=0)
    adts_flen = 16
    adts_hdr = bytes([
        0xFF,
        0xF1,
        0x50,
        0x80 | ((adts_flen >> 11) & 0x03),
        (adts_flen >> 3) & 0xFF,
        ((adts_flen & 0x07) << 5) | 0x1F,
        0xFC,
    ])
    aac_frame = adts_hdr + b"\x00" * (adts_flen - 7)
    aac_path = tmp_path / "sample.aac"
    aac_path.write_bytes(aac_frame * 43)  # 43 * 1024 / 44100 ~= 0.998s
    assert 0.95 <= detect_audio_duration(aac_path) <= 1.05

    bad_aac = tmp_path / "broken.aac"
    bad_aac.write_bytes(b"not valid aac stream")
    assert detect_audio_duration(bad_aac) == 0.0


@pytest.mark.asyncio
async def test_autopilot_advances_tracks_continuously_without_clients() -> None:
    """Server broadcast clock keeps advancing across tracks and keeps elapsed position synced when idle/logged out."""
    from datetime import timedelta
    from playback.controller import PlaybackController

    controller = PlaybackController()
    song1 = Song(id=1, title="Track One", artist="Artist 1", file_path="/tmp/t1.mp3", duration_seconds=120.0)
    song2 = Song(id=2, title="Track Two", artist="Artist 2", file_path="/tmp/t2.mp3", duration_seconds=150.0)
    song3 = Song(id=3, title="Track Three", artist="Artist 3", file_path="/tmp/t3.mp3", duration_seconds=180.0)

    await controller.queue(song1)
    await controller.queue(song2)
    await controller.queue(song3)
    await controller.play()

    # Simulate 140s elapsed with zero connected clients: Song 1 finished (120s), Song 2 is now at ~20s
    controller._started_at = controller._started_at - timedelta(seconds=140)
    pending_news_id, advanced = await controller.advance_if_elapsed()
    assert pending_news_id is None
    assert advanced is True

    st = await controller.state()
    assert st["status"] == "playing"
    assert st["current_song"] is not None and st["current_song"].id == 2
    assert 19.5 <= st["current_position_seconds"] <= 22.0
    assert [s.id for s in st["queue"]] == [3]

    # Paused track remains frozen regardless of wall-clock time passing
    await controller.pause()
    paused_state = await controller.state()
    paused_pos = paused_state["current_position_seconds"]
    pending_news_id, advanced = await controller.advance_if_elapsed()
    assert pending_news_id is None
    assert advanced is False
    assert (await controller.state())["current_position_seconds"] == paused_pos


@pytest.mark.asyncio
async def test_enabling_autopilot_resumes_paused_song_automatically() -> None:
    """Switching station mode to AUTOPILOT automatically resumes a paused track."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base
    from playback.controller import playback_controller
    from repositories.radio import RadioRepository
    from services.ai import AIService
    from services.radio import RadioService

    await playback_controller.clear_queue()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        song = await RadioRepository(session).add_song(Song(title="Paused Track", artist="Artist", file_path="/tmp/paused.mp3", duration_seconds=180))
        service = RadioService(session)
        await service.play(song.id, "tester")
        await service.command("pause", "tester")
        assert (await service.state()).status == "paused"

        # Turning on Autopilot mode immediately resumes the paused song
        ai_status = await AIService(session).set_autopilot(True, "admin")
        assert ai_status.mode == "AUTOPILOT"
        assert ai_status.autopilot_enabled is True
        resumed = await service.state()
        assert resumed.status == "playing"
        assert resumed.current_song is not None and resumed.current_song.id == song.id

        await AIService(session).set_autopilot(False, "admin")

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


@pytest.mark.asyncio
async def test_move_and_remove_individual_queue_items() -> None:
    """Live queue items can be moved up/down via drag-drop indices or removed individually."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base
    from playback.controller import PlaybackController, playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    controller = PlaybackController()
    s1 = Song(id=10, title="First", artist="A", file_path="/tmp/10.mp3", duration_seconds=100)
    s2 = Song(id=20, title="Second", artist="B", file_path="/tmp/20.mp3", duration_seconds=110)
    s3 = Song(id=30, title="Third", artist="C", file_path="/tmp/30.mp3", duration_seconds=120)
    await controller.queue_many([s1, s2, s3, s1])

    moved = await controller.move_queue_item(2, 0, song_id=30)
    assert moved.id == 30
    assert [s.id for s in (await controller.state())["queue"]] == [30, 10, 20, 10]

    moved_down = await controller.move_queue_item(0, 1, song_id=30)
    assert moved_down.id == 30
    assert [s.id for s in (await controller.state())["queue"]] == [10, 30, 20, 10]

    removed = await controller.remove_queue_item(3, song_id=10)
    assert removed.id == 10
    assert [s.id for s in (await controller.state())["queue"]] == [10, 30, 20]

    with pytest.raises(ValueError):
        await controller.move_queue_item(0, 1, song_id=999)
    with pytest.raises(ValueError):
        await controller.remove_queue_item(5)

    # Also test RadioService audit logging & PlaybackState return
    await playback_controller.clear_queue()
    await playback_controller.stop()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        a = await repo.add_song(Song(title="Alpha", artist="Art", file_path="/tmp/a.mp3", duration_seconds=90))
        b = await repo.add_song(Song(title="Beta", artist="Art", file_path="/tmp/b.mp3", duration_seconds=95))
        c = await repo.add_song(Song(title="Gamma", artist="Art", file_path="/tmp/c.mp3", duration_seconds=99))
        service = RadioService(session)
        await service.enqueue_song(a.id, "tester")
        await service.enqueue_song(b.id, "tester")
        await service.enqueue_song(c.id, "tester")

        reordered = await service.move_queue_item(2, 0, "admin", song_id=c.id)
        assert [s.id for s in reordered.queue] == [c.id, a.id, b.id]

        after_remove = await service.remove_queue_item(1, "admin", song_id=a.id)
        assert [s.id for s in after_remove.queue] == [c.id, b.id]

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


@pytest.mark.asyncio
async def test_queue_prevents_duplicates_promotes_front_and_avoids_back_to_back() -> None:
    """Live queue deduplicates repeated enqueues, concurrent fills, promotions, and upvote sorts."""
    import asyncio
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

    from models.entities import Base, Song
    from playback.controller import NullAudioEngine, PlaybackController, playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    controller = PlaybackController(NullAudioEngine())
    s1 = Song(id=1, title="Cheema Y", artist="Cheema Y", file_path="/tmp/c1.mp3", duration_seconds=158)
    s2 = Song(id=2, title="Cloud 9", artist="Cheema Y", file_path="/tmp/c2.mp3", duration_seconds=136)
    s3 = Song(id=3, title="Farzi", artist="Cheema Y", file_path="/tmp/c3.mp3", duration_seconds=178)

    assert await controller.queue(s1) == "queued"
    assert await controller.queue(s1) == "already_queued"
    assert [s.id for s in (await controller.state())["queue"]] == [1]

    # Concurrent queue_unique_many batches only enqueue each song once
    await controller.clear_queue()
    await asyncio.gather(
        controller.queue_unique_many([s1, s2, s3, s1]),
        controller.queue_unique_many([s1, s3, s2]),
    )
    assert [s.id for s in (await controller.state())["queue"]] == [1, 2, 3]

    # Promoting an already-queued track moves it to top without duplicating it
    assert await controller.queue(s2, front=True) == "promoted"
    assert [s.id for s in (await controller.state())["queue"]] == [2, 1, 3]

    # If the promoted track is currently playing, avoid putting it back-to-back at slot 0
    await controller.play(None)  # plays s2 (id=2), queue now [1, 3]
    await controller.queue(s2, front=True)
    assert [s.id for s in (await controller.state())["queue"]] == [1, 2, 3]

    # Prioritize by upvotes collapses any legacy duplicates and keeps current_song non-adjacent
    await controller.queue(s1, allow_duplicate=True)
    await controller.prioritize_by_upvotes({2: 10, 1: 5, 3: 1})
    assert [s.id for s in (await controller.state())["queue"]] == [1, 2, 3]

    # RadioService.enqueue_song never stacks duplicate queued songs
    await playback_controller.clear_queue()
    await playback_controller.stop()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        a = await repo.add_song(Song(title="Cheema Y", artist="Cheema Y", file_path="/tmp/cy.mp3", duration_seconds=158))
        b = await repo.add_song(Song(title="Cloud 9", artist="Cheema Y", file_path="/tmp/c9.mp3", duration_seconds=136))
        service = RadioService(session)
        await service.enqueue_song(a.id, "admin")
        await service.enqueue_song(a.id, "admin")
        await service.enqueue_song(b.id, "admin")
        st = await service.state()
        assert [s.id for s in st.queue] == [a.id, b.id]

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


@pytest.mark.asyncio
async def test_controller_crossfade_and_announcement_ducking() -> None:
    """PlaybackController supports 2-3s track crossfades and ducks volume to 15% (range 15-30%) during NOVA announcements without stopping."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base, Song
    from playback.controller import PlaybackController, playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    class SpyEngine:
        def __init__(self) -> None:
            self.events: list[tuple] = []

        def play(self, path: str) -> None:
            self.events.append(("play", path))

        def crossfade(self, prev_path: str, next_path: str, duration_seconds: float) -> None:
            self.events.append(("crossfade", prev_path, next_path, duration_seconds))

        def pause(self) -> None:
            self.events.append(("pause",))

        def stop(self) -> None:
            self.events.append(("stop",))

        def set_volume(self, volume: int) -> None:
            self.events.append(("volume", volume))

    spy = SpyEngine()
    controller = PlaybackController(spy, crossfade_seconds=3.0)
    s1 = Song(id=1, title="Song A", artist="Artist", file_path="/tmp/a.mp3", duration_seconds=180)
    s2 = Song(id=2, title="Song B", artist="Artist", file_path="/tmp/b.mp3", duration_seconds=180)

    await controller.queue_many([s1, s2])
    await controller.play()
    assert spy.events[-1] == ("play", "/tmp/a.mp3")

    # Skipping from an active track invokes 3.0s crossfade and reports crossfade_active
    await controller.skip()
    assert spy.events[-1] == ("crossfade", "/tmp/a.mp3", "/tmp/b.mp3", 3.0)
    st = await controller.state()
    assert st["crossfade_seconds"] == 3.0
    assert st["crossfade_active"] is True
    assert st["current_song"] is not None and st["current_song"].id == 2

    # Service-level NOVA short RJ intro / weather / time announcement ducks music to 15% without pausing playback
    await playback_controller.clear_queue()
    await playback_controller.stop()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        track = await repo.add_song(Song(title="Groove", artist="DJ", file_path="/tmp/groove.mp3", duration_seconds=200))
        service = RadioService(session)
        await service.set_volume(80, "admin")
        await service.play(track.id, "admin")

        payload = await service.start_announcement(
            "Abhi waqt hua hai 8 baje, sunte rahiye RadioPilot AI.",
            kind="time",
            duck_percent=15,
            actor="nova_rj",
        )
        assert payload["kind"] == "time"

        mid = await service.state()
        assert mid.status == "playing"
        assert mid.volume == 80
        assert mid.ducked is True
        assert mid.duck_volume == 15

        active_ann = await playback_controller.active_announcement_state()
        assert active_ann is not None and active_ann["kind"] == "time"

        restored = await service.complete_announcement(actor="nova_voice")
        assert restored.status == "playing"
        assert restored.volume == 80
        assert restored.ducked is False
        assert restored.duck_volume is None
        assert await playback_controller.active_announcement_state() is None

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


@pytest.mark.asyncio
async def test_playback_queue_persistence_across_restart() -> None:
    """Queue order, current track, position, history, and audio settings persist and restore cleanly."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from models.entities import Base, Song, StationMode
    from playback.controller import NullAudioEngine, PlaybackController, playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    # Unit check on PlaybackController export/restore
    src = PlaybackController(NullAudioEngine())
    s1 = Song(id=1, title="One", artist="A", file_path="/tmp/1.mp3", duration_seconds=120)
    s2 = Song(id=2, title="Two", artist="B", file_path="/tmp/2.mp3", duration_seconds=150)
    s3 = Song(id=3, title="Three", artist="C", file_path="/tmp/3.mp3", duration_seconds=180)
    await src.queue_many([s1, s2, s3])
    await src.set_volume(65)
    await src.set_crossfade(2.5)
    await src.play(s1)
    await src.skip()  # current=s2, history=[s1], queue=[s3]
    await src.set_ducking(True, duck_percent=25, duration_seconds=30)

    snapshot = await src.export_snapshot()
    assert snapshot["current_song_id"] == 2
    assert snapshot["queue_song_ids"] == [3]
    assert snapshot["history_song_ids"] == [1]
    assert snapshot["crossfade_seconds"] == 2.5

    dst_manual = PlaybackController(NullAudioEngine())
    await dst_manual.restore_snapshot(
        current_song=s2,
        queue_songs=[s3, s2],  # duplicate of current should be dropped
        history_songs=[s1],
        status="playing",
        position_seconds=42.5,
        volume=65,
        crossfade_seconds=2.5,
        playback_revision=snapshot["playback_revision"],
        resume_playing=False,
    )
    manual_state = await dst_manual.state()
    assert manual_state["status"] == "paused"
    assert manual_state["ducked"] is False
    assert manual_state["current_song"].id == 2
    assert [s.id for s in manual_state["queue"]] == [3]
    assert manual_state["current_position_seconds"] == pytest.approx(42.5, abs=0.5)
    assert manual_state["volume"] == 65
    assert manual_state["crossfade_seconds"] == 2.5

    # End-to-end check via RadioService + SQLite DB including deleted song filtering & AUTOPILOT resume
    await playback_controller.clear_queue()
    await playback_controller.stop()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        a = await repo.add_song(Song(title="Alpha", artist="Art", file_path="/tmp/ra.mp3", duration_seconds=120))
        b = await repo.add_song(Song(title="Beta", artist="Art", file_path="/tmp/rb.mp3", duration_seconds=130))
        c = await repo.add_song(Song(title="Gamma", artist="Art", file_path="/tmp/rc.mp3", duration_seconds=140))

        service = RadioService(session)
        await service.set_volume(72, "tester")
        await service.set_crossfade(3.0, "tester")
        await service.enqueue_song(a.id, "tester")
        await service.enqueue_song(b.id, "tester")
        await service.enqueue_song(c.id, "tester")
        await service.play(a.id, "tester")

        # Delete song b from DB, wipe in-memory controller to simulate process restart, switch mode to AUTOPILOT
        await repo.delete_song(b)
        state_row = await repo.get_state()
        state_row.mode = StationMode.AUTOPILOT
        await session.commit()

        await playback_controller.restore_snapshot(current_song=None, queue_songs=[], history_songs=[], status="stopped")
        assert (await playback_controller.state())["current_song"] is None

        restored = await service.restore_playback_state()
        assert restored is True
        after = await service.state()
        assert after.status == "playing"
        assert after.current_song is not None and after.current_song.id == a.id
        assert [s.id for s in after.queue] == [c.id]  # deleted song b skipped cleanly
        assert after.volume == 72
        assert after.crossfade_seconds == 3.0

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()

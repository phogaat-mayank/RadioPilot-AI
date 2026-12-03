"""Unit tests for the decision-only autopilot subsystem."""

from datetime import datetime, timedelta, timezone

import pytest

from autopilot.autopilot_events import AutopilotEvent, AutopilotEventType
from autopilot.autopilot_state import ActionType, MediaRef, ScheduleRef, StationState
from autopilot.decision_engine import DecisionEngine
from autopilot.event_bus import EventBus
from autopilot.monitoring_service import MonitoringService, PlaybackObservation
from autopilot.queue_manager import QueueManager
from autopilot.schedule_executor import ScheduleExecutor
from autopilot.state_manager import StateManager


def test_decision_engine_respects_manual_override() -> None:
    """Manual mode always blocks decision actions."""
    action = DecisionEngine().decide(StationState(autopilot_enabled=True, manual_override=True, current_mode="MANUAL"))
    assert action.action_type is ActionType.NO_ACTION


def test_decision_engine_does_not_repeat_schedule_execution() -> None:
    """Due schedules are executed once by ScheduleExecutor, not every policy poll."""
    due = ScheduleRef(id=7, event_type="playlist", run_at=datetime.now(timezone.utc) - timedelta(seconds=1), playlist_id=22)
    action = DecisionEngine().decide(StationState(autopilot_enabled=True, current_mode="AUTOPILOT", queue=(MediaRef(3, "Queued"),), schedule=(due,)))
    assert action.action_type is ActionType.NO_ACTION


def test_queue_manager_avoids_current_and_queued_media() -> None:
    """Queue refill never repeats current or already queued songs."""
    current = MediaRef(1, "Current")
    queued = MediaRef(2, "Queued")
    action = QueueManager(minimum_depth=3, maximum_depth=4).refill_action(StationState(current_song=current, queue=(queued,)), [current, queued, MediaRef(3, "Eligible"), MediaRef(4, "Eligible two")])
    assert action.action_type is ActionType.LOAD_QUEUE
    assert set(action.payload["song_ids"]) == {3, 4}


@pytest.mark.asyncio
async def test_monitor_resets_progress_for_a_new_track() -> None:
    """A new track starting at zero must not be marked stalled due to the old track position."""
    bus = EventBus()
    observations = iter((
        PlaybackObservation("playing", MediaRef(1, "First"), 2, 180, datetime.now(timezone.utc)),
        PlaybackObservation("playing", MediaRef(2, "Second"), 2, 0, datetime.now(timezone.utc) + timedelta(seconds=1)),
    ))

    async def probe() -> PlaybackObservation:
        return next(observations)

    monitor = MonitoringService(probe, bus, idle_threshold_seconds=20)
    await monitor.poll()
    _, health = await monitor.poll()
    assert health.playback_healthy is True


@pytest.mark.asyncio
async def test_event_bus_and_schedule_executor_publish_once() -> None:
    """Due schedules emit one event, then remain de-duplicated on later polls."""
    bus = EventBus()
    received: list[AutopilotEvent] = []

    async def record(event: AutopilotEvent) -> None:
        received.append(event)

    await bus.subscribe(AutopilotEventType.SCHEDULE_TRIGGERED, record)
    due = ScheduleRef(id=1, event_type="playlist", run_at=datetime.now(timezone.utc) - timedelta(seconds=1), playlist_id=2)

    async def provider() -> tuple[ScheduleRef, ...]:
        return (due,)

    executor = ScheduleExecutor(provider, bus)
    assert await executor.poll() == (due,)
    assert await executor.poll() == ()
    assert len(received) == 1


@pytest.mark.asyncio
async def test_news_schedule_prepares_before_then_broadcasts_once() -> None:
    """A news bulletin is prepared in advance and is broadcast only at airtime."""
    bus = EventBus()
    received: list[AutopilotEvent] = []

    async def record(event: AutopilotEvent) -> None:
        received.append(event)

    await bus.subscribe(AutopilotEventType.SCHEDULE_TRIGGERED, record)
    run_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    news = ScheduleRef(
        id=8,
        event_type="news",
        run_at=run_at,
        payload={"preparation_minutes": 10, "duration_seconds": 60},
    )

    async def provider() -> tuple[ScheduleRef, ...]:
        return (news,)

    executor = ScheduleExecutor(provider, bus)
    assert await executor.poll(run_at - timedelta(minutes=10)) == ()
    assert [event.payload["phase"] for event in received] == ["prepare"]
    assert await executor.poll(run_at - timedelta(minutes=5)) == ()
    assert len(received) == 1
    assert await executor.poll(run_at) == (news,)
    assert [event.payload["phase"] for event in received] == ["prepare", "broadcast"]


@pytest.mark.asyncio
async def test_state_manager_restores_persisted_snapshot(tmp_path) -> None:
    """State snapshots survive a restart when persistence is configured."""
    path = tmp_path / "autopilot-state.json"
    manager = StateManager(persistence_path=path)
    await manager.replace(StationState(autopilot_enabled=True, current_mode="AUTOPILOT"))
    restored = await StateManager(persistence_path=path).restore()
    assert restored.autopilot_enabled is True
    assert restored.current_mode == "AUTOPILOT"


@pytest.mark.asyncio
async def test_scheduled_playlist_waits_for_active_track_before_playing() -> None:
    """Scheduled playlist completes current track first and then plays next."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base, Playlist, Schedule, Song
    from playback.controller import playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    await playback_controller.clear_queue()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        s_now = await repo.add_song(Song(title="Now Playing", artist="Artist 1", file_path="/tmp/now.mp3", duration_seconds=180))
        s_old_q = await repo.add_song(Song(title="Old Queued", artist="Artist 2", file_path="/tmp/old.mp3", duration_seconds=180))
        s_sched = await repo.add_song(Song(title="Scheduled Song", artist="Artist 3", file_path="/tmp/sched.mp3", duration_seconds=180))

        pl = await repo.add_playlist(Playlist(name="Evening Show"))
        await repo.add_to_playlist(pl, s_sched)
        sched = await repo.add_schedule(
            Schedule(name="Evening Show", event_type="playlist", playlist_id=pl.id, run_at=datetime.now(timezone.utc), enabled=True)
        )

        service = RadioService(session)
        await service.play(s_now.id, "tester")
        await service.enqueue_song(s_old_q.id, "tester")
        before = await service.state()
        rev_before = before.playback_revision

        # Trigger scheduled playlist while s_now is playing: must NOT interrupt s_now
        after_trigger = await service.run_scheduled_playlist(sched.id, pl.id, actor="scheduler")
        assert after_trigger.current_song is not None
        assert after_trigger.current_song.id == s_now.id
        assert [q.id for q in after_trigger.queue] == [s_sched.id, s_old_q.id]

        # Complete s_now -> s_sched plays next
        after_end = await service.track_ended(rev_before, "tester")
        assert after_end.current_song is not None
        assert after_end.current_song.id == s_sched.id
        assert [q.id for q in after_end.queue] == [s_old_q.id]

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


@pytest.mark.asyncio
async def test_scheduled_news_waits_for_active_track_then_broadcasts_before_playlist() -> None:
    """Scheduled news does not cut into an active song; it airs after current track completes and before queued items."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base, Playlist, Schedule, Song
    from playback.controller import playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    await playback_controller.clear_queue()
    await playback_controller.clear_news_broadcasting()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        s_now = await repo.add_song(Song(title="Playing Track", artist="Artist 1", file_path="/tmp/playing.mp3", duration_seconds=0))
        s_sched = await repo.add_song(Song(title="After News Track", artist="Artist 2", file_path="/tmp/after.mp3", duration_seconds=180))

        pl = await repo.add_playlist(Playlist(name="Post-News Show"))
        await repo.add_to_playlist(pl, s_sched)
        sched_news = await repo.add_schedule(
            Schedule(
                name="Top News",
                event_type="news",
                run_at=datetime.now(timezone.utc),
                enabled=True,
                metadata_json={"duration_seconds": 60, "bullets": ["Headline 1"], "script": "Top news bulletin."},
            )
        )
        sched_pl = await repo.add_schedule(
            Schedule(name="Post-News Show", event_type="playlist", playlist_id=pl.id, run_at=datetime.now(timezone.utc), enabled=True)
        )

        service = RadioService(session)
        await service.play(s_now.id, "tester")
        rev_before = (await service.state()).playback_revision

        # Schedule news + playlist trigger while s_now is playing
        aired_now = await service.trigger_scheduled_news(sched_news.id, actor="scheduler_news")
        assert aired_now is False
        assert "broadcast_at" not in ((await repo.get_schedule(sched_news.id)).metadata_json or {})

        await service.run_scheduled_playlist(sched_pl.id, pl.id, actor="scheduler")
        mid_state = await service.state()
        assert mid_state.current_song is not None and mid_state.current_song.id == s_now.id
        assert mid_state.status == "playing"

        # Current track completes -> news must air first, holding s_sched in queue until news finishes
        ended_state = await service.track_ended(rev_before, "tester")
        assert ended_state.status == "stopped"
        assert ended_state.current_song is None
        assert [q.id for q in ended_state.queue] == [s_sched.id]
        updated_news = await repo.get_schedule(sched_news.id)
        assert updated_news is not None
        assert updated_news.enabled is False
        assert "broadcast_at" in (updated_news.metadata_json or {})
        assert await playback_controller.is_news_broadcasting() is True

        # As soon as NOVA voice finishes reading (~20s), complete_news_broadcast starts s_sched immediately without waiting 60s
        resumed_state = await service.complete_news_broadcast(sched_news.id, actor="nova_voice")
        assert resumed_state.status == "playing"
        assert resumed_state.current_song is not None and resumed_state.current_song.id == s_sched.id
        assert resumed_state.queue == []
        assert "completed_at" in ((await repo.get_schedule(sched_news.id)).metadata_json or {})
        assert await playback_controller.is_news_broadcasting() is False

        # Live ad-hoc news pauses music, caps deadline to spoken duration (no 60s dead air), and resumes cleanly
        await service.play(s_now.id, "tester")
        live_payload = await service.start_live_news_broadcast(["Breaking update one", "Weather clear"], 60, actor="nova_news")
        assert 12 <= int(live_payload["duration_seconds"]) < 60
        mid_news = await service.state()
        assert mid_news.status == "paused"
        assert mid_news.news_broadcasting is True
        active_news = await playback_controller.active_news_state()
        assert active_news is not None
        assert active_news["bullets"] == ["Breaking update one", "Weather clear"]
        assert active_news["elapsed_seconds"] >= 0.0

        # Trying to re-enable Autopilot during active news must NOT prematurely play song over news
        await service.set_mode("AUTOPILOT", "admin")
        still_mid_news = await service.state()
        assert still_mid_news.status == "paused"
        assert still_mid_news.news_broadcasting is True

        # Finishing live news clears active_news_state and resumes song cleanly
        after_live_news = await service.complete_news_broadcast(None, actor="nova_voice")
        assert after_live_news.status == "playing"
        assert after_live_news.news_broadcasting is False
        assert await playback_controller.active_news_state() is None
        await service.set_mode("MANUAL", "admin")

    await playback_controller.clear_news_broadcasting()
    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


@pytest.mark.asyncio
async def test_indian_news_feeds_deduplicate_and_never_repeat(tmp_path, monkeypatch) -> None:
    """NewsTool fetches pan-India feeds and rotates distinct headlines across consecutive schedules."""
    import httpx
    from tools.news_tool import INDIA_RSS_FEEDS, NewsTool

    assert all("bbc.co.uk" not in u and "nytimes.com" not in u and "npr.org" not in u for u in INDIA_RSS_FEEDS)

    rss_xml_1 = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel>
      <item><title>Delhi metro expands Phase 4 corridor across capital</title></item>
      <item><title>ISRO schedules next PSLV launch from Sriharikota</title></item>
      <item><title>Mumbai coastal road sees smooth morning traffic</title></item>
    </channel></rss>"""
    rss_xml_2 = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel>
      <item><title>ISRO schedules next PSLV launch from Sriharikota - The Times of India</title></item>
      <item><title>Chennai port sets new cargo handling record in Tamil Nadu</title></item>
      <item><title>Bengaluru tech corridor launches solar transit initiative</title></item>
    </channel></rss>"""

    class FakeResp:
        def __init__(self, content: bytes) -> None:
            self.content = content
        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url: str, headers=None):
            if "thehindu" in url:
                return FakeResp(rss_xml_1)
            if "timesofindia" in url:
                return FakeResp(rss_xml_2)
            return FakeResp(b"<rss><channel></channel></rss>")

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    hist_file = tmp_path / ".news-history.json"

    first_batch = await NewsTool.fetch_rss_headlines(limit=3, history_path=hist_file)
    second_batch = await NewsTool.fetch_rss_headlines(limit=2, history_path=hist_file)

    assert len(first_batch) == 3
    assert len(second_batch) == 2
    assert set(first_batch).isdisjoint(set(second_batch))


@pytest.mark.asyncio
async def test_automatic_bulletin_always_uses_simple_hindi(monkeypatch) -> None:
    """Automatic and fallback news bulletins must always be returned in simple Devanagari Hindi."""
    import json
    from agents.llm_gateway import LLMGateway
    from tools.news_tool import NewsTool, _is_hindi_text

    async def fake_rss(cls, limit: int = 4, history_path=None):
        return [
            "Delhi metro opens a new station for daily passengers",
            "Weather office predicts light rain across parts of northern India",
        ][:limit]

    async def fake_complete_chat(self, system_prompt: str, messages: list[dict[str, str]]):
        return (
            json.dumps(
                [
                    "दिल्ली मेट्रो ने रोज़ाना सफ़र करने वालों के लिए एक नया स्टेशन शुरू किया है।",
                    "मौसम विभाग ने उत्तर भारत के कई हिस्सों में हल्की बारिश की उम्मीद जताई है।",
                ],
                ensure_ascii=False,
            ),
            "groq/openai/gpt-oss-120b",
        )

    monkeypatch.setattr(NewsTool, "fetch_rss_headlines", classmethod(fake_rss))
    monkeypatch.setattr(LLMGateway, "complete_chat", fake_complete_chat)

    bulletin = await NewsTool.automatic_bulletin(duration_seconds=60)
    assert bulletin["language"] == "hi"
    assert len(bulletin["bullets"]) >= 2
    assert all(_is_hindi_text(item) for item in bulletin["bullets"])

    sync_text = NewsTool.bulletin(["English headline ignored without Hindi"], "")
    assert "ताज़ा समाचार" in sync_text
    assert _is_hindi_text(sync_text)


@pytest.mark.asyncio
async def test_listener_reactions_upvotes_recommendations_and_autopilot_rotation() -> None:
    """Like, Fire, and Upvote engagement drives recommendations and Autopilot queue rotation."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from models.entities import Base, Song, User, UserRole
    from playback.controller import playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService
    from tools.music_library_tool import MusicLibraryTool

    await playback_controller.clear_queue()
    await playback_controller.stop()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        u1 = await repo.add_user(User(email="l1@test.local", password_hash="x", role=UserRole.GUEST))
        u2 = await repo.add_user(User(email="l2@test.local", password_hash="x", role=UserRole.GUEST))
        s1 = await repo.add_song(Song(title="Track Low", artist="A1", file_path="/tmp/l1.mp3", duration_seconds=120))
        s2 = await repo.add_song(Song(title="Track Mid", artist="A2", file_path="/tmp/l2.mp3", duration_seconds=120))
        s3 = await repo.add_song(Song(title="Track Top", artist="A3", file_path="/tmp/l3.mp3", duration_seconds=120))

        service = RadioService(session)
        await service.set_mode("AUTOPILOT", "admin")
        await service.enqueue_song(s1.id, "admin")
        await service.enqueue_song(s2.id, "admin")
        await service.enqueue_song(s3.id, "admin")

        # Listener 1 likes Track Mid, Fires Track Top, and upvotes Track Top
        res_like = await service.toggle_reaction(u1.id, u1.email, s2.id, "like")
        assert res_like.active is True
        assert res_like.stats.likes == 1

        await service.toggle_reaction(u1.id, u1.email, s3.id, "fire")
        res_up = await service.toggle_reaction(u1.id, u1.email, s3.id, "upvote")
        assert res_up.active is True
        # In AUTOPILOT mode, upvoted Track Top bubbles to the front of upcoming queue
        assert res_up.station.queue[0].id == s3.id

        # Second upvote from Listener 2 confirms additive count + toggle off works cleanly
        await service.toggle_reaction(u2.id, u2.email, s3.id, "upvote")
        engagement_state = await service.get_engagement_state(user_id=u1.id, limit=3)
        assert engagement_state.counts[s3.id].upvotes == 2
        assert engagement_state.counts[s3.id].fires == 1
        assert engagement_state.recommendations[0].song.id == s3.id
        assert engagement_state.recommendations[1].song.id == s2.id
        assert set(engagement_state.user_reactions[s3.id]) == {"fire", "upvote"}

        # MusicLibraryTool ranks candidate recommendations by engagement score
        candidates = await MusicLibraryTool(session).candidates(mood=None, limit=10)
        assert [c.id for c in candidates[:2]] == [s3.id, s2.id]

        # Toggling off decrements cleanly
        res_off = await service.toggle_reaction(u1.id, u1.email, s3.id, "fire")
        assert res_off.active is False
        assert res_off.stats.fires == 0

    await playback_controller.clear_queue()
    await playback_controller.stop()
    await engine.dispose()


def test_queue_manager_weights_high_engagement_media() -> None:
    """Weighted Autopilot refill favors higher-engaged songs over 0-score songs statistically."""
    low = MediaRef(1, "Low", engagement_score=0.0)
    high = MediaRef(2, "High", engagement_score=50.0)
    high_first = 0
    for _ in range(30):
        qm = QueueManager(minimum_depth=1, maximum_depth=2)
        action = qm.refill_action(StationState(), [low, high])
        if action.payload["song_ids"][0] == high.id:
            high_first += 1
    assert high_first >= 22


def test_replacement_action_preserves_queue_and_separates_identical_tracks() -> None:
    """Recovery refill avoids re-adding already-queued songs or placing duplicate titles adjacent."""
    current = MediaRef(1, "Cheema Y", artist="Cheema Y", engagement_score=100.0)
    queued = MediaRef(2, "Cloud 9", artist="Cheema Y", engagement_score=10.0)
    extra = MediaRef(3, "Farzi", artist="Cheema Y", engagement_score=5.0)
    qm = QueueManager(minimum_depth=3, maximum_depth=5)

    recovery = qm.replacement_action(StationState(current_song=current, queue=(queued,)), [current, queued, extra])
    assert recovery.action_type is ActionType.RECOVER_PLAYBACK
    assert recovery.payload["replacement_song_ids"] == [3]

    # When queue already has tracks and no unseen eligible tracks remain, return empty replacement list
    recovery_no_dupes = qm.replacement_action(StationState(current_song=current, queue=(queued, extra)), [current, queued, extra])
    assert recovery_no_dupes.action_type is ActionType.RECOVER_PLAYBACK
    assert recovery_no_dupes.payload["replacement_song_ids"] == []

    # Same normalized title/artist should not follow current_song back-to-back if an alternative exists
    dup_title = MediaRef(4, "Cheema Y", artist="Cheema Y", engagement_score=90.0)
    distinct = MediaRef(5, "Distinct Track", artist="Other", engagement_score=1.0)
    refill = QueueManager(minimum_depth=2, maximum_depth=5).refill_action(StationState(current_song=current), [dup_title, distinct])
    assert refill.payload["song_ids"][0] == distinct.id


@pytest.mark.asyncio
async def test_concurrent_autopilot_actions_never_duplicate_popular_songs(tmp_path) -> None:
    """Concurrent refill and RECOVER_PLAYBACK executions produce strictly unique live queue tracks."""
    import asyncio
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

    import autopilot.runtime as runtime_mod
    from autopilot.autopilot_state import AutopilotAction
    from models.entities import Base, Song, User, UserRole
    from playback.controller import playback_controller
    from repositories.radio import RadioRepository
    from services.radio import RadioService

    await playback_controller.clear_queue()
    await playback_controller.stop()
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    orig_session_local = runtime_mod.SessionLocal
    runtime_mod.SessionLocal = session_factory

    try:
        song_objs: list[Song] = []
        async with session_factory() as session:
            repo = RadioRepository(session)
            listener = await repo.add_user(User(email="fan@test.local", password_hash="x", role=UserRole.GUEST))
            for idx in range(6):
                p = tmp_path / f"track_{idx}.mp3"
                p.write_bytes(b"mp3")
                song_objs.append(
                    await repo.add_song(
                        Song(title=f"Track {idx}", artist="Artist", file_path=str(p), duration_seconds=120)
                    )
                )
            # Heavily weight track 0 so weighted selection always wants it first
            await repo.toggle_song_engagement(listener.id, song_objs[0].id, "fire")
            await repo.toggle_song_engagement(listener.id, song_objs[0].id, "upvote")
            await repo.toggle_song_engagement(listener.id, song_objs[0].id, "like")

        rt = runtime_mod.AutopilotRuntime()
        all_ids = [s.id for s in song_objs]
        load_action = AutopilotAction(ActionType.LOAD_QUEUE, "Refill", {"song_ids": all_ids}, priority=40)
        recover_action = AutopilotAction(ActionType.RECOVER_PLAYBACK, "Recover", {"replacement_song_ids": all_ids}, priority=5)

        async with session_factory() as s1:
            await asyncio.gather(
                rt.refill_songs_for_service(RadioService(s1)),
                rt._execute_action(load_action),
                rt._execute_action(recover_action),
            )

        state = await playback_controller.state()
        queue_ids = [item.id for item in state["queue"]]
        assert len(queue_ids) == len(set(queue_ids))
        if state["current_song"] is not None:
            assert state["current_song"].id not in queue_ids
    finally:
        runtime_mod.SessionLocal = orig_session_local
        await playback_controller.clear_queue()
        await playback_controller.stop()
        await engine.dispose()


@pytest.mark.asyncio
async def test_autopilot_manager_run_once_enforces_recovery_cooldown(tmp_path) -> None:
    """run_once dispatches RECOVER_PLAYBACK once cleanly and throttles rapid 2s repeats."""
    from datetime import datetime, timedelta, timezone
    from autopilot.autopilot_manager import AutopilotManager
    from autopilot.autopilot_state import AutopilotAction
    from autopilot.decision_engine import DecisionEngine
    from autopilot.event_bus import EventBus
    from autopilot.monitoring_service import MonitoringService, PlaybackObservation
    from autopilot.recovery_manager import RecoveryManager
    from autopilot.schedule_executor import ScheduleExecutor
    from autopilot.state_manager import StateManager

    dispatched: list[AutopilotAction] = []
    event_bus = EventBus()
    queue_manager = QueueManager()
    playing = MediaRef(1, "Track 1")

    async def probe() -> PlaybackObservation:
        return PlaybackObservation(
            status="playing",
            current_song=playing,
            queue_depth=1,
            playback_position=0.0,
            observed_at=datetime.now(timezone.utc),
        )

    async def state_provider() -> StationState:
        return StationState(
            autopilot_enabled=True,
            current_mode="AUTOPILOT",
            current_song=playing,
            queue=(MediaRef(2, "Track 2"),),
        )

    async def noop_schedules():
        return ()

    async def media_provider():
        return (playing, MediaRef(2, "Track 2"))

    async def executor(action: AutopilotAction) -> None:
        dispatched.append(action)

    monitoring = MonitoringService(probe, event_bus, idle_threshold_seconds=20.0)
    monitoring._previous_song_id = 1
    monitoring._last_progress_at = datetime.now(timezone.utc) - timedelta(seconds=30)

    manager = AutopilotManager(
        state_manager=StateManager(persistence_path=tmp_path / "ap-state.json"),
        decision_engine=DecisionEngine(idle_threshold_seconds=20.0),
        event_bus=event_bus,
        queue_manager=queue_manager,
        schedule_executor=ScheduleExecutor(noop_schedules, event_bus),
        monitoring_service=monitoring,
        recovery_manager=RecoveryManager(queue_manager, event_bus),
        state_provider=state_provider,
        media_provider=media_provider,
        action_executor=executor,
    )
    await manager._state_manager.update(lambda s: s.evolve(autopilot_enabled=True, current_mode="AUTOPILOT"))

    first = await manager.run_once()
    second = await manager.run_once()
    assert first.action_type is ActionType.RECOVER_PLAYBACK
    assert second.action_type is ActionType.NO_ACTION
    assert len(dispatched) == 1

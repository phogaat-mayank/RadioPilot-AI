"""Automated listener request approval settings and safe queueing workflow tests."""

from datetime import datetime, timedelta, timezone
import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from auth.security import hash_password
from database.session import get_session
from main import app
from models.entities import Base, PlaybackHistory, Song, User, UserRole
from playback.controller import playback_controller


@pytest.mark.asyncio
async def test_configurable_auto_approval_and_safety_guards() -> None:
    """Matching safe requests auto-queue when enabled and not recently played; unmatched/unsafe stay pending."""
    await playback_controller.clear_queue()
    await playback_controller.stop()
    playback_controller._current = None
    playback_controller._history.clear()

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with session_factory() as seed_session:
        seed_session.add(
            User(
                email="admin@radiopilot.local",
                password_hash=hash_password("AdminPass123!"),
                role=UserRole.ADMIN,
                is_active=True,
            )
        )
        fresh_song = Song(title="Starlight", artist="Muse", file_path="/tmp/starlight.mp3", duration_seconds=240.0)
        recent_song = Song(title="Midnight City", artist="M83", file_path="/tmp/midnight.mp3", duration_seconds=243.0)
        old_song = Song(title="Sunrise", artist="Norah Jones", file_path="/tmp/sunrise.mp3", duration_seconds=200.0)
        autopilot_deep_song = Song(title="So High (mp3.pm)", artist="Sidhu Moose Wala", file_path="/tmp/sohigh.mp3", duration_seconds=210.0)
        existing_q_song = Song(title="Existing Track", artist="Other", file_path="/tmp/existing.mp3", duration_seconds=180.0)
        seed_session.add_all([fresh_song, recent_song, old_song, autopilot_deep_song, existing_q_song])
        await seed_session.commit()
        for song in (fresh_song, recent_song, old_song, autopilot_deep_song, existing_q_song):
            await seed_session.refresh(song)

        # Record recent playback for Midnight City (5 minutes ago) and older playback for Sunrise (2 hours ago)
        seed_session.add_all(
            [
                PlaybackHistory(
                    song_id=recent_song.id,
                    action="play",
                    performed_by="station_clock",
                    occurred_at=now - timedelta(minutes=5),
                ),
                PlaybackHistory(
                    song_id=old_song.id,
                    action="play",
                    performed_by="station_clock",
                    occurred_at=now - timedelta(hours=2),
                ),
            ]
        )
        await seed_session.commit()

        fresh_id = fresh_song.id
        recent_id = recent_song.id
        old_id = old_song.id
        autopilot_deep_id = autopilot_deep_song.id
        existing_q_id = existing_q_song.id
        # Simulate Autopilot rotation having Existing Track at index 0 and So High deeper at index 1
        await playback_controller.queue(existing_q_song)
        await playback_controller.queue(autopilot_deep_song)

    async def override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            reg = await client.post(
                "/api/v1/auth/register",
                json={"email": "listener.auto@example.com", "password": "Password123!"},
            )
            assert reg.status_code == 201
            listener_hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

            admin_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@radiopilot.local", "password": "AdminPass123!"},
            )
            assert admin_login.status_code == 200
            admin_hdr = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

            # 1. Listeners cannot read or modify request approval settings
            assert (await client.get("/api/v1/requests/settings", headers=listener_hdr)).status_code == 403
            assert (
                await client.put(
                    "/api/v1/requests/settings",
                    headers=listener_hdr,
                    json={"auto_approve_enabled": True},
                )
            ).status_code == 403

            # 2. Default policy has auto_approve_enabled=False -> matching request stays pending
            default_cfg = await client.get("/api/v1/requests/settings", headers=admin_hdr)
            assert default_cfg.status_code == 200
            assert default_cfg.json()["auto_approve_enabled"] is False
            assert default_cfg.json()["queue_position"] == "next"
            assert default_cfg.json()["max_queue_depth"] == 50

            manual_req = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "Play Sunrise please"},
            )
            assert manual_req.status_code == 201
            assert manual_req.json()["status"] == "pending"
            manual_req_id = manual_req.json()["id"]

            # 3. Single toggle PUT enables auto-approval and auto-processes eligible pending backlog ("Sunrise")
            updated_cfg = await client.put(
                "/api/v1/requests/settings",
                headers=admin_hdr,
                json={"auto_approve_enabled": True},
            )
            assert updated_cfg.status_code == 200
            assert updated_cfg.json()["auto_approve_enabled"] is True

            my_after_toggle = (await client.get("/api/v1/requests/my", headers=listener_hdr)).json()
            backlog_item = next(item for item in my_after_toggle if item["id"] == manual_req_id)
            assert backlog_item["status"] == "solved"
            assert backlog_item["resolved_song_id"] == old_id
            assert backlog_item["resolved_by"] == "auto_moderator"

            # 4. Safe direct request with filler words auto-queues cleanly at top ("next")
            auto_ok = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "play Starlight now plz"},
            )
            assert auto_ok.status_code == 201
            ok_data = auto_ok.json()
            assert ok_data["status"] == "solved"
            assert ok_data["resolved_song_id"] == fresh_id
            assert ok_data["resolved_by"] == "auto_moderator"

            st_after = (await client.get("/api/v1/station/status", headers=listener_hdr)).json()
            assert st_after["queue"][0]["id"] == fresh_id

            # 5. Song sitting deeper in Autopilot queue (index > 0) auto-promotes to top when requested!
            deep_req = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "play so high"},
            )
            assert deep_req.status_code == 201
            assert deep_req.json()["status"] == "solved"
            assert deep_req.json()["resolved_song_id"] == autopilot_deep_id

            st_promoted = (await client.get("/api/v1/station/status", headers=listener_hdr)).json()
            assert st_promoted["queue"][0]["id"] == autopilot_deep_id
            assert st_promoted["queue"][1]["id"] == fresh_id

            # 6. Duplicate request for track ALREADY at queue[0] (playing very next) stays pending
            dup_top = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "play so high"},
            )
            assert dup_top.status_code == 201
            assert dup_top.json()["status"] == "pending"

            # 7. Track played recently (5m ago <= 30m cooldown) stays pending for admin approval
            recent_blocked = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "Play Midnight City", "requested_song": "Midnight City"},
            )
            assert recent_blocked.status_code == 201
            assert recent_blocked.json()["status"] == "pending"
            assert recent_blocked.json()["resolved_song_id"] is None

            # 8. Unmatched track stays pending for administrator approval with personal YouTube link
            unmatched = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "Please play Some Rare Song That Does Not Exist", "requested_song": "Unknown Rare Track"},
            )
            assert unmatched.status_code == 201
            unmatched_data = unmatched.json()
            assert unmatched_data["status"] == "pending"
            assert unmatched_data["resolved_song_id"] is None
            assert unmatched_data["missing_from_library"] is True
            assert str(unmatched_data["external_listen_url"]).startswith("https://www.youtube.com/")

            # 9. Unsafe / complaint / non-song query stays pending even with song hint
            unsafe_req = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "stream is down with no sound complaint", "requested_song": "Midnight City"},
            )
            assert unsafe_req.status_code == 201
            assert unsafe_req.json()["status"] == "pending"

            profane_req = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "fuck this play something", "requested_song": "Existing Track"},
            )
            assert profane_req.status_code == 201
            assert profane_req.json()["status"] == "pending"

            # 10. NOVA chat song request follows cooldown & auto-approval cleanly (cooldown=0 allows Midnight City)
            await client.put(
                "/api/v1/requests/settings",
                headers=admin_hdr,
                json={"recent_play_cooldown_minutes": 0},
            )
            nova_req = await client.post(
                "/api/v1/ai/chat",
                headers=listener_hdr,
                json={"prompt": "Please play Midnight City song", "session_id": "dashboard"},
            )
            assert nova_req.status_code == 200
            nova_data = nova_req.json()["data"]
            assert nova_data["forwarded_to_admin"] is True
            assert nova_data["auto_approved"] is True
            assert nova_data["resolved_song_id"] == recent_id
            assert existing_q_id in [s["id"] for s in (await client.get("/api/v1/station/status", headers=listener_hdr)).json()["queue"]]
    finally:
        await playback_controller.clear_queue()
        await playback_controller.stop()
        playback_controller._current = None
        playback_controller._history.clear()
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_missing_track_same_artist_fallback_and_youtube_link(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing songs fall back to same-artist library tracks when Auto-Queue is ON and include personal YouTube links."""
    from tools.music_discovery_tool import MusicDiscoveryTool

    async def fake_search(self, query: str, limit: int = 10):
        if "295" in query.lower():
            return [{"id": "1", "title": "295", "artist": "Sidhu Moose Wala", "duration_seconds": 270, "release_date": None}]
        return []

    monkeypatch.setattr(MusicDiscoveryTool, "search", fake_search)

    await playback_controller.clear_queue()
    await playback_controller.stop()
    playback_controller._current = None
    playback_controller._history.clear()

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as seed_session:
        seed_session.add(
            User(
                email="admin@radiopilot.local",
                password_hash=hash_password("AdminPass123!"),
                role=UserRole.ADMIN,
                is_active=True,
            )
        )
        sidhu_song = Song(title="So High (mp3.pm)", artist="Sidhu Moose Wala", file_path="/tmp/sohigh.mp3", duration_seconds=210.0)
        muse_song = Song(title="Starlight", artist="Muse", file_path="/tmp/starlight.mp3", duration_seconds=240.0)
        seed_session.add_all([sidhu_song, muse_song])
        await seed_session.commit()
        await seed_session.refresh(sidhu_song)
        await seed_session.refresh(muse_song)
        sidhu_id = sidhu_song.id
        muse_id = muse_song.id

    async def override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            reg = await client.post(
                "/api/v1/auth/register",
                json={"email": "listener.fallback@example.com", "password": "Password123!"},
            )
            assert reg.status_code == 201
            listener_hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

            admin_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@radiopilot.local", "password": "AdminPass123!"},
            )
            admin_hdr = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

            # Turn Auto-Queue ON
            assert (
                await client.put("/api/v1/requests/settings", headers=admin_hdr, json={"auto_approve_enabled": True})
            ).status_code == 200

            # 1. Missing song with artist identified via online metadata ("295" -> Sidhu Moose Wala) auto-queues So High + gives YouTube link
            res_295 = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "play 295"},
            )
            assert res_295.status_code == 201
            d_295 = res_295.json()
            assert d_295["status"] == "solved"
            assert d_295["resolved_song_id"] == sidhu_id
            assert d_295["missing_from_library"] is True
            assert str(d_295["external_listen_url"]).startswith("https://www.youtube.com/")

            # 2. Missing song with artist named directly in query ("Hysteria by Muse") auto-queues Starlight + gives YouTube link
            res_hysteria = await client.post(
                "/api/v1/requests",
                headers=listener_hdr,
                json={"query_text": "play Hysteria by Muse"},
            )
            assert res_hysteria.status_code == 201
            d_hysteria = res_hysteria.json()
            assert d_hysteria["status"] == "solved"
            assert d_hysteria["resolved_song_id"] == muse_id
            assert d_hysteria["missing_from_library"] is True
            assert str(d_hysteria["external_listen_url"]).startswith("https://www.youtube.com/")

            # 3. Missing song with NO artist match in library via NOVA chat stays pending for admin upload & gives personal YouTube link
            nova_missing = await client.post(
                "/api/v1/ai/chat",
                headers=listener_hdr,
                json={"prompt": "Please play Bohemian Rhapsody song", "session_id": "dashboard"},
            )
            assert nova_missing.status_code == 200
            nd = nova_missing.json()["data"]
            assert nd["forwarded_to_admin"] is True
            assert nd["auto_approved"] is False
            assert nd["missing_from_library"] is True
            assert str(nd["external_listen_url"]).startswith("https://www.youtube.com/")

            # Persisted URL survives reload in GET /requests/my and GET /requests
            my_list = (await client.get("/api/v1/requests/my", headers=listener_hdr)).json()
            pending_nova = next(item for item in my_list if item["id"] == nd["request_id"])
            assert pending_nova["status"] == "pending"
            assert pending_nova["missing_from_library"] is True
            assert pending_nova["external_listen_url"] == nd["external_listen_url"]
    finally:
        await playback_controller.clear_queue()
        await playback_controller.stop()
        playback_controller._current = None
        playback_controller._history.clear()
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()

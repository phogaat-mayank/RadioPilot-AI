"""End-to-end tests for separate Admin/Listener roles, NOVA listener chat forwarding, and query resolution."""

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from auth.security import hash_password
from database.session import get_session
from main import app
from models.entities import Base, Song, User, UserRole
from playback.controller import playback_controller


@pytest.mark.asyncio
async def test_multi_user_auth_lifecycle_and_admin_controls() -> None:
    """New accounts start as listeners (viewer), cannot see library/admin routes, and link queries to admin."""
    await playback_controller.clear_queue()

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
        song = Song(title="Shady - RaagWorld", artist="Cheema Y", file_path="/tmp/shady.mp3", duration_seconds=180.0)
        existing_queued = Song(title="Existing Track", artist="Other Artist", file_path="/tmp/other.mp3", duration_seconds=150.0)
        seed_session.add(song)
        seed_session.add(existing_queued)
        await seed_session.commit()
        await seed_session.refresh(song)
        await seed_session.refresh(existing_queued)
        seeded_song_id = song.id
        existing_queued_id = existing_queued.id
        await playback_controller.queue(existing_queued)

    async def override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Self-registration succeeds and grants listener (viewer) role
            reg = await client.post(
                "/api/v1/auth/register",
                json={"email": "  Alice.Listener@Example.com ", "password": "Password123!"},
            )
            assert reg.status_code == 201
            alice_tokens = reg.json()
            alice_headers = {"Authorization": f"Bearer {alice_tokens['access_token']}"}

            me = await client.get("/api/v1/auth/me", headers=alice_headers)
            assert me.status_code == 200
            me_data = me.json()
            assert me_data["email"] == "alice.listener@example.com"
            assert me_data["role"] == "viewer"
            alice_id = me_data["id"]

            # Listener can view live station status (tuner), NOT admin/studio library/playback/inbox routes
            assert (await client.get("/api/v1/station/status", headers=alice_headers)).status_code == 200
            assert (await client.get("/api/v1/library/songs", headers=alice_headers)).status_code == 403
            assert (await client.get(f"/api/v1/library/songs/{seeded_song_id}/stream", headers=alice_headers)).status_code == 403
            assert (await client.get("/api/v1/playlists", headers=alice_headers)).status_code == 403
            assert (await client.get("/api/v1/schedules", headers=alice_headers)).status_code == 403
            assert (await client.post("/api/v1/station/play", headers=alice_headers)).status_code == 403
            assert (await client.get("/api/v1/requests", headers=alice_headers)).status_code == 403
            assert (await client.get("/api/v1/auth/users", headers=alice_headers)).status_code == 403
            assert (await client.get("/api/v1/ai/tts/voices", headers=alice_headers)).status_code == 403
            assert (await client.get("/api/v1/ai/news/on-air", headers=alice_headers)).status_code == 200
            assert (await client.post("/api/v1/ai/news/completed", headers=alice_headers, json={})).status_code == 403
            assert (
                await client.put(
                    "/api/v1/ai/tts/voice",
                    headers=alice_headers,
                    json={"voice_id": "EXAVITQu4vr4xnSDxMaL"},
                )
            ).status_code == 403

            # Listener general knowledge / casual NOVA chat must NOT flood the Admin Panel inbox
            gk_chat = await client.post(
                "/api/v1/ai/chat",
                headers=alice_headers,
                json={"prompt": "tell me about computers", "session_id": "dashboard"},
            )
            assert gk_chat.status_code == 200
            gk_payload = gk_chat.json()
            assert gk_payload["data"]["listener_mode"] is True
            assert gk_payload["data"]["forwarded_to_admin"] is False
            assert gk_payload["data"]["request_id"] is None

            followup_gk = await client.post(
                "/api/v1/ai/chat",
                headers=alice_headers,
                json={"prompt": "yess explain aout computers", "session_id": "dashboard"},
            )
            assert followup_gk.status_code == 200
            assert followup_gk.json()["data"]["forwarded_to_admin"] is False

            # Listener chats with NOVA asking to play a song -> safe listener mode forwards query to Admin Panel!
            nova_chat = await client.post(
                "/api/v1/ai/chat",
                headers=alice_headers,
                json={"prompt": "Please play Shady song", "session_id": "dashboard"},
            )
            assert nova_chat.status_code == 200
            nova_payload = nova_chat.json()
            assert nova_payload["data"]["listener_mode"] is True
            assert nova_payload["data"]["forwarded_to_admin"] is True
            assert nova_payload["data"]["executed_actions"] == []

            # Listener can also submit a direct request and read her own queries
            direct_req = await client.post(
                "/api/v1/requests",
                headers=alice_headers,
                json={"query_text": "Play something energetic next!", "requested_song": "Shady"},
            )
            assert direct_req.status_code == 201
            my_reqs = await client.get("/api/v1/requests/my", headers=alice_headers)
            assert my_reqs.status_code == 200
            assert len(my_reqs.json()) == 2

            # Duplicate email rejected cleanly
            dup = await client.post(
                "/api/v1/auth/register",
                json={"email": "alice.listener@example.com", "password": "Password123!"},
            )
            assert dup.status_code == 409

            # Refresh & change-password flow
            refreshed = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": alice_tokens["refresh_token"]},
            )
            assert refreshed.status_code == 200

            assert (
                await client.post(
                    "/api/v1/auth/change-password",
                    headers=alice_headers,
                    json={"current_password": "WrongPassword!", "new_password": "NewPassword456!"},
                )
            ).status_code == 400

            assert (
                await client.post(
                    "/api/v1/auth/change-password",
                    headers=alice_headers,
                    json={"current_password": "Password123!", "new_password": "NewPassword456!"},
                )
            ).status_code == 200

            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": "alice.listener@example.com", "password": "Password123!"},
                )
            ).status_code == 401

            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": "alice.listener@example.com", "password": "NewPassword456!"},
                )
            ).status_code == 200

            # Admin login, view all listener queries with auto-matched songs, and solve request!
            admin_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@radiopilot.local", "password": "AdminPass123!"},
            )
            assert admin_login.status_code == 200
            admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
            admin_me = (await client.get("/api/v1/auth/me", headers=admin_headers)).json()
            assert (await client.get("/api/v1/ai/tts/voices", headers=admin_headers)).status_code == 200
            set_voice = await client.put(
                "/api/v1/ai/tts/voice",
                headers=admin_headers,
                json={"voice_id": "EXAVITQu4vr4xnSDxMaL"},
            )
            assert set_voice.status_code == 200
            assert set_voice.json()["active_voice_id"] == "EXAVITQu4vr4xnSDxMaL"
            reset_voice = await client.put("/api/v1/ai/tts/voice", headers=admin_headers, json={"voice_id": "system"})
            assert reset_voice.status_code == 200
            assert reset_voice.json()["active_voice_id"] == "system"

            admin_inbox = await client.get("/api/v1/requests?status=pending", headers=admin_headers)
            assert admin_inbox.status_code == 200
            inbox_items = admin_inbox.json()
            assert len(inbox_items) == 2
            shady_req = next(item for item in inbox_items if item["source"] == "nova_chat")
            assert any(s["id"] == seeded_song_id for s in shady_req["suggested_songs"])

            # Admin resolves Alice's NOVA query by queuing the matched song
            solved = await client.post(
                f"/api/v1/requests/{shady_req['id']}/resolve",
                headers=admin_headers,
                json={"action": "queue_song", "song_id": seeded_song_id, "admin_reply": "Added Shady for you!"},
            )
            assert solved.status_code == 200
            assert solved.json()["status"] == "solved"
            assert solved.json()["resolved_song_id"] == seeded_song_id

            # Song is now placed at the TOP of the station queue (index 0, ahead of already-queued tracks) and Alice sees the solution!
            station_after = (await client.get("/api/v1/station/status", headers=alice_headers)).json()
            assert [track["id"] for track in station_after["queue"][:2]] == [seeded_song_id, existing_queued_id]

            alice_after = (await client.get("/api/v1/requests/my", headers=alice_headers)).json()
            solved_item = next(item for item in alice_after if item["id"] == shady_req["id"])
            assert solved_item["status"] == "solved"
            assert solved_item["admin_reply"] == "Added Shady for you!"

            # Admin creates another user, disables Alice, prevents self-disable/delete
            bob_create = await client.post(
                "/api/v1/auth/users",
                headers=admin_headers,
                json={"email": "bob@radiopilot.local", "password": "BobPassword123!", "role": "producer"},
            )
            assert bob_create.status_code == 201
            bob_id = bob_create.json()["id"]

            assert (
                await client.patch(
                    f"/api/v1/auth/users/{alice_id}",
                    headers=admin_headers,
                    json={"is_active": False},
                )
            ).status_code == 200

            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": "alice.listener@example.com", "password": "NewPassword456!"},
                )
            ).status_code == 403

            assert (
                await client.patch(
                    f"/api/v1/auth/users/{admin_me['id']}",
                    headers=admin_headers,
                    json={"is_active": False},
                )
            ).status_code == 400

            assert (
                await client.delete(
                    f"/api/v1/auth/users/{admin_me['id']}",
                    headers=admin_headers,
                )
            ).status_code == 400

            assert (await client.delete(f"/api/v1/auth/users/{bob_id}", headers=admin_headers)).status_code == 204
    finally:
        await playback_controller.clear_queue()
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_listener_catalog_and_realtime_delete_broadcast() -> None:
    """Listeners can browse the read-only catalog and receive real-time WS events when admins delete tracks."""
    from websocket.manager import manager

    class _SpyWebSocket:
        def __init__(self) -> None:
            self.messages: list[dict] = []

        async def accept(self) -> None:
            return None

        async def send_json(self, payload: dict) -> None:
            self.messages.append(payload)

    await playback_controller.clear_queue()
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
        song_a = Song(title="Starlight", artist="Muse", genre="Alt Rock", file_path="/tmp/starlight.mp3", duration_seconds=240.0)
        song_b = Song(title="Midnight City", artist="M83", genre="Synthpop", file_path="/tmp/midnight.mp3", duration_seconds=243.0)
        seed_session.add_all([song_a, song_b])
        await seed_session.commit()
        await seed_session.refresh(song_a)
        await seed_session.refresh(song_b)
        song_a_id, song_b_id = song_a.id, song_b.id

    async def override_get_session():
        async with session_factory() as session:
            yield session

    spy_ws = _SpyWebSocket()
    await manager.connect(spy_ws)  # type: ignore[arg-type]
    app.dependency_overrides[get_session] = override_get_session
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/api/v1/library/catalog")).status_code == 401

            reg = await client.post(
                "/api/v1/auth/register",
                json={"email": "listener.catalog@example.com", "password": "Password123!"},
            )
            assert reg.status_code == 201
            listener_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

            # Listener can view catalog without file_path, search, and cannot mutate/delete
            catalog_res = await client.get("/api/v1/library/catalog", headers=listener_headers)
            assert catalog_res.status_code == 200
            catalog = catalog_res.json()
            assert {item["id"] for item in catalog} == {song_a_id, song_b_id}
            assert all("file_path" not in item for item in catalog)

            filtered_res = await client.get("/api/v1/library/catalog?q=Midnight", headers=listener_headers)
            assert filtered_res.status_code == 200
            assert [item["id"] for item in filtered_res.json()] == [song_b_id]

            assert (await client.get("/api/v1/library/songs", headers=listener_headers)).status_code == 403
            assert (await client.delete(f"/api/v1/library/songs/{song_a_id}", headers=listener_headers)).status_code == 403
            assert (await client.delete("/api/v1/library/songs", headers=listener_headers)).status_code == 403

            # Admin deletes one song -> WebSocket manager broadcasts real-time library_updated and catalog shrinks
            admin_login = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@radiopilot.local", "password": "AdminPass123!"},
            )
            assert admin_login.status_code == 200
            admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

            del_res = await client.delete(f"/api/v1/library/songs/{song_a_id}", headers=admin_headers)
            assert del_res.status_code == 204
            assert any(
                msg.get("type") == "library_updated" and msg.get("action") == "deleted" and msg.get("song_id") == song_a_id
                for msg in spy_ws.messages
            )

            catalog_after = (await client.get("/api/v1/library/catalog", headers=listener_headers)).json()
            assert [item["id"] for item in catalog_after] == [song_b_id]
    finally:
        await manager.disconnect(spy_ws)  # type: ignore[arg-type]
        await playback_controller.clear_queue()
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()

"""Tests for advanced RJ AI Chat Studio, LLM Gateway, and Nova Autonomous Station Actions."""

import json
import pytest
from agents.llm_gateway import LLMGateway, _extract_text_tool_calls, strip_tool_markup
from repositories.ai import AIRepository
from models.entities import AIConversation, Song
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from models.entities import Base
from tools.nova_tools import detect_direct_station_intent, find_matching_song, find_matching_songs


@pytest.mark.asyncio
async def test_llm_gateway_offline_fallback() -> None:
    """When offline or empty messages, fallback delivers intelligent guidance."""
    gateway = LLMGateway()
    resp = gateway._offline_response([{"role": "user", "content": "How do I create a playlist?"}])
    assert "playlist" in resp.lower()

    resp_general = gateway._offline_response([{"role": "user", "content": "What is the speed of light?"}])
    assert "RJ AI" in resp_general


@pytest.mark.asyncio
async def test_nova_song_matching() -> None:
    """Nova can match songs in English and Hindi transliteration."""
    sample_songs = [
        Song(id=1, title="Shady - RaagWorld", artist="Cheema Y - RaagWorld", file_path="/app/media/s1.mp3"),
        Song(id=2, title="Yaari On Top", artist="Sumit Goswami", file_path="/app/media/s2.mp3"),
        Song(id=3, title="Tension", artist="Dhanda Nyoliwala", file_path="/app/media/s3.mp3"),
    ]
    # English title match
    s1 = find_matching_song("Shady", sample_songs)
    assert s1 is not None and s1.id == 1

    # Artist match
    s2 = find_matching_song("Sumit Goswami", sample_songs)
    assert s2 is not None and s2.id == 2

    # Hindi transliteration match ("शेडी" -> "shady")
    s3 = find_matching_song("शेडी", sample_songs)
    assert s3 is not None and s3.id == 1


@pytest.mark.asyncio
async def test_nova_direct_intent_detection() -> None:
    """Nova directly detects common station commands for instant execution."""
    assert detect_direct_station_intent("start autopilot") == ("set_autopilot", {"enabled": True})
    assert detect_direct_station_intent("manual mode") == ("set_autopilot", {"enabled": False})
    assert detect_direct_station_intent("pause music") == ("control_playback", {"action": "pause"})
    assert detect_direct_station_intent("skip") == ("control_playback", {"action": "skip"})
    assert detect_direct_station_intent("volume 75") == ("set_volume", {"level": 75})
    assert detect_direct_station_intent("station status") == ("get_station_status", {})
    assert detect_direct_station_intent("play Shady") == ("play_song", {"song_query": "shady"})


@pytest.mark.asyncio
async def test_chat_history_repository() -> None:
    """Test persisting, retrieving, and clearing conversation history."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = AIRepository(session)

        # Add messages
        await repo.add_message(AIConversation(session_id="test_sess", role="user", content="Hello RJ!"))
        await repo.add_message(AIConversation(session_id="test_sess", role="assistant", content="Hello! How can I assist?"))

        # Retrieve
        history = await repo.recent_messages("test_sess", limit=10)
        assert len(history) == 2
        assert history[0].role == "user"
        assert history[1].role == "assistant"

        # Clear
        deleted = await repo.clear_messages("test_sess")
        assert deleted == 2

        # Verify empty
        cleared = await repo.recent_messages("test_sess", limit=10)
        assert len(cleared) == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_xml_tool_call_extraction_and_markup_stripping() -> None:
    """Leaked Qwen-style <tool_call> XML blocks are parsed cleanly and never shown raw to users."""
    leaked = (
        "<tool_call>\n"
        "<function=add_song_to_playlist>\n"
        "<parameter=playlist_name_or_id>\nCheema Y\n</parameter>\n"
        "<parameter=song_query>\nCartel - RaagWorld\n</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    calls = _extract_text_tool_calls(leaked)
    assert calls == [
        ("add_song_to_playlist", {"playlist_name_or_id": "Cheema Y", "song_query": "Cartel - RaagWorld"})
    ]
    assert strip_tool_markup(leaked) == ""
    assert strip_tool_markup(f"Done!\n{leaked}") == "Done!"


@pytest.mark.asyncio
async def test_nova_batch_artist_match_and_add_all() -> None:
    """Adding all songs matching an artist in one tool call populates every matching track."""
    from models.entities import Playlist
    from repositories.radio import RadioRepository
    from tools.nova_tools import execute_nova_tool

    sample_songs = [
        Song(id=1, title="Shady - RaagWorld", artist="Cheema Y - RaagWorld", file_path="/app/media/s1.mp3"),
        Song(id=2, title="Cartel - RaagWorld", artist="Cheema Y - RaagWorld", file_path="/app/media/s2.mp3"),
        Song(id=3, title="Tension", artist="Dhanda Nyoliwala", file_path="/app/media/s3.mp3"),
    ]
    matches = find_matching_songs("Cheema Y", sample_songs)
    assert [s.id for s in matches] == [1, 2]

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        for title, artist, fp in [
            ("Shady - RaagWorld", "Cheema Y - RaagWorld", "/tmp/c1.mp3"),
            ("Cartel - RaagWorld", "Cheema Y - RaagWorld", "/tmp/c2.mp3"),
            ("Tension", "Dhanda Nyoliwala", "/tmp/d1.mp3"),
        ]:
            await repo.add_song(Song(title=title, artist=artist, file_path=fp))
        pl = await repo.add_playlist(Playlist(name="Cheema Y"))

        res = await execute_nova_tool(
            "add_song_to_playlist",
            {"playlist_name_or_id": "Cheema Y", "song_query": "Cheema Y", "add_all": True},
            session,
        )
        assert res["status"] == "added"
        assert set(res["added_songs"]) == {"Shady - RaagWorld", "Cartel - RaagWorld"}
        updated = await repo.get_playlist(pl.id)
        assert len(updated.items) == 2

    await engine.dispose()


@pytest.mark.asyncio
async def test_complete_agent_turn_executes_xml_and_never_leaks_markup(monkeypatch) -> None:
    """When a model leaks <tool_call> XML, complete_agent_turn executes it and returns clean text."""
    from core.config import settings
    import httpx

    monkeypatch.setattr(settings, "litellm_api_key", "gsk_test_key")
    monkeypatch.setattr(settings, "litellm_model", "groq/qwen/qwen3.8-27b")

    responses = [
        {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": (
                        "<tool_call>\n<function=add_song_to_playlist>\n"
                        "<parameter=playlist_name_or_id>\nCheema Y\n</parameter>\n"
                        "<parameter=song_query>\nCartel - RaagWorld\n</parameter>\n"
                        "</function>\n</tool_call>"
                    ),
                }
            }]
        },
        {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Added 'Cartel - RaagWorld' to playlist 'Cheema Y'!",
                }
            }]
        },
    ]
    seen_payloads: list[dict] = []

    class FakeResp:
        def __init__(self, body: dict) -> None:
            self.status_code = 200
            self._body = body
            self.text = ""
        def json(self) -> dict:
            return self._body

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def post(self, url, headers=None, json=None):
            seen_payloads.append(json)
            return FakeResp(responses.pop(0))

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    executed: list[tuple[str, dict]] = []
    async def fake_exec(name: str, args: dict) -> dict:
        executed.append((name, args))
        return {"status": "added", "message": "Added 'Cartel - RaagWorld' to playlist 'Cheema Y'."}

    reply, model, actions = await LLMGateway().complete_agent_turn(
        "You are NOVA",
        [{"role": "user", "content": "add cartel"}],
        tools=[{"type": "function", "function": {"name": "add_song_to_playlist", "parameters": {}}}],
        tool_executor=fake_exec,
    )
    assert len(executed) == 1
    assert executed[0][0] == "add_song_to_playlist"
    assert executed[0][1]["song_query"] == "Cartel - RaagWorld"
    assert "<tool_call" not in reply
    assert "Cartel - RaagWorld" in reply
    # Tools remained available on turn 2 too!
    assert "tools" in seen_payloads[0]
    assert "tools" in seen_payloads[1]


@pytest.mark.asyncio
async def test_elevenlabs_tts_service_status_caching_and_errors(monkeypatch) -> None:
    """ElevenLabsTTSService checks config, caches MP3 audio, and maps HTTP failures safely."""
    from core.config import settings
    from schemas.ai import TTSRequest
    from services.tts import ElevenLabsTTSService, TTSError
    import httpx

    service = ElevenLabsTTSService()
    monkeypatch.setattr(settings, "elevenlabs_api_key", "")
    monkeypatch.setattr(settings, "elevenlabs_voice_id", "")
    assert service.status().configured is False
    assert service.status().provider == "browser"

    with pytest.raises(TTSError) as exc_info:
        await service.synthesize(TTSRequest(text="Hello listeners!"))
    assert exc_info.value.status_code == 503

    monkeypatch.setattr(settings, "elevenlabs_api_key", "sk_test_secret")
    monkeypatch.setattr(settings, "elevenlabs_model_id", "eleven_flash_v2_5")
    assert service.status().configured is True
    assert service.status().provider == "browser"
    assert service.status().active_voice_id == "system"

    calls: list[tuple[str, dict]] = []

    class FakeTTSResp:
        def __init__(self, status_code: int, content: bytes = b"MP3AUDIO", body: dict | None = None) -> None:
            self.status_code = status_code
            self.content = content
            self._body = body or {}
        def json(self) -> dict:
            return self._body

    class FakeTTSClient:
        def __init__(self, *args, **kwargs) -> None:
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def post(self, url, headers=None, json=None):
            calls.append((url, json or {}))
            return FakeTTSResp(200, b"ID3-SARAH-AUDIO")

    monkeypatch.setattr(httpx, "AsyncClient", FakeTTSClient)

    # Sarah voice synthesizes cleanly and caches identical requests
    req = TTSRequest(text="Welcome to RadioPilot AI!", voice_id="EXAVITQu4vr4xnSDxMaL")
    first = await service.synthesize(req)
    second = await service.synthesize(req)
    assert first == b"ID3-SARAH-AUDIO"
    assert second == b"ID3-SARAH-AUDIO"
    assert len(calls) == 1
    assert "EXAVITQu4vr4xnSDxMaL" in calls[0][0]
    assert calls[0][1]["voice_settings"]["speed"] == 1.08

    # Only Sarah is listed as an ElevenLabs preset (Laura removed)
    listed = await service.list_voices()
    assert [v["name"] for v in listed] == ["Sarah"]

    # System mode and unsupported voices (including Laura) are rejected on backend TTS endpoint
    with pytest.raises(TTSError) as sys_voice:
        await service.synthesize(TTSRequest(text="Test", voice_id="system"))
    assert sys_voice.value.status_code == 422

    with pytest.raises(TTSError) as bad_voice:
        await service.synthesize(TTSRequest(text="Test", voice_id="FGY2WhTYpPnrIDTdsKH5"))
    assert bad_voice.value.status_code == 422


def test_sanitize_nova_reply_strips_intro_headers_emojis_and_dashes() -> None:
    """NOVA replies speak directly without presenter headings, emojis, or decorative dashes."""
    from agents.llm_gateway import sanitize_nova_reply

    raw_intro = (
        '🎙️ RJ NOVA का 1-मिनट का इंट्रो (अब चल रहा है!):\n\n'
        '"नमस्ते दोस्तों! 🌟 मैं हूँ आपकी उत्साही RJ NOVA — RadioPilot AI पर आपका स्वागत है -- '
        'चलिए शुरू करते हैं आज का 1-मिनट का सफर! ✨ (मुस्कुराते हुए)"'
    )
    cleaned = sanitize_nova_reply(raw_intro)
    assert "इंट्रो" not in cleaned
    assert "अब चल रहा है" not in cleaned
    assert "मुस्कुराते" not in cleaned
    assert "🎙" not in cleaned
    assert "🌟" not in cleaned
    assert "✨" not in cleaned
    assert "—" not in cleaned
    assert "--" not in cleaned
    assert "1-मिनट" not in cleaned
    assert "1 मिनट" in cleaned
    assert "RJ NOVA" not in cleaned
    assert "मैं हूँ आपकी उत्साही NOVA," in cleaned
    assert cleaned.startswith("नमस्ते दोस्तों!")
    assert not cleaned.startswith('"') and not cleaned.endswith('"')

    # Useful punctuation, times, percentages, and quoted song names remain intact
    status_sample = sanitize_nova_reply("📻 **Station Status:**\n• On Air: 'Cartel - RaagWorld'\n• Volume: **80%** at 10:30 AM")
    assert "📻" not in status_sample
    assert "**" not in status_sample
    assert "•" not in status_sample
    assert "'Cartel - RaagWorld'" in status_sample
    assert "80%" in status_sample
    assert "10:30 AM" in status_sample

    # Garbled Hindi spellings and mixed-script half-Hindi/half-English tokens are repaired cleanly
    corrupted = sanitize_nova_reply("बीजेडपी, चत्तीसगढ़ और चहattisgarh में आज बड़ा अपडेट है और गानाplay शुरू हो गया!")
    assert "बीजेडपी" not in corrupted
    assert "बीजेपी" in corrupted
    assert "चत्तीसगढ़" not in corrupted
    assert "छत्तीसगढ़" in corrupted
    assert "चहattisgarh" not in corrupted
    assert "Chhattisgarh" in corrupted
    assert "गाना play" in corrupted

    # Masculine first-person Hindi leaks are converted cleanly to feminine NOVA grammar
    masc = sanitize_nova_reply(
        "मैं अभी खोज कर लाता हूँ! अगर आप चाहते हैं तो मैं अभी चेक कर रहा हूँ और जोड़ दूंगा। "
        "मैं बताऊँगा, आपका दोस्त NOVA हमेशा तैयार था, और मुझे लगता है वह गाना बजाता है।"
    )
    assert "लाती हूँ" in masc
    assert "लाता हूँ" not in masc
    assert "कर रही हूँ" in masc
    assert "जोड़ दूँगी" in masc
    assert "बताऊँगी" in masc
    assert "आपकी दोस्त NOVA" in masc
    assert "तैयार थी" in masc
    # Non-first-person grammar must remain untouched
    assert "आप चाहते हैं" in masc
    assert "मुझे लगता है" in masc
    assert "बजाता है" in masc


@pytest.mark.asyncio
async def test_nova_matches_spaced_artist_variants_and_populates_playlist() -> None:
    """Queries like 'Sidhu Moosewala' match 'Sidhu Moose Wala' in search, create_playlist, and add_song_to_playlist."""
    from repositories.radio import RadioRepository
    from tools.nova_tools import execute_nova_tool

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        await repo.add_song(Song(title="So High (mp3.pm)", artist="Sidhu Moose Wala", file_path="/tmp/sh.mp3"))
        await repo.add_song(Song(title="East Side Flow (mp3.pm)", artist="Sidhu Moose Wala", file_path="/tmp/esf.aac"))
        await repo.add_song(Song(title="Hero - RaagWorld", artist="Navaan Sandhu", file_path="/tmp/h.mp3"))

        lib_res = await execute_nova_tool("list_library", {"query": "Sidhu Moosewala"}, session)
        assert lib_res["count"] == 2

        created = await execute_nova_tool(
            "create_playlist",
            {"name": "SMW", "song_queries": ["Sidhu Moosewala"], "add_all": True},
            session,
        )
        assert created["status"] == "created"
        assert created["added_count"] == 2
        assert len(created["added_songs"]) == 2
        pl = await repo.get_playlist(created["playlist_id"])
        assert {item.song.title for item in pl.items} == {"So High (mp3.pm)", "East Side Flow (mp3.pm)"}

    await engine.dispose()


@pytest.mark.asyncio
async def test_nova_exclusion_playlist_and_phonetic_artist_matching() -> None:
    """create_playlist, add_song_to_playlist, and list_library support exclude_artists with phonetic variants like niyoliwala."""
    from repositories.radio import RadioRepository
    from tools.nova_tools import execute_nova_tool

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        repo = RadioRepository(session)
        await repo.add_song(Song(title="Cartel - RaagWorld", artist="Cheema Y, Gur Sidhu - RaagWorld", file_path="/tmp/c.mp3"))
        await repo.add_song(Song(title="So High (mp3.pm)", artist="Sidhu Moose Wala", file_path="/tmp/sh.mp3"))
        await repo.add_song(Song(title="Panjab - RaagWorld", artist="Arjan Dhillon - RaagWorld", file_path="/tmp/ad.mp3"))
        await repo.add_song(Song(title="Russian Bandana", artist="Dhanda Nyoliwala - RaagWorld", file_path="/tmp/dn.mp3"))
        await repo.add_song(Song(title="Hero - RaagWorld", artist="Navaan Sandhu - RaagWorld", file_path="/tmp/ns.mp3"))
        await repo.add_song(Song(title="Bairan", artist="Shiva Choudhary - RaagWorld", file_path="/tmp/sc.mp3"))

        excluded = ["cheema y", "sidhu moosewala", "arjan dhillon", "dhanda niyoliwala"]

        lib_res = await execute_nova_tool("list_library", {"exclude_artists": excluded}, session)
        assert lib_res["count"] == 2
        assert {s["title"] for s in lib_res["songs"]} == {"Hero - RaagWorld", "Bairan"}
        assert "Found 2" in lib_res["message"]

        created = await execute_nova_tool(
            "create_playlist",
            {"name": "Test 4", "exclude_artists": excluded},
            session,
        )
        assert created["status"] == "created"
        assert created["added_count"] == 2
        pl = await repo.get_playlist(created["playlist_id"])
        assert {item.song.title for item in pl.items} == {"Hero - RaagWorld", "Bairan"}

        empty_pl = await execute_nova_tool("create_playlist", {"name": "Target Mix"}, session)
        added = await execute_nova_tool(
            "add_song_to_playlist",
            {"playlist_name_or_id": "Target Mix", "exclude_artists": ", ".join(excluded)},
            session,
        )
        assert added["status"] == "added"
        assert added["added_count"] == 2
        target = await repo.get_playlist(empty_pl["playlist_id"])
        assert {item.song.title for item in target.items} == {"Hero - RaagWorld", "Bairan"}

    await engine.dispose()


@pytest.mark.asyncio
async def test_llm_gateway_cascades_past_empty_reasoning_response(monkeypatch) -> None:
    """When the primary model burns tokens leaving empty content or hits 429, LLMGateway cascades instead of returning 'Completed list_library.'"""
    from agents.llm_gateway import LLMGateway, GROQ_FALLBACK_MODELS
    from core.config import settings
    import httpx

    monkeypatch.setattr(settings, "litellm_api_key", "gsk_test_key")
    monkeypatch.setattr(settings, "litellm_model", "groq/openai/gpt-oss-120b")
    monkeypatch.setattr(
        "agents.llm_gateway.GROQ_FALLBACK_MODELS",
        ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"],
    )

    calls: list[dict] = []
    responses = [
        # Model 1 turn 1: lists library
        (200, {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "list_library", "arguments": '{"query": ""}'},
                    }],
                }
            }]
        }),
        # Model 1 turn 2: empty reasoning exhaustion (previously triggered "Completed list_library.")
        (200, {
            "choices": [{
                "message": {"role": "assistant", "content": "", "reasoning": "ran out"},
                "finish_reason": "length",
            }]
        }),
        # Fallback model completes cleanly with action + natural reply
        (200, {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Playlist Test 4 bana di hai!",
                }
            }]
        }),
    ]

    class FakeResp:
        def __init__(self, status_code: int, body: dict) -> None:
            self.status_code = status_code
            self._body = body
            self.text = json.dumps(body)
        def json(self) -> dict:
            return self._body

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def post(self, url, headers=None, json=None):
            calls.append(json)
            code, body = responses.pop(0)
            return FakeResp(code, body)

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    async def fake_exec(name: str, args: dict) -> dict:
        return {"status": "success", "count": 62, "songs": [{"id": i, "title": f"Song {i}", "artist": "Artist"} for i in range(25)]}

    reply, model, actions = await LLMGateway().complete_agent_turn(
        "You are NOVA",
        [{"role": "user", "content": "create playlist Test 4"}],
        tools=[{"type": "function", "function": {"name": "list_library", "parameters": {}}}],
        tool_executor=fake_exec,
    )
    assert model == "groq/qwen/qwen3.8-27b"
    assert "Completed list_library" not in reply
    assert "Playlist Test 4 bana di hai!" in reply
    assert calls[0].get("reasoning_effort") == "low"
    assert calls[0].get("max_tokens") == 1536
    assert "reasoning_effort" not in calls[2]

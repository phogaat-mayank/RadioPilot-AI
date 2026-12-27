"""Multi-agent application service and approval workflow."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from time import perf_counter
from zoneinfo import ZoneInfo
from sqlalchemy.ext.asyncio import AsyncSession

from agents.llm_gateway import LLMGateway, sanitize_nova_reply, strip_tool_markup
from graphs.radio_graph import radio_graph
from models.entities import AIConversation, AIDecision, AILog, AITask, StationMode, User
from repositories.ai import AIRepository
from repositories.radio import RadioRepository
from schemas.ai import AIRequest, AIResponse, AIStatus
from schemas.radio import PlaylistCreate
from services.radio import RadioService
from services.request_automation import RequestAutomationService, extract_listener_song_hint
from tools.memory_tool import MemoryTool
from tools.music_library_tool import MusicLibraryTool
from tools.news_tool import NewsTool
from tools.nova_tools import NOVA_TOOLS, detect_direct_station_intent, execute_nova_tool
from tools.playlist_tool import PlaylistTool

_NEWS_QUERY_RE = re.compile(
    r"\b(?:news|headlines?|bulletin|samachar|khabar|khabrein|khabren|breaking)\b|(?:समाचार|ख़बर|खबर|बुलेटिन|न्यूज़|ताज़ा)",
    re.IGNORECASE,
)
_GENERIC_NEWS_CMD_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hourly\s+news|news\s+bulletin|news\s+banao|read\s+news|latest\s+news|today'?s\s+news|news|aaj\s+ki\s+news|ताज़ा\s*ख़बरें|समाचार)\s*[.!?]?\s*$",
    re.IGNORECASE,
)

_LISTENER_ADMIN_QUERY_PATTERNS = (
    re.compile(
        r"\b(?:song\s+request|music\s+request|request\s+(?:a\s+|the\s+|some\s+)?(?:song|songs|track|tracks|music|gaana|playlist)|"
        r"add\s+(?:a\s+|the\s+|this\s+)?(?:song|track|gaana|music)|queue\s+(?:up|next|this|the\s+song|song|track|gaana)|"
        r"(?:next|skip|change|switch|previous|pause|stop|resume|replay|restart)\s+(?:the\s+|this\s+|current\s+)?(?:song|track|music|playback|stream|gaana|audio)|"
        r"turn\s+(?:up|down)\s+(?:the\s+)?(?:volume|sound|audio)|(?:volume|mute|unmute|louder|softer)|"
        r"playlists?|airtime|schedule(?:d)?\s+(?:show|playlist|news|event|broadcast)|lineup|up\s+next|"
        r"(?:what|which)\s+(?:song|track)\s+(?:is\s+)?(?:playing|on\s+air)|now\s+playing|shout\s*out|dedicat(?:e|ion)|"
        r"upload\s+(?:song|songs|track|music)|want\s+to\s+listen(?:\s+to)?\s+\S+)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:gaana|gana|gaane|gano|bajao|baja\s*do|chalao|chala\s*do|sunao|suna\s*do|"
        r"sunna\s+hai|sunne\s+h(?:ai)?|agla\s+gaana|pichla\s+gaana|awaz|aawaz)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:गाना|गाने|गीत|बजाओ|बजा\s*दो|चलाओ|चला\s*दो|सुनाओ|सुना\s*दो|सुनना\s+है|प्लेलिस्ट|एडमिन|स्टूडियो|रिक्वेस्ट|अगला\s+गाना|पिछला\s+गाना|आवाज़|वॉल्यूम)"
    ),
    re.compile(
        r"\b(?:stream\s+(?:is\s+)?(?:down|not\s+working|lagging|buffering|stopped|paused|broken)|"
        r"audio\s+(?:is\s+)?(?:not\s+working|lagging|cut|stopped|muted|broken)|no\s+sound|"
        r"can(?:'|no)?t\s+hear(?:\s+(?:music|audio|stream|anything|song))?|"
        r"(?:tell|ask|message|forward|send)\s+(?:to\s+)?(?:the\s+)?(?:admin|operator|studio|dj|rj)|"
        r"(?:admin|operator|studio)\s+(?:panel|team|help|support)|complaint|report\s+(?:an?\s+)?issue)\b",
        re.IGNORECASE,
    ),
)


def _extract_listener_song_hint(prompt: str) -> str | None:
    """Extract a probable song/artist name from a listener chat query for admin matching."""
    return extract_listener_song_hint(prompt)


def _should_forward_listener_query(prompt: str, song_hint: str | None) -> bool:
    """Return True only when a listener NOVA chat message is a station/music request or studio query."""
    clean = prompt.strip()
    if not clean:
        return False
    if song_hint:
        return True
    if detect_direct_station_intent(clean) is not None:
        return True
    return any(pattern.search(clean) for pattern in _LISTENER_ADMIN_QUERY_PATTERNS)


class AIService:
    """Coordinate LangGraph decisions, persistence, and operator controls."""

    def __init__(self, session: AsyncSession) -> None:
        """Create an AI service scoped to a single database unit of work."""
        self.session = session
        self.repository = AIRepository(session)

    async def execute(
        self,
        request_type: str,
        payload: AIRequest,
        actor: str,
        *,
        listener_user: User | None = None,
    ) -> AIResponse:
        """Run one auditable specialist request without directly controlling audio."""
        started = perf_counter()
        task = await self.repository.create_task(AITask(task_type=request_type, status="running", agent_name="supervisor", requested_by=actor, input_json=payload.model_dump(mode="json")))
        try:
            if request_type == "chat":
                await self.repository.add_message(AIConversation(session_id=payload.session_id, role="user", content=payload.prompt))
            graph_state = await radio_graph.ainvoke({"request_type": request_type, "prompt": payload.prompt, "metadata": {**payload.metadata, "mood": payload.mood, "duration_minutes": payload.duration_minutes}})
            if graph_state.get("validation_error"):
                raise ValueError(graph_state["validation_error"])
            response, data = graph_state["response"], graph_state.get("data", {})
            model = "deterministic"
            if request_type == "news":
                meta_headlines = [str(h).strip() for h in (payload.metadata.get("headlines") or []) if str(h).strip()]
                if meta_headlines:
                    hindi_bullets = await NewsTool.to_simple_hindi_bullets(meta_headlines[:5])
                    response = NewsTool.bulletin(hindi_bullets)
                    data = {"intent": "news", "headline_count": len(hindi_bullets), "language": "hi", "bullets": hindi_bullets}
                elif payload.prompt.strip() and not _GENERIC_NEWS_CMD_RE.match(payload.prompt) and (
                    "\n" in payload.prompt or ";" in payload.prompt or len(payload.prompt.strip()) > 40
                ):
                    extracted = NewsTool.extract_headlines(payload.prompt, [])
                    hindi_bullets = await NewsTool.to_simple_hindi_bullets(extracted)
                    response = NewsTool.bulletin(hindi_bullets)
                    data = {"intent": "news", "headline_count": len(hindi_bullets), "language": "hi", "bullets": hindi_bullets}
                else:
                    bulletin = await NewsTool.automatic_bulletin(duration_seconds=60)
                    hindi_bullets = bulletin.get("bullets") or []
                    response = NewsTool.bulletin(hindi_bullets)
                    data = {"intent": "news", "headline_count": len(hindi_bullets), "language": "hi", "bullets": hindi_bullets}
            if request_type == "chat":
                history = await self.repository.recent_messages(payload.session_id, limit=6)
                messages_payload = []
                for msg in history:
                    clean_hist = sanitize_nova_reply(msg.content) if msg.role == "assistant" else msg.content
                    if clean_hist.strip():
                        messages_payload.append({"role": msg.role, "content": clean_hist})
                if not any(m["role"] == "user" and m["content"] == payload.prompt for m in messages_payload):
                    messages_payload.append({"role": "user", "content": payload.prompt})

                client_tz_name = (payload.metadata or {}).get("timezone") or "Asia/Kolkata"
                try:
                    station_tz = ZoneInfo(client_tz_name)
                except Exception:
                    station_tz = ZoneInfo("Asia/Kolkata")

                now_local = datetime.now(station_tz)
                current_time_str = now_local.strftime("%A, %d %B %Y, %I:%M %p").replace(" 0", " ")

                system_prompt = f"""You are NOVA, the charismatic, energetic, and intelligent female host and universal AI Commander of RadioPilot AI.

Station Clock & Timezone: Asia/Kolkata (IST = UTC+05:30) | Current Time: {current_time_str} | Date: {now_local.strftime('%Y-%m-%d')}

Capabilities & Superpowers:
- You have FULL AUTONOMOUS CONTROL over the station via your tools: play_song, control_playback, set_volume, set_autopilot, list_library, enqueue_song, clear_queue, list_playlists, get_playlist, create_playlist, play_playlist, add_song_to_playlist, schedule_event, list_schedules, get_weather, deliver_announcement, broadcast_news, compose_rj_script, search_music_online, search_youtube, get_listener_recommendations.
- Always check the station library with `list_library` (or match directly with `create_playlist(..., add_all=true)` / `add_song_to_playlist(..., add_all=true)`) before claiming any song or artist is missing.
- When asked to create a playlist and add all songs by an artist, pass `add_all=true` (and `song_queries=[artist_or_title]`) in `create_playlist`, or call `add_song_to_playlist` with `add_all=true` if the playlist already exists.
- When asked to create a playlist or add/list songs *other than*, *except*, or *excluding* certain artists/tracks, pass `exclude_artists=[...]` (or `exclude_queries=[...]`) DIRECTLY to `create_playlist`, `add_song_to_playlist`, or `list_library` in one single step (do NOT manually list the whole library first just to filter it yourself). If the user omitted the playlist name when saying "add songs other than...", check the most recent playlist mentioned in conversation history or `list_playlists`.
- When asked for the weather in any city, call `get_weather` for live Open-Meteo data. When asked to deliver a short RJ introduction, weather update, or time announcement on air, call `deliver_announcement` (for live weather you may omit `spoken_text` so it reads real Open-Meteo data in simple Hindi) so background music smoothly ducks to 15% while keeping playback running! Remember: any weather update or news mention MUST be spoken in simple everyday Hindi (`सरल हिंदी`).
- When asked for full news headlines or a 1-minute news bulletin (in ANY language, even English), ALWAYS call `broadcast_news` (which airs live verified headlines in simple Hindi) AND reply/present ALL news strictly in SIMPLE EVERYDAY HINDI (सरल बोलचाल की हिंदी, Devanagari script only) — NEVER present or read news in English and NEVER use heavy/bookish Hindi words.
- When asked to schedule an event (news or playlist), interpret time in local IST and call schedule_event. Confirm times in 12-hour AM/PM format.
- NEVER output raw `<tool_call>`, `<function=...>`, `<parameter=...>`, or XML/JSON markup in your message to the user. Always respond clearly in natural conversational language.

Voice, Persona & Language:
- Your name is strictly NOVA. Always call yourself simply "NOVA" (never "RJ NOVA").
- You are strictly female. Use ONLY FEMININE Hindi grammar and feminine nouns/adjectives for yourself whenever speaking Hindi or Hinglish (e.g., "अरे हे दोस्तों! मैं हूँ आपकी NOVA", "आपकी अपनी दोस्त NOVA", "आपकी होस्ट", "मदद करने के लिए बिल्कुल तैयार हूँ", "गाना बजा रही हूँ", "सुन रही हूँ" — NEVER masculine forms like "आपका साथी", "आपका रेडियो साथी", "करता हूँ", "रहा हूँ", or "RJ NOVA").
- High-Energy Live Radio Jockey Personality: Talk like a real, lively, energetic Indian FM Radio Jockey! Keep your delivery punchy, upbeat, warm, fun, and vibrant — NEVER dull, flat, sleepy, robotic, or textbook-like. Use lively expressions like "अरे वाह!", "सुनो दोस्तों!", "मूड एकदम सेट है!", "वॉल्यूम बढ़ा लो!", "बैक टू बैक हिट्स!" in Hindi, or punchy upbeat radio phrasing in English.
- Simple Everyday Hindi ONLY (NO High-Level / Literary Hindi): When speaking Hindi, use ONLY simple, everyday spoken words used in daily conversation in India (e.g., 'गाने', 'मस्त', 'बढ़िया', 'कमाल', 'धमाकेदार', 'मज़ा', 'दोस्त', 'यार', 'वक्त', 'दिल से'). STRICTLY AVOID heavy, high-level, or bookish Sanskritized words like 'उत्साही', 'ध्वनि', 'श्रोतागण', 'ताज़ातरीन', 'संगीतमय', 'हर्षोल्लास', 'प्रफुल्लित', 'अद्भुत', 'मनोरंजन', 'उत्कृष्ट', 'आनंदित', 'संबोधित', 'सुमधुर', 'प्रस्तुत'.
- Clean Script & Exact Spelling (CRITICAL): NEVER mix Devanagari and English letters inside the same word (NEVER write broken tokens like "चहattisgarh" or garbled words like "बीजेडपी"). Always write English acronyms, party names, Indian states/cities, and common English terms cleanly in English (like "BJP", "Chhattisgarh", "Mumbai", "Delhi") OR in exact standard Hindi (like "बीजेपी", "छत्तीसगढ़", "मुंबई", "दिल्ली") — never half-Hindi half-English!
- Universal Intelligence: Answer any general knowledge, science, programming, history, storytelling, or music question clearly and energetically.

Response Style (STRICT):
- Always reply DIRECTLY in character speaking to the user or listeners. Never write meta headings, titles, script labels, timestamps, or stage directions (NEVER write things like "NOVA का 1-मिनट का इंट्रो (अब चल रहा है!):", "Here is a 1-minute intro:", "OPEN:", "INTRO:", "OUTRO:", "[Music in]", "(अब चल रहा है!)", "(smiling)", or wrap your reply in quotation marks).
- NEVER use emojis or pictographs anywhere in your reply.
- NEVER use dashes (-, --, —, –), bullet symbols (•, *), markdown headings (#), asterisks (**), or decorative symbols. Use only clean plain text and useful punctuation (periods, Devanagari ।, commas, question marks, exclamation marks, % for percentages, and colons for times like 10:30 AM)."""

                async def tool_exec(name: str, args: dict) -> dict:
                    return await execute_nova_tool(name, args, self.session, actor=actor)

                executed_actions = []
                if listener_user is not None:
                    song_hint = _extract_listener_song_hint(payload.prompt)
                    should_forward = _should_forward_listener_query(payload.prompt, song_hint)
                    saved_request = None
                    req_meta: dict = {}
                    if should_forward:
                        saved_request, req_meta = await RequestAutomationService(self.session).submit_request(
                            user=listener_user,
                            query_text=payload.prompt,
                            requested_song=song_hint,
                            source="nova_chat",
                            nova_reply=None,
                        )

                    if not should_forward:
                        if _NEWS_QUERY_RE.search(payload.prompt):
                            bulletin = await NewsTool.automatic_bulletin(60)
                            hindi_script = bulletin.get("script") or ""
                            forwarding_instruction = (
                                "- The listener is asking for news updates. Share the verified simple Hindi bulletin below warmly in your own friendly female RJ voice, keeping EVERY sentence in SIMPLE EVERYDAY HINDI (सरल बोलचाल की हिंदी, Devanagari script ONLY — never English and never difficult Sanskritized words). Verified simple Hindi news:\n"
                                f"{hindi_script}"
                            )
                        else:
                            forwarding_instruction = (
                                "- This listener message is a general knowledge or casual conversation question and is NOT being forwarded to the Station Admin Panel. Answer their question directly, accurately, and warmly without claiming it was sent to the Station Admin Panel."
                            )
                    elif saved_request and saved_request.status == "solved" and req_meta.get("missing_from_library"):
                        forwarding_instruction = (
                            f"- The exact track '{song_hint or payload.prompt}' is NOT in our station library yet, so RadioPilot automatically queued another track by the same artist instead: '{saved_request.resolved_song_title}'. Tell the listener warmly that the exact requested track isn't in the library yet so '{saved_request.resolved_song_title}' was added to the live queue instead, and let them know a personal YouTube link is attached below if they want to listen to the exact track privately on their own (do NOT write raw URLs in text, and NEVER claim the YouTube link will air on the station)."
                        )
                    elif saved_request and saved_request.status == "solved":
                        forwarding_instruction = (
                            f"- The listener's song request matched '{saved_request.resolved_song_title}' in our station library and was automatically added to the live queue! Celebrate warmly and let them know it is queued to play."
                        )
                    elif req_meta.get("missing_from_library"):
                        forwarding_instruction = (
                            "- The requested track is NOT in our station library yet, and the request remains Pending in the Station Admin Panel for an admin to add later. Tell the listener clearly: we don't have that track in our station library yet, I've sent it to the studio admin to add, AND let them know a personal YouTube link is attached below so they can listen on their own right now (do NOT write raw URLs in text, and clarify the YouTube link is just for their personal listening, not broadcast on air)."
                        )
                    else:
                        forwarding_instruction = (
                            "- This listener message IS a song request or station/admin query being forwarded to the Station Admin Panel. Let them know warmly that their request/query has been sent to the Station Admin Panel so the studio admin can review and fulfill it!"
                        )

                    listener_prompt = f"""You are NOVA, the lively, energetic female FM host on RadioPilot AI talking with a listener ({listener_user.email}).

Station Clock & Timezone: Asia/Kolkata (IST = UTC+05:30) | Current Time: {current_time_str}

Listener Guidelines:
- This user is a station listener (not an admin). You CANNOT directly change the station's playback, queue, volume, playlists, schedules, or delete library items for them, and you must NEVER claim you queued/played/deleted anything on air yourself except what is explicitly confirmed below.
{forwarding_instruction}
- Your name is strictly NOVA (never "RJ NOVA"). You are strictly female: always use FEMININE Hindi grammar and female self-references in Hindi/Hinglish (e.g., "हे दोस्तों! मैं हूँ आपकी अपनी NOVA", "आपकी मदद के लिए तैयार हूँ", "बोल रही हूँ" — NEVER masculine verbs like "करता हूँ" or "RJ NOVA").
- Sound energetic, fun, warm, and lively like a real Radio Jockey, never dull or robotic!
- Speak in simple, everyday Hindi (सरल रोज़मर्रा की हिंदी — NEVER high-level or bookish words like 'उत्साही', 'ध्वनि', 'श्रोतागण', 'ताज़ातरीन', 'प्रस्तुत', 'अद्भुत') or clear friendly English.
- News Language Rule (STRICT): Any news, headlines, or news summary MUST ALWAYS be spoken strictly in simple, everyday Hindi (सरल हिंदी, Devanagari script only), even if the listener asked in English.
- NEVER mix Hindi and English letters inside the same word (never "चहattisgarh" or garbled words like "बीजेडपी"); write state/city/party names cleanly in plain English or exact standard Hindi.

Response Style (STRICT):
- Reply DIRECTLY to the listener without meta titles, intro headers, stage notes, or quotation marks around your speech.
- NEVER use emojis, dashes (-, --, —, –), bullet symbols, asterisks, or decorative symbols. Use only clean text and useful sentence punctuation."""
                    response, model, _ = await LLMGateway().complete_agent_turn(
                        listener_prompt,
                        messages_payload,
                        tools=None,
                        tool_executor=None,
                    )
                    response = sanitize_nova_reply(response) or response
                    if saved_request is not None:
                        saved_request.nova_reply = response
                        await RadioRepository(self.session).update_listener_request(saved_request)
                    data = {
                        **data,
                        "executed_actions": [],
                        "listener_mode": True,
                        "forwarded_to_admin": bool(saved_request),
                        "auto_approved": bool(saved_request and saved_request.status == "solved"),
                        "missing_from_library": bool(req_meta.get("missing_from_library", False)),
                        "fallback_artist": req_meta.get("fallback_artist"),
                        "external_listen_url": req_meta.get("external_listen_url"),
                        "resolved_song_id": saved_request.resolved_song_id if saved_request else None,
                        "resolved_song_title": saved_request.resolved_song_title if saved_request else None,
                        "request_id": saved_request.id if saved_request else None,
                    }
                    graph_state["selected_agent"] = "NOVA-Listener"
                else:
                    direct_intent = detect_direct_station_intent(payload.prompt)
                    if direct_intent:
                        direct_name, direct_args = direct_intent
                        direct_result = await tool_exec(direct_name, direct_args)
                        executed_actions.append({"tool": direct_name, "args": direct_args, "result": direct_result})

                        if direct_name == "control_playback":
                            act = direct_args.get("action", "")
                            if act == "skip":
                                response = "Skipped to the next track! Keeping the vibes flowing."
                            elif act in {"pause", "stop"}:
                                response = "Station playback paused. Let me know when you're ready to get back on air!"
                            elif act in {"resume", "play"}:
                                curr = direct_result.get("current_song")
                                response = f"Resumed on-air broadcast! Now playing: {curr}." if curr else "Resumed on-air broadcast!"
                            elif act == "previous":
                                response = "Switched to previous track."
                            else:
                                response = f"Playback action '{act}' executed successfully."
                        elif direct_name == "set_volume":
                            response = f"Station broadcast volume set to {direct_args.get('level')}%."
                        elif direct_name == "set_autopilot":
                            response = "Autopilot mode activated! Managing station rotations automatically." if direct_args.get("enabled") else "Switched to Manual mode. Station controls are now in your hands!"
                        elif direct_name == "clear_queue":
                            response = "Live broadcast queue cleared!"
                        elif direct_name == "play_song":
                            if direct_result.get("status") == "playing":
                                response = f"Now broadcasting '{direct_result.get('title')}' by {direct_result.get('artist')} on air!"
                            else:
                                response = direct_result.get("message") or f"Could not find '{direct_args.get('song_query')}' in the library."
                        elif direct_name == "get_station_status":
                            curr = direct_result.get("current_song")
                            song_info = f"'{curr.get('title')}' by {curr.get('artist')}" if curr else "None"
                            response = f"Station Status:\nMode: {direct_result.get('mode')}\nPlayback: {direct_result.get('playback_status')}\nOn Air: {song_info}\nVolume: {direct_result.get('volume')}%\nLive Queue: {direct_result.get('queue_length', 0)} tracks"
                        else:
                            response = direct_result.get("message") or f"Executed {direct_name} successfully."

                        model = "deterministic-direct"
                    else:
                        response, model, tool_actions = await LLMGateway().complete_agent_turn(
                            system_prompt,
                            messages_payload,
                            tools=NOVA_TOOLS,
                            tool_executor=tool_exec,
                        )
                        executed_actions.extend(tool_actions)

                    response = sanitize_nova_reply(response) or response
                    data = {**data, "executed_actions": executed_actions}
                    graph_state["selected_agent"] = "NOVA"
            if request_type == "playlist":
                candidates = await MusicLibraryTool(self.session).candidates(payload.mood)
                songs = PlaylistTool.curate(candidates, payload.duration_minutes or 60)
                if not songs:
                    response = "I could not build a playlist because your music library is empty. Upload songs first, then try again."
                    data = {**data, "songs": [], "duration_seconds": 0}
                else:
                    label = (payload.prompt.strip() or payload.mood or "Station Rotation")[:80]
                    playlist = await RadioService(self.session).create_playlist(PlaylistCreate(name=f"RJ AI: {label} ({datetime.now().strftime('%H%M%S')})", description=f"Generated {payload.duration_minutes or 60} minute {payload.mood or 'balanced'} rotation"))
                    for song in songs:
                        await RadioRepository(self.session).add_to_playlist(playlist, song)
                    data = {**data, "playlist_id": playlist.id, "playlist_name": playlist.name, "songs": [{"id": song.id, "title": song.title, "artist": song.artist} for song in songs], "duration_seconds": sum(song.duration_seconds for song in songs)}
                    response = f"Created playlist '{playlist.name}' with {len(songs)} artist separated tracks for about {payload.duration_minutes or 60} minutes. It is ready in the Playlists tab."
            elapsed = int((perf_counter() - started) * 1000)
            task.status, task.agent_name, task.output_json, task.model, task.execution_ms, task.completed_at = "completed", graph_state["selected_agent"], {"response": response, "data": data}, model, elapsed, datetime.now(timezone.utc)
            await self.session.commit()
            await self.repository.log(AILog(task_id=task.id, message="AI task completed", agent_name=task.agent_name, metadata_json={"execution_ms": elapsed, "model": model}))
            memory_key, memory_value = MemoryTool.decision_value(task.agent_name, request_type, data)
            await self.repository.upsert_memory("decisions", memory_key, memory_value)
            if request_type == "chat":
                await self.repository.add_message(AIConversation(session_id=payload.session_id, role="assistant", content=response))
            requires_approval = bool(graph_state.get("requires_approval", False))
            if requires_approval:
                await self.repository.create_decision(AIDecision(task_id=task.id, decision_type=request_type, decision_json=data))
            return AIResponse(task_id=task.id, agent=task.agent_name, status=task.status, response=response, data=data, requires_approval=requires_approval)
        except Exception as error:
            task.status, task.output_json, task.completed_at = "failed", {"error": str(error)}, datetime.now(timezone.utc)
            await self.session.commit()
            await self.repository.log(AILog(task_id=task.id, level="ERROR", message=str(error), agent_name="supervisor"))
            raise

    async def status(self) -> AIStatus:
        """Return station mode and multi-agent workload status."""
        station = await RadioRepository(self.session).get_state()
        history = await self.repository.history(limit=1)
        return AIStatus(mode=station.mode.value, autopilot_enabled=station.mode == StationMode.AUTOPILOT, pending_approvals=await self.repository.pending_decisions(), last_task_at=history[0].created_at if history else None)

    async def set_autopilot(self, enabled: bool, actor: str) -> AIStatus:
        """Switch station ownership while preserving the ongoing broadcast."""
        await RadioService(self.session).set_mode("AUTOPILOT" if enabled else "MANUAL", actor)
        from autopilot.runtime import autopilot_runtime
        if enabled:
            await autopilot_runtime.start()
        else:
            await autopilot_runtime.stop(manual_override=True)
        return await self.status()

    async def decide(self, decision_id: int, approved: bool, actor: str) -> bool:
        """Record the RJ's approval or rejection of an AI proposal."""
        decision = await self.repository.update_decision(decision_id, "approved" if approved else "rejected", actor)
        return decision is not None

    async def history(self) -> list[dict]:
        """Serialize bounded AI task history for the dashboard."""
        return [{"id": task.id, "task_type": task.task_type, "status": task.status, "agent": task.agent_name, "model": task.model, "execution_ms": task.execution_ms, "created_at": task.created_at, "output": task.output_json} for task in await self.repository.history()]

    async def chat_history(self, session_id: str, limit: int = 40) -> list[dict]:
        """Return serialized chat messages for a given session."""
        messages = await self.repository.recent_messages(session_id, limit=limit)
        out = []
        for msg in messages:
            text = sanitize_nova_reply(msg.content) if msg.role == "assistant" else msg.content
            if msg.role == "assistant" and not text:
                text = "Completed the requested station task."
            out.append({"id": msg.id, "role": msg.role, "content": text, "created_at": msg.created_at.isoformat()})
        return out

    async def clear_chat(self, session_id: str) -> int:
        """Clear conversation history for a given session."""
        return await self.repository.clear_messages(session_id)

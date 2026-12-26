"""Configurable automated moderation, smart artist fallback, and personal listen links for listener requests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import re
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.entities import AIMemory, AuditLog, ListenerRequest, Song, User
from playback.controller import playback_controller
from repositories.ai import AIRepository
from repositories.radio import RadioRepository
from schemas.radio import ListenerRequestOut, RequestApprovalSettings, SongOut
from services.radio import RadioService
from tools.music_discovery_tool import MusicDiscoveryTool
from tools.nova_tools import _collapse_alnum, clean_search_term, detect_direct_station_intent, find_matching_songs
from tools.youtube_tool import YouTubeTool
from websocket.manager import manager

AUTO_APPROVAL_NAMESPACE = "station_settings"
AUTO_APPROVAL_KEY = "request_approval"
REQUEST_META_NAMESPACE = "request_meta"
AUTO_MODERATOR_ACTOR = "auto_moderator"

NON_SONG_HINT_TERMS = {
    "a game", "game", "games", "chess", "cricket", "football", "ludo",
    "riddle", "joke", "quiz", "about", "me out", "with me", "fair",
}

_UNSAFE_CONTENT_RE = re.compile(
    r"\b(?:fuck(?:ing|ed|er)?|shit|bitch|asshole|bastard|dick|porn|nsfw|nude|kill\s+yourself|"
    r"hate\s+speech|slur|hack|exploit|drop\s+table|select\s+\*)\b|<script|javascript:",
    re.IGNORECASE,
)

_NON_SONG_MODERATION_RE = re.compile(
    r"\b(?:stream\s+(?:is\s+)?(?:down|not\s+working|lagging|buffering|stopped|paused|broken)|"
    r"audio\s+(?:is\s+)?(?:not\s+working|lagging|cut|stopped|muted|broken)|no\s+sound|"
    r"can(?:'|no)?t\s+hear|complaint|report\s+(?:an?\s+)?issue|"
    r"(?:pause|stop|skip|restart)\s+(?:the\s+|this\s+|current\s+)?(?:stream|playback|music|audio)|"
    r"turn\s+(?:up|down)\s+(?:the\s+)?(?:volume|sound)|mute|unmute|"
    r"when\s+is\s+(?:the\s+)?(?:next\s+)?news)\b",
    re.IGNORECASE,
)

_QUESTION_START_RE = re.compile(
    r"^(?:what|which|when|where|why|how|who|can|could|would|should|is|are|do|does|did|will)\b",
    re.IGNORECASE,
)

_REQUEST_FILLER_RE = re.compile(
    r"\b(?:please|plz|pls|kindly|now|next|soon|fast|for\s+me|on\s+air|buddy|bro|brother|mate|yaar|kripya)\b",
    re.IGNORECASE,
)


def extract_listener_song_hint(prompt: str) -> str | None:
    """Extract a probable song/artist name from a listener message."""
    direct = detect_direct_station_intent(prompt)
    if direct and direct[0] == "play_song":
        hint = str(direct[1].get("song_query") or "").strip()
        if hint and hint.lower() not in NON_SONG_HINT_TERMS:
            return hint[:255]
    patterns = (
        r"(?:play|request|queue|dedicate|listen to|bajao|chalao|baja do|sunao)\s+(?:song|track|gaana|the song)?\s*[:\"']?([a-z0-9\u0900-\u097F][a-z0-9\u0900-\u097F\s\-&']{1,100})",
        r"([a-z0-9\u0900-\u097F][a-z0-9\u0900-\u097F\s\-&']{1,80})\s+(?:song|gaana|track)\s+(?:play|bajao|chalao|request)",
    )
    for pattern in patterns:
        match = re.search(pattern, prompt, flags=re.IGNORECASE)
        if match:
            candidate = re.sub(r"\s+", " ", match.group(1)).strip(" .?!\"'")
            if len(candidate) >= 2 and candidate.lower() not in NON_SONG_HINT_TERMS:
                return candidate[:255]
    return None


def _is_safe_song_request(query_text: str, requested_song: str | None) -> bool:
    """Reject abusive payloads, technical complaints, and studio control overrides from auto-queueing."""
    combined = f"{query_text} {requested_song or ''}".strip()
    if not combined:
        return False
    if any(ord(ch) < 32 and ch not in {"\n", "\r", "\t"} for ch in combined):
        return False
    if _UNSAFE_CONTENT_RE.search(combined):
        return False
    if _NON_SONG_MODERATION_RE.search(query_text):
        return False
    return True


def _resolve_search_hint(query_text: str, requested_song: str | None, source: str) -> str | None:
    """Determine the song lookup hint; avoid matching random words inside general studio questions."""
    if requested_song and requested_song.strip():
        return re.sub(r"\s+", " ", _REQUEST_FILLER_RE.sub(" ", requested_song)).strip(" .?!\"'")[:255] or requested_song.strip()[:255]

    extracted = extract_listener_song_hint(query_text)
    if extracted:
        cleaned = re.sub(r"\s+", " ", _REQUEST_FILLER_RE.sub(" ", extracted)).strip(" .?!\"'")
        return (cleaned or extracted)[:255]

    if source == "nova_chat":
        return None

    clean = query_text.strip()
    if not clean or len(clean) > 80 or "?" in clean or _QUESTION_START_RE.match(clean):
        return None
    cleaned = re.sub(r"\s+", " ", _REQUEST_FILLER_RE.sub(" ", clean)).strip(" .?!\"'")
    return cleaned or clean


def _track_signature(title: str, artist: str) -> tuple[str, str]:
    return (title.strip().lower(), artist.strip().lower())


def _find_artist_in_query(query: str, songs: list[Song]) -> str | None:
    """Detect whether any known station library artist name appears in a missing-song query."""
    cleaned_q = clean_search_term(query) or query.lower()
    collapsed_q = _collapse_alnum(cleaned_q)
    if not cleaned_q and not collapsed_q:
        return None

    candidate_artists: list[str] = []
    seen: set[str] = set()
    for song in songs:
        raw_artist = (song.artist or "").strip()
        if not raw_artist or raw_artist.lower() in {"unknown artist", "unknown"}:
            continue
        # Split multi-artist tags like "Cheema Y, Gur Sidhu - RaagWorld"
        parts = [re.sub(r"\s*-\s*raagworld$", "", p, flags=re.IGNORECASE).strip() for p in re.split(r"[,&/]", raw_artist)]
        for part in [raw_artist, *parts]:
            key = part.lower()
            if len(key) >= 3 and key not in seen:
                seen.add(key)
                candidate_artists.append(part)

    # Prefer longest matching artist name first to avoid partial collisions
    candidate_artists.sort(key=len, reverse=True)
    for artist in candidate_artists:
        a_low = artist.lower()
        a_collapsed = _collapse_alnum(artist)
        if re.search(rf"\b{re.escape(a_low)}\b", cleaned_q):
            return artist
        if len(a_collapsed) >= 5 and a_collapsed in collapsed_q:
            return artist
    return None


def _find_artist_songs(artist_name: str, songs: list[Song]) -> list[Song]:
    """Return all library tracks whose artist field matches artist_name."""
    clean_artist = clean_search_term(artist_name) or artist_name.strip().lower()
    collapsed_artist = _collapse_alnum(clean_artist)
    if not clean_artist and not collapsed_artist:
        return []
    matched: list[Song] = []
    for song in songs:
        s_artist_low = (song.artist or "").lower()
        s_artist_collapsed = _collapse_alnum(s_artist_low)
        if clean_artist in s_artist_low or (len(collapsed_artist) >= 4 and collapsed_artist in s_artist_collapsed):
            matched.append(song)
    return matched


class RequestAutomationService:
    """Manage request auto-approval, smart same-artist fallback, and personal YouTube links."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = RadioRepository(session)

    async def get_settings(self) -> RequestApprovalSettings:
        """Load persisted request approval settings, defaulting to manual admin approval."""
        row = await self.session.scalar(
            select(AIMemory).where(
                AIMemory.namespace == AUTO_APPROVAL_NAMESPACE,
                AIMemory.memory_key == AUTO_APPROVAL_KEY,
            )
        )
        if row and isinstance(row.value_json, dict):
            try:
                return RequestApprovalSettings.model_validate(row.value_json)
            except Exception:
                return RequestApprovalSettings()
        return RequestApprovalSettings()

    async def update_settings(self, payload: RequestApprovalSettings, actor: str) -> RequestApprovalSettings:
        """Persist updated request approval settings, log the change, and process safe pending requests when enabled."""
        previous = await self.get_settings()
        data = payload.model_dump()
        await AIRepository(self.session).upsert_memory(AUTO_APPROVAL_NAMESPACE, AUTO_APPROVAL_KEY, data)
        await RadioService(self.session).log(
            "requests",
            (
                f"Updated listener request auto-approval: "
                f"{'enabled' if payload.auto_approve_enabled else 'disabled'} "
                f"(cooldown={payload.recent_play_cooldown_minutes}m, max_queue={payload.max_queue_depth}, position={payload.queue_position})"
            ),
            actor,
            data,
        )
        if payload.auto_approve_enabled and not previous.auto_approve_enabled:
            await self.process_pending_requests(settings=payload)
        return payload

    async def _discover_artist_online(self, search_hint: str) -> str | None:
        """Lookup track artist via online metadata providers without downloading audio."""
        try:
            results = await asyncio.wait_for(MusicDiscoveryTool().search(search_hint, limit=3), timeout=2.0)
        except Exception:
            return None
        for item in results:
            artist = str(item.get("artist") or "").strip()
            if artist and artist.lower() not in {"unknown artist", "unknown"}:
                return artist
        return None

    async def _resolve_personal_youtube_url(self, search_hint: str) -> str | None:
        """Resolve a personal YouTube watch or search URL for a track absent from the station library."""
        clean = search_hint.strip()
        if not clean:
            return None
        try:
            url, _ = await YouTubeTool().play_url(clean)
            return url
        except Exception:
            return None

    async def _save_request_meta(
        self,
        request_id: int,
        *,
        missing_from_library: bool,
        fallback_artist: str | None = None,
        external_listen_url: str | None = None,
    ) -> dict:
        meta = {
            "missing_from_library": missing_from_library,
            "fallback_artist": fallback_artist,
            "external_listen_url": external_listen_url,
        }
        await AIRepository(self.session).upsert_memory(REQUEST_META_NAMESPACE, f"req-{request_id}", meta)
        return meta

    async def get_request_meta_map(self, request_ids: list[int]) -> dict[int, dict]:
        """Batch load persisted missing-track metadata and personal listen URLs for request IDs."""
        if not request_ids:
            return {}
        keys = [f"req-{rid}" for rid in request_ids]
        rows = (
            await self.session.scalars(
                select(AIMemory).where(
                    AIMemory.namespace == REQUEST_META_NAMESPACE,
                    AIMemory.memory_key.in_(keys),
                )
            )
        ).all()
        out: dict[int, dict] = {}
        for row in rows:
            if row.memory_key.startswith("req-") and isinstance(row.value_json, dict):
                try:
                    rid = int(row.memory_key.removeprefix("req-"))
                    out[rid] = dict(row.value_json)
                except ValueError:
                    continue
        return out

    async def enrich_request_outputs(
        self,
        rows: list[ListenerRequest],
        *,
        include_suggestions: bool = False,
        songs: list[Song] | None = None,
    ) -> list[ListenerRequestOut]:
        """Serialize ListenerRequest rows with optional library suggestions and personal fallback links."""
        meta_map = await self.get_request_meta_map([row.id for row in rows])
        items: list[ListenerRequestOut] = []
        for row in rows:
            meta = meta_map.get(row.id, {})
            out = ListenerRequestOut.model_validate(row, from_attributes=True).model_copy(
                update={
                    "missing_from_library": bool(meta.get("missing_from_library", False)),
                    "fallback_artist": meta.get("fallback_artist"),
                    "external_listen_url": meta.get("external_listen_url"),
                }
            )
            if include_suggestions and row.status == "pending" and songs:
                search_hint = (row.requested_song or row.query_text or "").strip()
                if search_hint:
                    matched = find_matching_songs(search_hint, songs)[:5]
                    if not matched and meta.get("fallback_artist"):
                        matched = _find_artist_songs(str(meta["fallback_artist"]), songs)[:5]
                    out = out.model_copy(
                        update={"suggested_songs": [SongOut.model_validate(s, from_attributes=True) for s in matched]}
                    )
            items.append(out)
        return items

    async def _is_recently_played(self, song: Song, cooldown_minutes: int, now: datetime) -> bool:
        """Return True if the song played within the configured cooldown window."""
        if cooldown_minutes <= 0:
            return False
        last_played_at = await self.repository.get_last_played_at(song.id)
        if last_played_at is None:
            return False
        if last_played_at.tzinfo is None:
            last_played_at = last_played_at.replace(tzinfo=timezone.utc)
        cutoff = now - timedelta(minutes=cooldown_minutes)
        return last_played_at >= cutoff

    async def _filter_eligible_candidate(
        self,
        pool: list[Song],
        settings: RequestApprovalSettings,
    ) -> Song | None:
        """Pick the first song from pool that is not playing, top-queued, or recently played."""
        if not pool:
            return None

        ctrl_state = await playback_controller.state()
        live_queue = list(ctrl_state["queue"])
        queued_ids = {item.id for item in live_queue}
        queued_sigs = {_track_signature(item.title, item.artist) for item in live_queue}
        queue_full = len(live_queue) >= settings.max_queue_depth

        current_song = ctrl_state.get("current_song")
        is_active_playback = ctrl_state.get("status") in {"playing", "paused"}
        current_id = current_song.id if (current_song is not None and is_active_playback) else None
        current_sig = (
            _track_signature(current_song.title, current_song.artist)
            if (current_song is not None and is_active_playback)
            else None
        )
        top_queue_id = live_queue[0].id if live_queue else None
        top_queue_sig = _track_signature(live_queue[0].title, live_queue[0].artist) if live_queue else None

        now = datetime.now(timezone.utc)
        for candidate in pool:
            cand_sig = _track_signature(candidate.title, candidate.artist)
            if candidate.id == current_id or (current_sig is not None and cand_sig == current_sig):
                continue

            already_in_queue = candidate.id in queued_ids or cand_sig in queued_sigs
            if already_in_queue:
                # Allow promoting a song buried deeper in Autopilot rotation, but block duplicate top-of-queue requests
                is_at_front = candidate.id == top_queue_id or (top_queue_sig is not None and cand_sig == top_queue_sig)
                if settings.queue_position != "next" or is_at_front:
                    continue
            elif queue_full:
                continue

            if await self._is_recently_played(candidate, settings.recent_play_cooldown_minutes, now):
                continue
            return candidate
        return None

    async def _evaluate_request_tracks(
        self,
        *,
        search_hint: str,
        settings: RequestApprovalSettings,
        is_safe: bool,
    ) -> tuple[Song | None, bool, str | None, str | None]:
        """Evaluate direct match, smart same-artist library fallback, and personal YouTube link.

        Returns (selected_song, missing_from_library, fallback_artist, external_listen_url).
        """
        songs = list(await self.repository.list_songs())
        matches = find_matching_songs(search_hint, songs) if songs else []

        if matches:
            if not (settings.auto_approve_enabled and is_safe):
                return None, False, None, None
            raw_hint = search_hint.strip().lower()
            cleaned_hint = clean_search_term(search_hint)
            exact_title_matches = [
                song for song in matches
                if song.title.strip().lower() == raw_hint
                or (cleaned_hint and clean_search_term(song.title) == cleaned_hint)
            ]
            pool = exact_title_matches if exact_title_matches else matches
            selected = await self._filter_eligible_candidate(pool, settings)
            return selected, False, None, None

        # Exact song is absent from the station library -> prepare personal YouTube link & check same-artist fallback
        external_url = await self._resolve_personal_youtube_url(search_hint)
        artist_name = _find_artist_in_query(search_hint, songs) if songs else None
        if artist_name is None and songs:
            artist_name = await self._discover_artist_online(search_hint)

        fallback_song: Song | None = None
        if artist_name and songs and settings.auto_approve_enabled and is_safe:
            artist_songs = _find_artist_songs(artist_name, songs)
            fallback_song = await self._filter_eligible_candidate(artist_songs, settings)

        return fallback_song, True, (fallback_song.artist if fallback_song else artist_name), external_url

    async def _approve_request_row(
        self,
        row: ListenerRequest,
        selected_song: Song,
        settings: RequestApprovalSettings,
        *,
        missing_from_library: bool = False,
        requested_hint: str | None = None,
    ) -> ListenerRequest:
        """Queue an eligible track (direct or same-artist fallback) and mark the request solved."""
        front = settings.queue_position == "next"
        await RadioService(self.session).enqueue_song(
            selected_song.id,
            AUTO_MODERATOR_ACTOR,
            front=front,
        )
        placement = "top of the live queue (up next)" if front else "live queue"
        row.status = "solved"
        row.resolved_song_id = selected_song.id
        row.resolved_song_title = f"{selected_song.title} — {selected_song.artist}"
        row.resolved_by = AUTO_MODERATOR_ACTOR
        row.resolved_at = datetime.now(timezone.utc)
        if missing_from_library and requested_hint:
            row.admin_reply = (
                f"'{requested_hint}' isn't in our library yet, so I auto-queued '{selected_song.title}' by {selected_song.artist} instead!"
            )
        else:
            row.admin_reply = f"Auto-approved! Added '{selected_song.title}' by {selected_song.artist} to the {placement}."
        updated = await self.repository.update_listener_request(row)
        self.session.add(
            AuditLog(
                category="requests",
                message=(
                    f"Auto-queued same-artist fallback '{selected_song.title}' for missing '{requested_hint}' ({row.user_email})"
                    if missing_from_library and requested_hint
                    else f"Auto-queued '{selected_song.title}' for listener {row.user_email}"
                ),
                actor=AUTO_MODERATOR_ACTOR,
                details={
                    "request_id": updated.id,
                    "song_id": selected_song.id,
                    "source": updated.source,
                    "missing_from_library": missing_from_library,
                },
            )
        )
        await self.session.commit()
        return updated

    async def process_pending_requests(
        self,
        *,
        settings: RequestApprovalSettings | None = None,
    ) -> int:
        """Evaluate existing pending requests when Auto-Queue is turned on, oldest first."""
        active_settings = settings or await self.get_settings()
        if not active_settings.auto_approve_enabled:
            return 0
        pending = list(await self.repository.list_listener_requests(status_filter="pending", limit=100))
        approved_count = 0
        for row in reversed(pending):
            if not _is_safe_song_request(row.query_text, row.requested_song):
                continue
            search_hint = _resolve_search_hint(row.query_text, row.requested_song, row.source)
            if not search_hint:
                continue
            selected_song, missing, fallback_artist, external_url = await self._evaluate_request_tracks(
                search_hint=search_hint,
                settings=active_settings,
                is_safe=True,
            )
            if missing and external_url:
                await self._save_request_meta(
                    row.id,
                    missing_from_library=True,
                    fallback_artist=fallback_artist,
                    external_listen_url=external_url,
                )
            if selected_song is None:
                continue
            await self._approve_request_row(
                row,
                selected_song,
                active_settings,
                missing_from_library=missing,
                requested_hint=search_hint,
            )
            approved_count += 1
        return approved_count

    async def submit_request(
        self,
        *,
        user: User,
        query_text: str,
        requested_song: str | None = None,
        source: str = "direct",
        nova_reply: str | None = None,
    ) -> tuple[ListenerRequest, dict]:
        """Persist a listener request with smart artist fallback and personal YouTube link when missing."""
        clean_query = query_text.strip()
        clean_song_hint = requested_song.strip() if requested_song and requested_song.strip() else None

        settings = await self.get_settings()
        is_safe = _is_safe_song_request(clean_query, clean_song_hint)
        search_hint = _resolve_search_hint(clean_query, clean_song_hint, source)

        selected_song: Song | None = None
        missing_from_library = False
        fallback_artist: str | None = None
        external_listen_url: str | None = None

        if search_hint:
            selected_song, missing_from_library, fallback_artist, external_listen_url = await self._evaluate_request_tracks(
                search_hint=search_hint,
                settings=settings,
                is_safe=is_safe,
            )

        row = await self.repository.add_listener_request(
            ListenerRequest(
                user_id=user.id,
                user_email=user.email,
                source=source,
                query_text=clean_query,
                requested_song=clean_song_hint,
                nova_reply=nova_reply,
                status="pending",
            )
        )

        meta: dict = {
            "missing_from_library": missing_from_library,
            "fallback_artist": fallback_artist,
            "external_listen_url": external_listen_url,
        }
        if missing_from_library:
            await self._save_request_meta(
                row.id,
                missing_from_library=True,
                fallback_artist=fallback_artist,
                external_listen_url=external_listen_url,
            )

        if selected_song is not None:
            approved_row = await self._approve_request_row(
                row,
                selected_song,
                settings,
                missing_from_library=missing_from_library,
                requested_hint=search_hint,
            )
            await manager.broadcast({
                "type": "requests_updated",
                "action": "created",
                "request_id": approved_row.id,
                "user_id": user.id,
                "status": approved_row.status,
            })
            return approved_row, meta

        log_prefix = "NOVA query" if source == "nova_chat" else "Listener query"
        self.session.add(
            AuditLog(
                category="requests",
                message=f"{log_prefix} from {user.email}: {clean_query[:80]}",
                actor=user.email,
                details={"request_id": row.id, "source": source, "missing_from_library": missing_from_library},
            )
        )
        await self.session.commit()
        await manager.broadcast({
            "type": "requests_updated",
            "action": "created",
            "request_id": row.id,
            "user_id": user.id,
            "status": row.status,
        })
        return row, meta

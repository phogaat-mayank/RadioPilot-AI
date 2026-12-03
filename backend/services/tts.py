"""ElevenLabs Sarah TTS client with station Default System Voice toggle and caching."""

from collections import OrderedDict
from hashlib import sha256
import logging
import re
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from repositories.ai import AIRepository
from schemas.ai import TTSRequest, TTSStatus

logger = logging.getLogger(__name__)

_ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"
_MAX_CHUNK_CHARS = 2400
_MAX_CACHE_ITEMS = 64

SYSTEM_VOICE_ID = "system"
SARAH_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"

FEMALE_PRESET_VOICES: list[dict[str, Any]] = [
    {
        "voice_id": SARAH_VOICE_ID,
        "name": "Sarah",
        "category": "premade",
        "labels": {"gender": "female", "use_case": "entertainment_tv"},
    },
]
_SUPPORTED_ACTIVE_VOICES = {SYSTEM_VOICE_ID, SARAH_VOICE_ID}


class TTSError(Exception):
    """Raised when backend TTS cannot synthesize audio cleanly."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _split_text_chunks(text: str, limit: int = _MAX_CHUNK_CHARS) -> list[str]:
    """Split long speech scripts at sentence or word boundaries within ElevenLabs limits."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= limit:
        return [cleaned] if cleaned else []

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > limit:
        window = remaining[:limit]
        split_at = max(
            window.rfind(". "),
            window.rfind("! "),
            window.rfind("? "),
            window.rfind("। "),
        )
        if split_at >= limit // 3:
            split_at += 1
        else:
            split_at = window.rfind(" ")
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()

    if remaining:
        chunks.append(remaining)
    return [chunk for chunk in chunks if chunk]


def _extract_error_message(response: httpx.Response) -> str:
    """Safely summarize an upstream ElevenLabs HTTP error without exposing credentials."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, dict) and isinstance(detail.get("message"), str):
            return detail["message"]
        if isinstance(detail, str):
            return detail
        if isinstance(payload.get("message"), str):
            return payload["message"]
    return f"ElevenLabs returned HTTP {response.status_code}"


class ElevenLabsTTSService:
    """Synthesizes female Sarah audio via ElevenLabs alongside Default System Voice."""

    def __init__(self) -> None:
        self._audio_cache: OrderedDict[str, bytes] = OrderedDict()
        self._active_voice_override: str = SYSTEM_VOICE_ID
        self._voice_loaded_from_db: bool = False

    @staticmethod
    def _api_key() -> str:
        return settings.elevenlabs_api_key.strip().strip('"').strip("'")

    @staticmethod
    def _default_model_id() -> str:
        return settings.elevenlabs_model_id.strip().strip('"').strip("'") or "eleven_flash_v2_5"

    async def load_persisted_voice(self, session: AsyncSession) -> None:
        """Load admin-selected voice preference (Default System Voice or Sarah) once per process."""
        if self._voice_loaded_from_db:
            return
        try:
            from sqlalchemy import select
            from models.entities import AIMemory

            row = await session.scalar(
                select(AIMemory).where(AIMemory.namespace == "tts", AIMemory.memory_key == "active_voice")
            )
            if row and isinstance(row.value_json, dict):
                saved = str(row.value_json.get("voice_id") or "").strip()
                self._active_voice_override = SARAH_VOICE_ID if saved == SARAH_VOICE_ID else SYSTEM_VOICE_ID
            self._voice_loaded_from_db = True
        except Exception as error:
            logger.debug("Skipping persisted TTS voice load: %s", error)

    async def set_persisted_voice(self, session: AsyncSession, voice_id: str) -> TTSStatus:
        """Persist the station-wide voice selection (Default System Voice or Sarah)."""
        cleaned = voice_id.strip() or SYSTEM_VOICE_ID
        if cleaned not in _SUPPORTED_ACTIVE_VOICES:
            raise TTSError(422, "Only Default System Voice or Sarah voice is supported.")
        self._active_voice_override = cleaned
        self._voice_loaded_from_db = True
        await AIRepository(session).upsert_memory("tts", "active_voice", {"voice_id": cleaned})
        return self.status()

    def status(self) -> TTSStatus:
        """Return active station voice and ElevenLabs Sarah availability."""
        configured = bool(self._api_key())
        provider = "elevenlabs" if (configured and self._active_voice_override == SARAH_VOICE_ID) else "browser"
        return TTSStatus(
            configured=configured,
            provider=provider,
            model_id=self._default_model_id(),
            has_default_voice=True,
            active_voice_id=self._active_voice_override,
        )

    def _cache_key(self, payload: TTSRequest, voice_id: str, model_id: str) -> str:
        raw = "|".join([
            payload.text.strip(),
            voice_id,
            model_id,
            f"{payload.stability:.2f}",
            f"{payload.similarity_boost:.2f}",
            f"{payload.style:.2f}",
            f"{payload.speed:.2f}",
        ])
        return sha256(raw.encode("utf-8")).hexdigest()

    def _store_cache(self, key: str, audio: bytes) -> None:
        self._audio_cache[key] = audio
        self._audio_cache.move_to_end(key)
        while len(self._audio_cache) > _MAX_CACHE_ITEMS:
            self._audio_cache.popitem(last=False)

    async def _request_elevenlabs_chunks(
        self,
        api_key: str,
        voice_id: str,
        model_id: str,
        chunks: list[str],
        voice_settings: dict[str, Any],
    ) -> bytes:
        url = f"{_ELEVENLABS_BASE_URL}/text-to-speech/{voice_id}?output_format=mp3_44100_128"
        headers = {
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        audio_parts: list[bytes] = []
        async with httpx.AsyncClient(timeout=30.0) as client:
            for chunk in chunks:
                response = await client.post(
                    url,
                    headers=headers,
                    json={
                        "text": chunk,
                        "model_id": model_id,
                        "voice_settings": voice_settings,
                    },
                )
                if response.status_code in {401, 403}:
                    raise TTSError(502, "ElevenLabs authentication failed. Check ELEVENLABS_API_KEY.")
                if response.status_code in {402, 429}:
                    raise TTSError(429, _extract_error_message(response))
                if response.status_code >= 400:
                    raise TTSError(502, _extract_error_message(response))
                if not response.content:
                    raise TTSError(502, "ElevenLabs returned empty audio.")
                audio_parts.append(response.content)
        return audio_parts[0] if len(audio_parts) == 1 else b"".join(audio_parts)

    async def synthesize(self, payload: TTSRequest) -> bytes:
        """Convert text into MP3 audio bytes using ElevenLabs Sarah."""
        api_key = self._api_key()
        if not api_key:
            raise TTSError(503, "ElevenLabs API key is not configured.")

        requested_voice = (payload.voice_id or "").strip()
        effective_voice = requested_voice or self._active_voice_override

        if effective_voice == SYSTEM_VOICE_ID:
            raise TTSError(422, "Default System Voice is active; synthesize locally in browser.")
        if effective_voice != SARAH_VOICE_ID:
            raise TTSError(422, "Only Default System Voice or Sarah voice is supported.")

        model_id = (payload.model_id or "").strip() or self._default_model_id()
        chunks = _split_text_chunks(payload.text)
        if not chunks:
            raise TTSError(422, "Speech text cannot be empty.")

        key = self._cache_key(payload, SARAH_VOICE_ID, model_id)
        cached = self._audio_cache.get(key)
        if cached is not None:
            self._audio_cache.move_to_end(key)
            return cached

        voice_settings: dict[str, Any] = {
            "stability": round(payload.stability, 2),
            "similarity_boost": round(payload.similarity_boost, 2),
            "use_speaker_boost": True,
        }
        if not model_id.startswith("eleven_v4"):
            voice_settings["style"] = round(payload.style, 2)
            voice_settings["speed"] = round(payload.speed, 2)

        try:
            combined = await self._request_elevenlabs_chunks(
                api_key, SARAH_VOICE_ID, model_id, chunks, voice_settings
            )
        except TTSError:
            raise
        except httpx.HTTPError as error:
            logger.warning("ElevenLabs network failure: %s", error)
            raise TTSError(502, "Unable to reach ElevenLabs TTS service.") from error

        self._store_cache(key, combined)
        return combined

    async def list_voices(self) -> list[dict[str, Any]]:
        """Return only Sarah when ElevenLabs API key is configured."""
        if not self._api_key():
            return []
        return [dict(voice) for voice in FEMALE_PRESET_VOICES]


tts_service = ElevenLabsTTSService()

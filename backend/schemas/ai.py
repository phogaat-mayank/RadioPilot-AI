"""Pydantic contracts for the multi-agent AI platform."""

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field

AIAction = Literal["chat", "schedule", "playlist", "script", "news", "ads", "analyze", "autopilot"]


class AIRequest(BaseModel):
    """Generic request accepted by RJ AI and specialist routes."""
    prompt: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(default="default", max_length=80)
    mood: str | None = Field(default=None, max_length=80)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AIResponse(BaseModel):
    """Auditable specialist-agent result."""
    task_id: int
    agent: str
    status: str
    response: str
    data: dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = False


class AIStatus(BaseModel):
    """Operational AI mode and queue summary."""
    mode: str
    autopilot_enabled: bool
    pending_approvals: int
    last_task_at: datetime | None = None


class AIDecisionUpdate(BaseModel):
    """RJ approval or rejection payload."""
    approved: bool


class TTSRequest(BaseModel):
    """Speech synthesis request routed through ElevenLabs."""
    text: str = Field(min_length=1, max_length=4000)
    voice_id: str | None = Field(default=None, max_length=120)
    model_id: str | None = Field(default=None, max_length=120)
    stability: float = Field(default=0.34, ge=0.0, le=1.0)
    similarity_boost: float = Field(default=0.80, ge=0.0, le=1.0)
    style: float = Field(default=0.45, ge=0.0, le=1.0)
    speed: float = Field(default=1.08, ge=0.7, le=1.2)


class TTSVoiceSelect(BaseModel):
    """Admin voice override selection payload (empty string resets to .env default)."""
    voice_id: str = Field(default="", max_length=120)


class TTSStatus(BaseModel):
    """Availability status of backend neural voice synthesis."""
    configured: bool
    provider: Literal["elevenlabs", "browser"]
    model_id: str
    has_default_voice: bool
    active_voice_id: str = ""

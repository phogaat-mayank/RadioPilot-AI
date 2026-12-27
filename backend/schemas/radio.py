"""Typed request and response contracts."""

from datetime import datetime
import re
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RoleName = Literal["admin", "rj", "producer", "viewer", "guest"]


def _normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    if not cleaned or len(cleaned) > 255 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Enter a valid email address")
    return cleaned


class TokenPair(BaseModel):
    """Short-lived access and refresh credentials."""
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshTokenRequest(BaseModel):
    """Refresh token payload."""
    refresh_token: str


class UserOut(BaseModel):
    """Serialized user representation."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    role: str
    is_active: bool
    created_at: Optional[datetime] = None


class LoginRequest(BaseModel):
    """Credential login payload."""
    email: str
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, value: str) -> str:
        return value.strip().lower()


class RegisterRequest(BaseModel):
    """Self-service user registration payload."""
    email: str
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalize_email(value)


class ChangePasswordRequest(BaseModel):
    """Authenticated user password update payload."""
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class AdminUserCreate(BaseModel):
    """Admin-created user account payload."""
    email: str
    password: str = Field(min_length=8, max_length=128)
    role: RoleName = "rj"
    is_active: bool = True

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalize_email(value)


class AdminUserUpdate(BaseModel):
    """Admin update payload for user status and role."""
    role: Optional[RoleName] = None
    is_active: Optional[bool] = None


class SongCreate(BaseModel):
    """Song metadata payload."""
    title: str = Field(min_length=1, max_length=255)
    artist: str = Field(default="Unknown Artist", max_length=255)
    album: Optional[str] = None
    genre: Optional[str] = None
    duration_seconds: float = Field(default=0, ge=0)


class SongOut(SongCreate):
    """Serialized audio asset."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    file_path: str


class CatalogSongOut(SongCreate):
    """Read-only library catalog asset exposed to listeners without server file paths."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: Optional[datetime] = None


class BatchUploadOut(BaseModel):
    """Bulk song upload result including skipped duplicates."""
    uploaded: list[SongOut] = []
    duplicates: list[str] = []
    count: int = 0


class PlaylistCreate(BaseModel):
    """Playlist create payload."""
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    repeat_enabled: bool = False
    shuffle_enabled: bool = False


class PlaylistOut(PlaylistCreate):
    """Serialized playlist summary."""
    model_config = ConfigDict(from_attributes=True)
    id: int


class PlaylistDetail(PlaylistOut):
    """A playlist with its ordered, currently available library songs."""

    songs: list[SongOut] = []


class ReorderPlaylist(BaseModel):
    """Drag-and-drop ordering payload."""
    song_ids: list[int] = Field(min_length=1)


class ScheduleCreate(BaseModel):
    """One-time scheduler payload."""
    name: str
    event_type: Literal["playlist", "advertisement", "jingle", "announcement", "news", "weather", "show"] = "playlist"
    playlist_id: Optional[int] = None
    run_at: datetime
    enabled: bool = True
    metadata_json: dict = Field(default_factory=dict)


class ScheduleOut(ScheduleCreate):
    """Serialized schedule."""
    model_config = ConfigDict(from_attributes=True)
    id: int


class ModeChange(BaseModel):
    """Station mode change request."""
    mode: Literal["AUTOPILOT", "MANUAL"]


class VolumeChange(BaseModel):
    """Volume request."""
    volume: int = Field(ge=0, le=100)


class QueueSong(BaseModel):
    """Queue insertion request."""
    song_id: int


class QueueMove(BaseModel):
    """Live queue reorder request moving an item from one index to another."""
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)
    song_id: Optional[int] = None


class TrackEnded(BaseModel):
    """Browser playback completion token used to prevent duplicate advances."""
    playback_revision: int = Field(ge=1)


EngagementKind = Literal["like", "fire", "upvote"]


class SongEngagementStats(BaseModel):
    """Aggregate listener reaction and upvote counts for one track."""
    likes: int = 0
    fires: int = 0
    upvotes: int = 0
    score: float = 0.0


class ActiveAdOut(BaseModel):
    """Currently airing advertisement spot metadata."""
    id: int
    name: str
    duration_seconds: float
    spot_index: int = 1
    total_spots: int = 1
    break_revision: int = 0
    elapsed_seconds: float = 0.0
    remaining_seconds: float = 0.0


class PlaybackState(BaseModel):
    """Real-time playback state safe for client display."""
    status: str
    mode: str
    volume: int
    crossfade_seconds: float = 3.0
    crossfade_active: bool = False
    ducked: bool = False
    duck_volume: Optional[int] = None
    current_song: Optional[SongOut] = None
    current_position_seconds: float
    playback_revision: int = 0
    news_broadcasting: bool = False
    ad_broadcasting: bool = False
    pending_ad_break: bool = False
    current_ad: Optional[ActiveAdOut] = None
    queue: list[SongOut]
    engagement: dict[int, SongEngagementStats] = Field(default_factory=dict)
    updated_at: datetime


class CrossfadeConfig(BaseModel):
    """Crossfade duration configuration (0 disables, 2.0-3.0 seconds enabled)."""
    seconds: float = Field(ge=0.0, le=3.0)


class DuckingRequest(BaseModel):
    """Manual or announcement ducking state update."""
    enabled: bool
    duck_percent: int = Field(default=15, ge=15, le=30)
    duration_seconds: Optional[float] = Field(default=None, ge=1.0, le=120.0)


class AnnouncementRequest(BaseModel):
    """On-air short spoken RJ announcement delivered over ducked background music."""
    text: str = Field(min_length=2, max_length=1200)
    kind: Literal["rj_intro", "weather", "time", "announcement"] = "announcement"
    duck_percent: int = Field(default=15, ge=15, le=30)
    duration_seconds: Optional[int] = Field(default=None, ge=3, le=90)


class ReactionToggleRequest(BaseModel):
    """Toggle payload for a Like, Fire, or Upvote engagement action."""
    song_id: int
    kind: EngagementKind


class AdvertisementOut(BaseModel):
    """Serialized advertiser audio campaign."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    duration_seconds: float
    active: bool
    created_at: Optional[datetime] = None


class AdvertisementUpdate(BaseModel):
    """Toggle campaign activation or rename an ad spot."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    active: Optional[bool] = None


class AdBreakPlanRequest(BaseModel):
    """Request parameters for Smart Auto-DJ ad-break rotation planning."""
    max_spots: int = Field(default=2, ge=1, le=5)
    max_back_to_back: int = Field(default=1, ge=1, le=3)
    ad_ids: Optional[list[int]] = None


class AdBreakPlanOut(BaseModel):
    """Collision-free planned ad break summary."""
    spots: list[AdvertisementOut] = []
    total_duration_seconds: float = 0.0
    max_back_to_back: int = 1
    warnings: list[str] = []


class RecommendedSongOut(BaseModel):
    """Ranked track recommendation enriched with listener engagement totals."""
    song: SongOut
    likes: int = 0
    fires: int = 0
    upvotes: int = 0
    score: float = 0.0


class EngagementStateOut(BaseModel):
    """Complete engagement snapshot and ranked track recommendations."""
    counts: dict[int, SongEngagementStats] = Field(default_factory=dict)
    user_reactions: dict[int, list[EngagementKind]] = Field(default_factory=dict)
    recommendations: list[RecommendedSongOut] = Field(default_factory=list)


class ReactionToggleOut(BaseModel):
    """Response after toggling a track reaction or upvote."""
    song_id: int
    kind: EngagementKind
    active: bool
    stats: SongEngagementStats
    user_reactions: list[EngagementKind] = Field(default_factory=list)
    station: PlaybackState


class RequestApprovalSettings(BaseModel):
    """Configurable station policy for automated listener song request queueing."""
    auto_approve_enabled: bool = False
    recent_play_cooldown_minutes: int = Field(default=30, ge=0, le=1440)
    max_queue_depth: int = Field(default=50, ge=1, le=100)
    queue_position: Literal["next", "end"] = "next"


class RequestApprovalSettingsUpdate(BaseModel):
    """Partial update payload for automated listener request approval policy."""
    auto_approve_enabled: Optional[bool] = None
    recent_play_cooldown_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    max_queue_depth: Optional[int] = Field(default=None, ge=1, le=100)
    queue_position: Optional[Literal["next", "end"]] = None


class ListenerRequestCreate(BaseModel):
    """User-submitted query or song request sent to the admin studio."""
    query_text: str = Field(min_length=1, max_length=1000)
    requested_song: Optional[str] = Field(default=None, max_length=255)


class ListenerRequestResolve(BaseModel):
    """Admin resolution action on a listener query or song request."""
    action: Literal["queue_song", "play_song", "solve", "dismiss"] = "solve"
    song_id: Optional[int] = None
    admin_reply: Optional[str] = Field(default=None, max_length=1000)


class ListenerRequestOut(BaseModel):
    """Serialized listener query/request with optional admin match suggestions."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    user_email: str
    source: str
    query_text: str
    requested_song: Optional[str] = None
    nova_reply: Optional[str] = None
    status: str
    admin_reply: Optional[str] = None
    resolved_song_id: Optional[int] = None
    resolved_song_title: Optional[str] = None
    resolved_by: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None
    suggested_songs: list[SongOut] = []
    missing_from_library: bool = False
    fallback_artist: Optional[str] = None
    external_listen_url: Optional[str] = None

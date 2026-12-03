"""Repository layer for station resources."""

from datetime import datetime
from collections.abc import Sequence
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from models.entities import (
    ListenerRequest,
    PlaybackHistory,
    Playlist,
    PlaylistSong,
    Schedule,
    Song,
    SongEngagement,
    SystemState,
    User,
)

ENGAGEMENT_WEIGHTS: dict[str, float] = {"like": 2.0, "fire": 3.0, "upvote": 2.5}


def compute_engagement_score(likes: int, fires: int, upvotes: int) -> float:
    """Calculate weighted listener engagement score for rotation and recommendations."""
    return round(
        likes * ENGAGEMENT_WEIGHTS["like"]
        + fires * ENGAGEMENT_WEIGHTS["fire"]
        + upvotes * ENGAGEMENT_WEIGHTS["upvote"],
        2,
    )


class RadioRepository:
    """Encapsulate station persistence queries."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind the repository to one unit-of-work session."""
        self.session = session

    async def find_user(self, email: str) -> User | None:
        """Return a user by e-mail address."""
        return await self.session.scalar(select(User).where(User.email == email.strip().lower()))

    async def get_user(self, user_id: int) -> User | None:
        """Fetch a user by primary key."""
        return await self.session.get(User, user_id)

    async def list_users(self) -> Sequence[User]:
        """Return all registered users ordered by creation id."""
        return (await self.session.scalars(select(User).order_by(User.id.asc()))).all()

    async def count_active_admins(self) -> int:
        """Return the number of currently active admin accounts."""
        from models.entities import UserRole

        stmt = select(func.count(User.id)).where(User.role == UserRole.ADMIN, User.is_active.is_(True))
        return int(await self.session.scalar(stmt) or 0)

    async def add_user(self, user: User) -> User:
        """Persist a user."""
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def update_user(self, user: User) -> User:
        """Commit updates to an existing user."""
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def delete_user(self, user: User) -> None:
        """Delete a user account."""
        await self.session.delete(user)
        await self.session.commit()

    async def list_songs(self, query: str | None = None) -> Sequence[Song]:
        """List songs, optionally filtered by title or artist."""
        statement = select(Song).order_by(Song.created_at.desc())
        if query:
            term = f"%{query}%"
            statement = statement.where((Song.title.ilike(term)) | (Song.artist.ilike(term)))
        return (await self.session.scalars(statement)).all()

    async def get_song(self, song_id: int) -> Song | None:
        """Fetch one song."""
        return await self.session.get(Song, song_id)

    async def find_duplicate_song(self, title: str, artist: str) -> Song | None:
        """Find an existing library song matching title and artist."""
        clean_title = title.strip().lower()
        clean_artist = artist.strip().lower()
        statement = select(Song).where(
            func.lower(func.trim(Song.title)) == clean_title,
            func.lower(func.trim(Song.artist)) == clean_artist,
        )
        existing = await self.session.scalar(statement)
        if existing:
            return existing
        if clean_artist in {"unknown artist", "unknown", ""}:
            return await self.session.scalar(
                select(Song).where(
                    func.lower(func.trim(Song.title)) == clean_title,
                    func.lower(func.trim(Song.artist)).in_(["unknown artist", "unknown", ""]),
                )
            )
        return None

    async def add_song(self, song: Song) -> Song:
        """Persist a song."""
        self.session.add(song)
        await self.session.commit()
        await self.session.refresh(song)
        return song

    async def delete_song(self, song: Song) -> None:
        """Delete a song while retaining historical playback audit records."""
        await self.session.execute(update(PlaybackHistory).where(PlaybackHistory.song_id == song.id).values(song_id=None))
        await self.session.execute(delete(PlaylistSong).where(PlaylistSong.song_id == song.id))
        await self.session.delete(song)
        await self.session.commit()

    async def delete_all_songs(self) -> int:
        """Delete every song from the library while retaining audit history."""
        await self.session.execute(update(PlaybackHistory).values(song_id=None))
        await self.session.execute(delete(PlaylistSong))
        result = await self.session.execute(delete(Song))
        await self.session.commit()
        return result.rowcount

    async def list_playlists(self) -> Sequence[Playlist]:
        """List playlists with preloaded items and songs."""
        statement = (
            select(Playlist)
            .options(selectinload(Playlist.items).selectinload(PlaylistSong.song))
            .order_by(Playlist.name)
            .execution_options(populate_existing=True)
        )
        return (await self.session.scalars(statement)).all()

    async def get_playlist(self, playlist_id: int) -> Playlist | None:
        """Fetch a playlist and its ordered audio assets."""
        statement = (
            select(Playlist)
            .options(selectinload(Playlist.items).selectinload(PlaylistSong.song))
            .where(Playlist.id == playlist_id)
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(statement)

    async def add_playlist(self, playlist: Playlist) -> Playlist:
        """Persist a playlist."""
        self.session.add(playlist)
        await self.session.commit()
        await self.session.refresh(playlist)
        return playlist

    async def delete_playlist(self, playlist: Playlist) -> None:
        """Delete a playlist, its membership rows, and dependent schedule links."""
        await self.session.execute(update(Schedule).where(Schedule.playlist_id == playlist.id).values(playlist_id=None, enabled=False))
        await self.session.delete(playlist)
        await self.session.commit()

    async def add_to_playlist(self, playlist: Playlist, song: Song) -> PlaylistSong:
        """Append a song only once to a playlist."""
        current = await self.session.scalar(select(PlaylistSong).where(PlaylistSong.playlist_id == playlist.id, PlaylistSong.song_id == song.id))
        if current:
            return current
        next_position = (await self.session.scalar(select(PlaylistSong.position).where(PlaylistSong.playlist_id == playlist.id).order_by(PlaylistSong.position.desc()).limit(1)) or -1) + 1
        item = PlaylistSong(playlist_id=playlist.id, song_id=song.id, position=next_position)
        self.session.add(item)
        await self.session.commit()
        return item

    async def reorder_playlist(self, playlist: Playlist, song_ids: list[int]) -> None:
        """Replace playlist order after validating all supplied song IDs."""
        items = (await self.session.scalars(select(PlaylistSong).where(PlaylistSong.playlist_id == playlist.id))).all()
        mapping = {item.song_id: item for item in items}
        if set(song_ids) != set(mapping):
            raise ValueError("Song IDs must match the current playlist contents")
        for position, song_id in enumerate(song_ids):
            mapping[song_id].position = position
        await self.session.commit()

    async def get_state(self) -> SystemState:
        """Return the singleton station state, creating it when absent."""
        state = await self.session.get(SystemState, 1)
        if state is None:
            state = SystemState(id=1)
            self.session.add(state)
            await self.session.commit()
            await self.session.refresh(state)
        return state

    async def add_schedule(self, schedule: Schedule) -> Schedule:
        """Persist a scheduled event."""
        self.session.add(schedule)
        await self.session.commit()
        await self.session.refresh(schedule)
        return schedule

    async def list_schedules(self, upcoming_only: bool = False) -> Sequence[Schedule]:
        """List schedule events chronologically, optionally filtering only upcoming ones."""
        statement = select(Schedule).order_by(Schedule.run_at)
        if upcoming_only:
            from datetime import datetime, timedelta, timezone
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
            statement = statement.where(Schedule.enabled.is_(True), Schedule.run_at >= cutoff)
        return (await self.session.scalars(statement)).all()

    async def get_schedule(self, schedule_id: int) -> Schedule | None:
        """Fetch one schedule event."""
        return await self.session.get(Schedule, schedule_id)

    async def delete_schedule(self, schedule: Schedule) -> None:
        """Remove a schedule event."""
        await self.session.delete(schedule)
        await self.session.commit()

    async def delete_past_schedules(self) -> int:
        """Purge expired past schedules to keep the table clean."""
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
        stmt = delete(Schedule).where((Schedule.enabled.is_(False)) | (Schedule.run_at < cutoff))
        result = await self.session.execute(stmt)
        await self.session.commit()
        return result.rowcount

    async def add_listener_request(self, request_row: ListenerRequest) -> ListenerRequest:
        """Persist a new listener query or song request."""
        self.session.add(request_row)
        await self.session.commit()
        await self.session.refresh(request_row)
        return request_row

    async def get_listener_request(self, request_id: int) -> ListenerRequest | None:
        """Fetch one listener query by primary key."""
        return await self.session.get(ListenerRequest, request_id)

    async def list_listener_requests(
        self,
        *,
        user_id: int | None = None,
        status_filter: str | None = None,
        limit: int = 100,
    ) -> Sequence[ListenerRequest]:
        """List listener queries newest first, optionally filtered by user or status."""
        statement = select(ListenerRequest).order_by(ListenerRequest.created_at.desc(), ListenerRequest.id.desc())
        if user_id is not None:
            statement = statement.where(ListenerRequest.user_id == user_id)
        if status_filter:
            statement = statement.where(ListenerRequest.status == status_filter)
        statement = statement.limit(limit)
        return (await self.session.scalars(statement)).all()

    async def update_listener_request(self, request_row: ListenerRequest) -> ListenerRequest:
        """Persist admin resolution updates on a listener query."""
        await self.session.commit()
        await self.session.refresh(request_row)
        return request_row

    async def delete_listener_request(self, request_row: ListenerRequest) -> None:
        """Delete a listener query record."""
        await self.session.delete(request_row)
        await self.session.commit()

    async def get_last_played_at(self, song_id: int) -> datetime | None:
        """Return the most recent playback timestamp for a song, if recorded."""
        stmt = (
            select(PlaybackHistory.occurred_at)
            .where(
                PlaybackHistory.song_id == song_id,
                PlaybackHistory.action.in_(["play", "auto_advance", "skip", "previous", "ended"]),
            )
            .order_by(PlaybackHistory.occurred_at.desc(), PlaybackHistory.id.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def toggle_song_engagement(self, user_id: int, song_id: int, kind: str) -> bool:
        """Toggle a user's reaction or upvote for a song; returns True if now active."""
        existing = await self.session.scalar(
            select(SongEngagement).where(
                SongEngagement.user_id == user_id,
                SongEngagement.song_id == song_id,
                SongEngagement.kind == kind,
            )
        )
        if existing:
            await self.session.delete(existing)
            await self.session.commit()
            return False
        self.session.add(SongEngagement(user_id=user_id, song_id=song_id, kind=kind))
        await self.session.commit()
        return True

    async def get_engagement_map(
        self,
        song_ids: Sequence[int] | None = None,
        user_id: int | None = None,
    ) -> tuple[dict[int, dict[str, int | float]], dict[int, list[str]]]:
        """Return aggregated like/fire/upvote counts per song_id and active kinds for user_id."""
        stmt = select(SongEngagement.song_id, SongEngagement.kind, func.count(SongEngagement.id)).group_by(
            SongEngagement.song_id,
            SongEngagement.kind,
        )
        if song_ids is not None:
            unique_ids = list({int(sid) for sid in song_ids if sid is not None})
            if not unique_ids:
                return {}, {}
            stmt = stmt.where(SongEngagement.song_id.in_(unique_ids))
        rows = (await self.session.execute(stmt)).all()

        raw_counts: dict[int, dict[str, int]] = {}
        for sid, kind, count in rows:
            bucket = raw_counts.setdefault(int(sid), {"likes": 0, "fires": 0, "upvotes": 0})
            if kind == "like":
                bucket["likes"] = int(count)
            elif kind == "fire":
                bucket["fires"] = int(count)
            elif kind == "upvote":
                bucket["upvotes"] = int(count)

        counts: dict[int, dict[str, int | float]] = {}
        for sid, b in raw_counts.items():
            counts[sid] = {
                "likes": b["likes"],
                "fires": b["fires"],
                "upvotes": b["upvotes"],
                "score": compute_engagement_score(b["likes"], b["fires"], b["upvotes"]),
            }

        user_map: dict[int, list[str]] = {}
        if user_id is not None:
            user_stmt = select(SongEngagement.song_id, SongEngagement.kind).where(SongEngagement.user_id == user_id)
            if song_ids is not None:
                user_stmt = user_stmt.where(SongEngagement.song_id.in_(list({int(sid) for sid in song_ids if sid is not None})))
            user_rows = (await self.session.execute(user_stmt)).all()
            for sid, kind in user_rows:
                user_map.setdefault(int(sid), []).append(str(kind))

        return counts, user_map

    async def get_engagement_scores(self) -> dict[int, float]:
        """Return weighted engagement score per song_id for Autopilot and recommendations."""
        counts, _ = await self.get_engagement_map()
        return {sid: float(stats["score"]) for sid, stats in counts.items()}

    async def list_recommended_songs(self, limit: int = 8) -> list[tuple[Song, dict[str, int | float]]]:
        """Return library tracks ranked by weighted listener reactions and queue upvotes."""
        songs = list(await self.list_songs())
        if not songs:
            return []
        counts, _ = await self.get_engagement_map([song.id for song in songs])
        empty_stats: dict[str, int | float] = {"likes": 0, "fires": 0, "upvotes": 0, "score": 0.0}
        ranked = sorted(
            songs,
            key=lambda s: (
                float(counts.get(s.id, empty_stats)["score"]),
                int(counts.get(s.id, empty_stats)["fires"]),
                int(counts.get(s.id, empty_stats)["upvotes"]),
                int(counts.get(s.id, empty_stats)["likes"]),
            ),
            reverse=True,
        )
        return [(song, counts.get(song.id, dict(empty_stats))) for song in ranked[:limit]]

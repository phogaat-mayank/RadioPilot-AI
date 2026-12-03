"""Music-library queries for AI selection weighted by listener engagement."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.entities import Song
from repositories.radio import RadioRepository


class MusicLibraryTool:
    """Retrieve candidate songs without leaking ORM mechanics to agents."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind to an injected async session."""
        self._session = session

    async def candidates(self, mood: str | None, limit: int = 100) -> list[Song]:
        """Find genre-matched songs ranked by listener engagement, falling back to full library."""
        statement = select(Song).order_by(Song.created_at.desc()).limit(limit)
        if mood:
            statement = statement.where(Song.genre.ilike(f"%{mood}%"))
        songs = list((await self._session.scalars(statement)).all())
        if not songs and mood:
            songs = list((await self._session.scalars(select(Song).order_by(Song.created_at.desc()).limit(limit))).all())
        if not songs:
            return []
        scores = await RadioRepository(self._session).get_engagement_scores()
        if any(scores.get(song.id, 0.0) > 0 for song in songs):
            songs.sort(key=lambda song: scores.get(song.id, 0.0), reverse=True)
        return songs

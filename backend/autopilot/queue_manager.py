"""Queue policy utilities that never touch the playback controller."""

from __future__ import annotations

from collections.abc import Iterable
from random import SystemRandom

from autopilot.autopilot_state import ActionType, AutopilotAction, MediaRef, StationState


class QueueManager:
    """Build queue-refill decisions while preventing avoidable duplicate rotation."""

    def __init__(self, minimum_depth: int = 8, maximum_depth: int = 20, fallback_playlist_ids: tuple[int, ...] = ()) -> None:
        if minimum_depth < 1 or maximum_depth < minimum_depth:
            raise ValueError("Queue depths must be positive and maximum_depth must be at least minimum_depth")
        self._minimum_depth = minimum_depth
        self._maximum_depth = maximum_depth
        self._fallback_playlist_ids = fallback_playlist_ids
        self._played_in_cycle: set[int] = set()

    @property
    def maximum_depth(self) -> int:
        """Return configured maximum queue depth."""
        return self._maximum_depth

    @staticmethod
    def _track_signature(song: MediaRef) -> tuple[str, str]:
        return (song.title.strip().lower(), song.artist.strip().lower())

    @classmethod
    def _avoid_adjacent_same_track(cls, items: list[MediaRef], tail: MediaRef | None) -> list[MediaRef]:
        """Keep identically titled tracks separated rather than stacked back-to-back."""
        ordered: list[MediaRef] = []
        pool = list(items)
        prev_sig = cls._track_signature(tail) if tail and tail.title.strip() else None
        while pool:
            pick_idx = 0
            if prev_sig is not None:
                for idx, candidate in enumerate(pool):
                    cand_sig = cls._track_signature(candidate)
                    if not cand_sig[0] or cand_sig != prev_sig:
                        pick_idx = idx
                        break
            chosen = pool.pop(pick_idx)
            ordered.append(chosen)
            chosen_sig = cls._track_signature(chosen)
            prev_sig = chosen_sig if chosen_sig[0] else None
        return ordered

    def needs_refill(self, state: StationState) -> bool:
        """Return whether queue depth has fallen below the desired buffer."""
        return len(state.queue) < self._minimum_depth

    def refill_action(self, state: StationState, candidates: Iterable[MediaRef]) -> AutopilotAction:
        """Return a LOAD_QUEUE action with unique, available media candidates."""
        existing_ids = {song.id for song in state.queue}
        if state.current_song:
            existing_ids.add(state.current_song.id)
        catalog: list[MediaRef] = []
        seen_catalog_ids: set[int] = set()
        for song in candidates:
            if not song.available or song.id in seen_catalog_ids:
                continue
            seen_catalog_ids.add(song.id)
            catalog.append(song)
        eligible = [song for song in catalog if song.id not in existing_ids and song.id not in self._played_in_cycle]
        if not eligible:
            self._played_in_cycle.clear()
            eligible = [song for song in catalog if song.id not in existing_ids]
        rng = SystemRandom()
        if any(song.engagement_score > 0 for song in eligible):
            # Efraimidis-Spirakis weighted shuffle keeps higher-engaged songs favored without starving rotation
            eligible = sorted(
                eligible,
                key=lambda song: rng.uniform(1e-9, 1.0) ** (1.0 / (1.0 + max(0.0, song.engagement_score))),
                reverse=True,
            )
        else:
            rng.shuffle(eligible)
        tail_track = state.queue[-1] if state.queue else state.current_song
        eligible = self._avoid_adjacent_same_track(eligible, tail_track)
        target_depth = self._maximum_depth if not state.queue else self._minimum_depth
        required = max(0, target_depth - len(state.queue))
        selected = eligible[:required]
        self._played_in_cycle.update(song.id for song in selected)
        if selected:
            return AutopilotAction(ActionType.LOAD_QUEUE, "Refill queue from eligible media", {"song_ids": [song.id for song in selected]}, priority=40)
        if self._fallback_playlist_ids:
            return AutopilotAction(ActionType.PLAY_PLAYLIST, "No unique queue candidates; use fallback playlist", {"playlist_id": self._fallback_playlist_ids[0], "fallback": True}, priority=45)
        return AutopilotAction(ActionType.NO_ACTION, "No eligible media exists to refill queue", priority=1000)

    def replacement_action(self, state: StationState, candidates: Iterable[MediaRef]) -> AutopilotAction:
        """Choose replacement media without re-queueing tracks already waiting in live queue."""
        action = self.refill_action(state, candidates)
        if action.action_type is ActionType.LOAD_QUEUE:
            return AutopilotAction(ActionType.RECOVER_PLAYBACK, "Replacement media is available", {"replacement_song_ids": action.payload["song_ids"]}, priority=5)
        if state.queue:
            return AutopilotAction(ActionType.RECOVER_PLAYBACK, "Recover playback with existing queue", {"replacement_song_ids": []}, priority=5)
        return action

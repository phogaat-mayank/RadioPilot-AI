"""Advertisement placement policy utility enforcing non-consecutive spacing."""

from __future__ import annotations


class AdvertisementTool:
    """Build ad-break recommendations that avoid back-to-back duplicate campaigns."""

    @staticmethod
    def placement(
        priority_ads: list[dict],
        max_spots: int = 3,
        *,
        max_back_to_back: int = 1,
        recent_ad_names: list[str] | None = None,
    ) -> list[dict]:
        """Select the highest-priority active ads while preventing consecutive repeats."""
        limit = max(1, min(5, int(max_spots)))
        cap_consecutive = max(1, int(max_back_to_back))
        active = [ad for ad in priority_ads if ad.get("active", True)]
        ranked = sorted(
            active,
            key=lambda ad: (ad.get("priority", 0), -(int(ad.get("id", 0) or 0))),
            reverse=True,
        )
        if not ranked:
            return []

        recent = [str(name).strip().lower() for name in (recent_ad_names or []) if str(name).strip()]
        selected: list[dict] = []
        used_ids: set[int] = set()

        for ad in ranked:
            if len(selected) >= limit:
                break
            ad_id = int(ad.get("id", -1) or -1)
            ad_name = str(ad.get("name", "")).strip().lower()
            if ad_id != -1 and ad_id in used_ids:
                continue
            # Check trailing consecutive run including recent history
            tail = [str(item.get("name", "")).strip().lower() for item in selected]
            combined = [*recent, *tail]
            if ad_name and cap_consecutive == 1 and combined and combined[-1] == ad_name:
                continue
            if ad_name and len(combined) >= cap_consecutive and all(n == ad_name for n in combined[-cap_consecutive:]):
                continue
            selected.append(ad)
            if ad_id != -1:
                used_ids.add(ad_id)

        return selected

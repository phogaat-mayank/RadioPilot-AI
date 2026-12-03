"""Broadcast-ready presenter script composition."""

from __future__ import annotations

from datetime import datetime


class ScriptTool:
    """Create practical, speakable links for radio presenters."""

    @staticmethod
    def compose(prompt: str, tone: str = "warm, energetic and natural") -> str:
        """Produce a complete presenter link with opener, audience hook, and close."""
        brief = prompt.strip().rstrip(".") or "a fresh radio segment"
        time_of_day = "morning" if 5 <= datetime.now().hour < 12 else "afternoon" if datetime.now().hour < 17 else "evening"
        return (
            f"Good {time_of_day}, you are listening to RadioPilot AI. This is your host, bringing you {brief}.\n\n"
            "Whether you are on the road, at work, or relaxing at home, stay with us for great music and good company. "
            "Send us your song requests and tell us what is making your day better. "
            "Coming up next, more of the songs you love right here on RadioPilot AI."
        )

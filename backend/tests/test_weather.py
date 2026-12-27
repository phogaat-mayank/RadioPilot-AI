"""Unit tests for Open-Meteo live weather tool, Hindi formatting, caching, and fallback."""

from __future__ import annotations

import pytest

from tools.weather_tool import (
    WeatherTool,
    format_english_weather_summary,
    format_hindi_weather_bullet,
)


def test_format_hindi_and_english_weather_summaries() -> None:
    sample = {
        "city": "New Delhi",
        "city_hi": "नई दिल्ली",
        "temperature_c": 24.4,
        "feels_like_c": 23.0,
        "humidity_percent": 58,
        "wind_kmh": 11.2,
        "rain_probability_percent": 40,
        "condition_en": "Partly cloudy",
        "condition_hi": "हल्के बादल",
    }
    hi = format_hindi_weather_bullet(sample)
    en = format_english_weather_summary(sample)
    assert "नई दिल्ली" in hi and "24 डिग्री" in hi and "हल्के बादल" in hi and "40 प्रतिशत" in hi
    assert "New Delhi: 24°C" in en and "Rain chance: 40%" in en


@pytest.mark.asyncio
async def test_weather_tool_fetches_caches_and_falls_back(monkeypatch) -> None:
    WeatherTool.clear_cache()
    calls: list[str] = []

    class FakeResponse:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args) -> None:
            return None

        async def get(self, url: str, params=None):
            calls.append(url)
            if "geocoding-api" in url:
                return FakeResponse({
                    "results": [{"name": "Palwal", "country": "India", "latitude": 28.14, "longitude": 77.33}]
                })
            return FakeResponse({
                "current": {
                    "time": "2026-12-27T17:30",
                    "temperature_2m": 19.6,
                    "apparent_temperature": 18.2,
                    "relative_humidity_2m": 52,
                    "weather_code": 0,
                    "wind_speed_10m": 8.5,
                },
                "hourly": {"precipitation_probability": [5, 10, 0, 0, 0, 0]},
            })

    monkeypatch.setattr("tools.weather_tool.httpx.AsyncClient", FakeClient)

    first = await WeatherTool.fetch("Palwal")
    assert first is not None
    assert first["city"] == "Palwal"
    assert first["city_hi"] == "पलवल"
    assert first["temperature_c"] == 19.6
    assert first["condition_hi"] == "आसमान साफ"
    assert len(calls) == 2

    # Second call should hit 10-minute in-memory cache (no new HTTP requests)
    second = await WeatherTool.fetch("Palwal")
    assert second == first
    assert len(calls) == 2

    # Offline fallback returns clean Hindi weather bullet without raising
    WeatherTool.clear_cache()

    class FailingClient(FakeClient):
        async def get(self, url: str, params=None):
            raise RuntimeError("network down")

    monkeypatch.setattr("tools.weather_tool.httpx.AsyncClient", FailingClient)
    fallback = await WeatherTool.hindi_bullet("Palwal")
    assert fallback.startswith("मौसम अपडेट:")
    WeatherTool.clear_cache()

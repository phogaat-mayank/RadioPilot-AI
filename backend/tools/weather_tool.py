"""Live weather fetching via Open-Meteo (free, no API key required) with caching and Hindi/English formatting."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from core.config import settings

logger = logging.getLogger(__name__)

_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_GEOCODE_TTL_SECONDS = 86_400.0  # 24 hours
_FORECAST_TTL_SECONDS = 600.0  # 10 minutes

_WMO_CONDITIONS: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "आसमान साफ"),
    1: ("Mostly clear", "ज्यादातर मौसम साफ"),
    2: ("Partly cloudy", "हल्के बादल"),
    3: ("Overcast", "घने बादल"),
    45: ("Foggy", "कोहरा"),
    48: ("Dense fog", "घना कोहरा"),
    51: ("Light drizzle", "हल्की बूंदाबांदी"),
    53: ("Drizzle", "बूंदाबांदी"),
    55: ("Heavy drizzle", "तेज़ बूंदाबांदी"),
    56: ("Freezing drizzle", "ठंडी बूंदाबांदी"),
    57: ("Heavy freezing drizzle", "तेज़ ठंडी बूंदाबांदी"),
    61: ("Light rain", "हल्की बारिश"),
    63: ("Rain", "बारिश"),
    65: ("Heavy rain", "तेज़ बारिश"),
    66: ("Freezing rain", "ठंडी बारिश"),
    67: ("Heavy freezing rain", "तेज़ ठंडी बारिश"),
    71: ("Light snowfall", "हल्की बर्फबारी"),
    73: ("Snowfall", "बर्फबारी"),
    75: ("Heavy snowfall", "तेज़ बर्फबारी"),
    77: ("Snow grains", "बर्फबारी"),
    80: ("Light rain showers", "हल्की बौछारें"),
    81: ("Rain showers", "बौछारें"),
    82: ("Heavy rain showers", "तेज़ बौछारें"),
    85: ("Light snow showers", "हल्की बर्फबारी"),
    86: ("Heavy snow showers", "तेज़ बर्फबारी"),
    95: ("Thunderstorm", "गरज के साथ बारिश"),
    96: ("Thunderstorm with hail", "गरज और ओलों के साथ बारिश"),
    99: ("Severe thunderstorm with hail", "तेज़ तूफान और बारिश"),
}

_CITY_HINDI_NAMES: dict[str, str] = {
    "new delhi": "नई दिल्ली",
    "delhi": "दिल्ली",
    "mumbai": "मुंबई",
    "palwal": "पलवल",
    "faridabad": "फरीदाबाद",
    "gurugram": "गुरुग्राम",
    "gurgaon": "गुरुग्राम",
    "noida": "नोएडा",
    "ghaziabad": "गाजियाबाद",
    "jaipur": "जयपुर",
    "chandigarh": "चंडीगढ़",
    "bengaluru": "बेंगलुरु",
    "bangalore": "बेंगलुरु",
    "kolkata": "कोलकाता",
    "hyderabad": "हैदराबाद",
    "chennai": "चेन्नई",
    "pune": "पुणे",
    "lucknow": "लखनऊ",
    "patna": "पटना",
    "ahmedabad": "अहमदाबाद",
    "bhopal": "भोपाल",
    "indore": "इंदौर",
}

_DEFAULT_HINDI_WEATHER_FALLBACK = (
    "मौसम अपडेट: देश के ज़्यादातर हिस्सों में आज मौसम सामान्य रहने की उम्मीद है, "
    "बाहर निकलने से पहले अपने शहर का मौसम ज़रूर देख लें।"
)

_geocode_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_forecast_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def _describe_wmo(code: int) -> tuple[str, str]:
    """Map WMO weather code to (English description, simple Hindi description)."""
    return _WMO_CONDITIONS.get(code, ("Moderate weather", "मौसम सामान्य"))


def _hindi_city_name(city: str) -> str:
    return _CITY_HINDI_NAMES.get(city.strip().lower(), city.strip())


def format_hindi_weather_bullet(data: dict[str, Any]) -> str:
    """Format live Open-Meteo metrics into one natural, simple Hindi radio line."""
    city_hi = str(data.get("city_hi") or data.get("city") or "आपके शहर")
    temp = round(float(data.get("temperature_c", 0)))
    cond_hi = str(data.get("condition_hi") or "मौसम सामान्य")
    rain_prob = int(round(float(data.get("rain_probability_percent", 0) or 0)))
    humidity = int(round(float(data.get("humidity_percent", 0) or 0)))

    parts = [f"मौसम अपडेट: {city_hi} में अभी तापमान {temp} डिग्री है और {cond_hi} है।"]
    if rain_prob >= 25:
        parts.append(f"बारिश की संभावना करीब {rain_prob} प्रतिशत है।")
    elif humidity >= 75:
        parts.append(f"हवा में नमी {humidity} प्रतिशत के आसपास है।")
    return " ".join(parts)


def format_english_weather_summary(data: dict[str, Any]) -> str:
    """Format live Open-Meteo metrics into a concise English radio update."""
    city = str(data.get("city") or "your area")
    temp = round(float(data.get("temperature_c", 0)))
    feels = round(float(data.get("feels_like_c", temp)))
    cond_en = str(data.get("condition_en") or "Moderate weather")
    humidity = int(round(float(data.get("humidity_percent", 0) or 0)))
    wind = round(float(data.get("wind_kmh", 0) or 0))
    rain_prob = int(round(float(data.get("rain_probability_percent", 0) or 0)))

    text = f"{city}: {temp}°C (feels like {feels}°C), {cond_en}, humidity {humidity}%, wind {wind} km/h."
    if rain_prob > 0:
        text += f" Rain chance: {rain_prob}%."
    return text


class WeatherTool:
    """Fetch and cache live weather conditions from Open-Meteo without an API key."""

    @classmethod
    def clear_cache(cls) -> None:
        """Clear in-memory geocoding and forecast caches."""
        _geocode_cache.clear()
        _forecast_cache.clear()

    @classmethod
    async def _geocode(cls, client: httpx.AsyncClient, city: str) -> dict[str, Any] | None:
        key = city.strip().lower()
        now = time.monotonic()
        cached = _geocode_cache.get(key)
        if cached and now - cached[0] < _GEOCODE_TTL_SECONDS:
            return cached[1]

        response = await client.get(
            _GEOCODE_URL,
            params={"name": city.strip(), "count": 1, "language": "en", "format": "json"},
        )
        response.raise_for_status()
        results = response.json().get("results") or []
        if not results:
            return None
        first = results[0]
        geo = {
            "city": str(first.get("name") or city.strip()),
            "country": str(first.get("country") or ""),
            "latitude": float(first["latitude"]),
            "longitude": float(first["longitude"]),
        }
        _geocode_cache[key] = (now, geo)
        return geo

    @classmethod
    async def fetch(cls, city: str | None = None) -> dict[str, Any] | None:
        """Return live weather metrics for the requested (or default station) city."""
        target_city = (city or settings.weather_city or "New Delhi").strip()
        if not target_city:
            target_city = "New Delhi"

        cache_key = target_city.lower()
        now = time.monotonic()
        cached = _forecast_cache.get(cache_key)
        if cached and now - cached[0] < _FORECAST_TTL_SECONDS:
            return cached[1]

        try:
            async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
                geo = await cls._geocode(client, target_city)
                if not geo:
                    logger.warning("Open-Meteo could not geocode city=%r", target_city)
                    return None

                response = await client.get(
                    _FORECAST_URL,
                    params={
                        "latitude": geo["latitude"],
                        "longitude": geo["longitude"],
                        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                        "hourly": "precipitation_probability",
                        "forecast_days": 1,
                        "timezone": "Asia/Kolkata",
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:
            logger.warning("Open-Meteo weather fetch failed for city=%r: %s", target_city, exc)
            return None

        current = payload.get("current") or {}
        if "temperature_2m" not in current:
            return None

        hourly_probs = (payload.get("hourly") or {}).get("precipitation_probability") or []
        rain_prob = 0
        if hourly_probs:
            rain_prob = int(max((p for p in hourly_probs[:6] if isinstance(p, (int, float))), default=0))

        code = int(current.get("weather_code", 0) or 0)
        cond_en, cond_hi = _describe_wmo(code)
        resolved_city = geo["city"]
        result: dict[str, Any] = {
            "city": resolved_city,
            "city_hi": _hindi_city_name(resolved_city),
            "country": geo["country"],
            "latitude": geo["latitude"],
            "longitude": geo["longitude"],
            "temperature_c": round(float(current["temperature_2m"]), 1),
            "feels_like_c": round(float(current.get("apparent_temperature", current["temperature_2m"])), 1),
            "humidity_percent": int(round(float(current.get("relative_humidity_2m", 0) or 0))),
            "wind_kmh": round(float(current.get("wind_speed_10m", 0) or 0), 1),
            "rain_probability_percent": rain_prob,
            "weather_code": code,
            "condition_en": cond_en,
            "condition_hi": cond_hi,
            "observed_at": str(current.get("time") or ""),
            "source": "open-meteo",
        }
        result["summary_hi"] = format_hindi_weather_bullet(result)
        result["summary_en"] = format_english_weather_summary(result)
        _forecast_cache[cache_key] = (now, result)
        return result

    @classmethod
    async def hindi_bullet(cls, city: str | None = None) -> str:
        """Return a live simple Hindi weather bulletin line, falling back cleanly if offline."""
        data = await cls.fetch(city)
        if not data:
            return _DEFAULT_HINDI_WEATHER_FALLBACK
        return str(data["summary_hi"])

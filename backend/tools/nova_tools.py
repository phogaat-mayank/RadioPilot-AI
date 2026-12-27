"""Full-access station control tools and action executor for NOVA."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import logging
import re
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession

from models.entities import Schedule, Song
from repositories.radio import RadioRepository
from schemas.radio import PlaylistCreate, ScheduleCreate
from services.radio import RadioService
from tools.music_discovery_tool import MusicDiscoveryTool
from tools.script_tool import ScriptTool
from tools.youtube_tool import YouTubeTool

logger = logging.getLogger(__name__)

# Common Hindi Devanagari transliteration mapping for music searches
HINDI_TO_LATIN = {
    "शेडी": "shady",
    "चीमा": "cheema",
    "यारी": "yaari",
    "टेंशन": "tension",
    "रेबेल": "rebel",
    "जैकपॉट": "jackpot",
    "सीईओ": "ceo",
    "कार्टेल": "cartel",
    "स्नैप": "snap",
    "स्काईफुल": "skyfull",
    "सुमित": "sumit",
    "गोस्वामी": "goswami",
    "धांधा": "dhanda",
    "न्योलीवाला": "nyoliwala",
    "अर्जन": "arjan",
    "ढिल्लों": "dhillon",
    "ब्लैक": "black",
    "राइड": "ride",
    "बैरण": "bairan",
    "छोरी": "chori",
    "किस्से": "kisse",
    "कहानी": "kahani",
    "महक": "mahak",
    "मित्तर": "mittar",
    "सिद्धू": "sidhu",
    "सिद्धु": "sidhu",
    "सिधू": "sidhu",
    "सिडहू": "sidhu",
    "मूसवाला": "moosewala",
    "मूसेवाला": "moosewala",
    "मूसे वाला": "moose wala",
    "मूस": "moose",
    "मूसे": "moose",
    "वाला": "wala",
    "गाना": "song",
    "गीत": "song",
}

DEVANAGARI_CHARS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ं": "n", "ँ": "n", "्": "", "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au"
}


def transliterate_hindi(text: str) -> str:
    """Approximate Hindi words to Latin characters for library matching."""
    lower = text.lower()
    for hi, la in HINDI_TO_LATIN.items():
        lower = lower.replace(hi, f" {la} ")
    res = []
    for char in lower:
        res.append(DEVANAGARI_CHARS.get(char, char))
    return "".join(res)


def _collapse_alnum(text: str) -> str:
    """Normalize text by lowercasing and removing spaces/punctuation for compound name matches."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _phonetic_key(text: str) -> str:
    """Fold common Romanized Hindi/Punjabi spelling variations for resilient matching."""
    t = _collapse_alnum(transliterate_hindi(text))
    t = re.sub(r"([a-z])iy([aeiou])", r"\1y\2", t)
    t = t.replace("ph", "f").replace("w", "v").replace("oo", "u").replace("ee", "i").replace("aa", "a")
    return re.sub(r"([a-z])\1+", r"\1", t)


def clean_search_term(term: str) -> str:
    """Strip common conversational stopwords."""
    t = transliterate_hindi(term.lower())
    t = re.sub(
        r"\b(play|song|songs|music|track|tracks|artist|artists|singer|singers|except|excluding|exclude|without|"
        r"other\s+than|gaana|gana|gano|gaano|gaan|baja|chala|bajaao|chalaao|baja do|chala do|kripya|please|"
        r"the|a|an|all|by|from|of|suno|sunao|सुनो|सुनाओ|गाना|गीत|बजाओ|चलाओ)\b",
        " ",
        t,
    )
    return re.sub(r"[^a-zA-Z0-9\s]", " ", t).strip()


def find_matching_songs(query: str, songs: list[Song]) -> list[Song]:
    """Find all matching songs in the library by id, title, artist, or collapsed/phonetic variants."""
    q_str = str(query).strip()
    if not q_str:
        return []

    if q_str.isdigit():
        q_id = int(q_str)
        return [s for s in songs if s.id == q_id]

    cleaned_q = clean_search_term(q_str)
    tokens = [tok for tok in cleaned_q.split() if len(tok) >= 2]
    compact_q = _collapse_alnum(cleaned_q or q_str)

    substring_matches = [
        s for s in songs
        if cleaned_q and (cleaned_q in s.title.lower() or cleaned_q in s.artist.lower())
    ]
    if substring_matches:
        return substring_matches

    if compact_q and len(compact_q) >= 3:
        compact_matches = [
            s for s in songs
            if compact_q in _collapse_alnum(s.title)
            or compact_q in _collapse_alnum(s.artist)
            or compact_q in _collapse_alnum(f"{s.title} {s.artist}")
        ]
        if compact_matches:
            return compact_matches

    phonetic_q = _phonetic_key(cleaned_q) if cleaned_q else ""
    if phonetic_q and len(phonetic_q) >= 5:
        phonetic_matches = [
            s for s in songs
            if phonetic_q in _phonetic_key(s.title)
            or phonetic_q in _phonetic_key(s.artist)
            or phonetic_q in _phonetic_key(f"{s.title} {s.artist}")
        ]
        if phonetic_matches:
            return phonetic_matches

    if tokens:
        return [
            s for s in songs
            if all(
                tok in f"{s.title} {s.artist}".lower() or tok in _collapse_alnum(f"{s.title} {s.artist}")
                for tok in tokens
            )
        ]

    return []


def find_matching_song(query: str, songs: list[Song]) -> Song | None:
    """Find the best matching song in the library by id, title, or artist."""
    matches = find_matching_songs(query, songs)
    if matches:
        return matches[0]

    cleaned_q = clean_search_term(str(query).strip())
    tokens = [tok for tok in cleaned_q.split() if len(tok) >= 2]
    if tokens:
        best_song = None
        best_score = 0
        for s in songs:
            combined = f"{s.title} {s.artist}".lower()
            compact_combined = _collapse_alnum(combined)
            score = sum(1 for tok in tokens if tok in combined or tok in compact_combined)
            if score > best_score:
                best_score = score
                best_song = s
        if best_score > 0 and best_song is not None:
            return best_song

    return None


NOVA_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "play_song",
            "description": "Search the station music library and immediately play the requested song on air. Accepts song title, artist, or song ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "song_query": {
                        "type": "string",
                        "description": "Title, artist, or song ID to play (e.g. 'Shady', 'Yaari On Top', 'Cheema Y', or '216')"
                    }
                },
                "required": ["song_query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "control_playback",
            "description": "Control live radio station playback: pause, resume, stop, skip to next song, or go to previous song.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play", "pause", "resume", "stop", "skip", "previous"],
                        "description": "Playback action to execute"
                    }
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_volume",
            "description": "Adjust the radio station broadcast volume (0 to 100 percent).",
            "parameters": {
                "type": "object",
                "properties": {
                    "level": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                        "description": "Target volume percentage from 0 to 100"
                    }
                },
                "required": ["level"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_station_status",
            "description": "Get real-time radio station status: currently playing song, playback state (playing/paused/stopped), station mode (AUTOPILOT or MANUAL), volume level, and broadcast queue.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_autopilot",
            "description": "Turn station Autopilot mode ON or OFF. When ON, the AI autopilot decision engine automatically manages playlists, news, and rotations. When OFF, manual RJ control is active.",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "description": "True to start Autopilot mode, False to switch to Manual mode"
                    }
                },
                "required": ["enabled"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_library",
            "description": "List, search, or filter songs in the station music library (supports artist/song exclusions and returns artist counts).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Optional search term to filter library songs by title or artist"
                    },
                    "exclude_artists": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of artist names or queries to exclude (e.g. for 'songs other than artist X, Y')"
                    },
                    "exclude_queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of song titles or artists to exclude"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "enqueue_song",
            "description": "Add a song from the library to the upcoming broadcast queue without interrupting the currently playing song.",
            "parameters": {
                "type": "object",
                "properties": {
                    "song_query": {
                        "type": "string",
                        "description": "Title, artist, or ID of the song to queue"
                    }
                },
                "required": ["song_query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "clear_queue",
            "description": "Clear all pending upcoming songs from the live broadcast queue.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_playlists",
            "description": "List all existing playlists in the radio station along with their song counts.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_playlist",
            "description": "Get the songs and details of a specific playlist.",
            "parameters": {
                "type": "object",
                "properties": {
                    "playlist_name_or_id": {
                        "type": "string",
                        "description": "Name or numeric ID of the playlist"
                    }
                },
                "required": ["playlist_name_or_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_playlist",
            "description": "Create a new playlist on the radio station and optionally populate it with matching songs, all songs, or all library songs OTHER THAN specified excluded artists/songs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Name for the new playlist"
                    },
                    "description": {
                        "type": "string",
                        "description": "Optional description of the playlist"
                    },
                    "song_queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of song titles or artists to include (or omit / pass ['all'] when using exclude_artists)"
                    },
                    "exclude_artists": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Artists or queries to EXCLUDE. When provided without song_queries, adds all remaining library songs other than these excluded ones."
                    },
                    "exclude_queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Alias for exclude_artists to exclude specific songs or artists"
                    },
                    "add_all": {
                        "type": "boolean",
                        "description": "Set true when adding all matching songs (e.g., all songs by an artist) for each entry in song_queries"
                    },
                    "include_all": {
                        "type": "boolean",
                        "description": "Set true to include all library songs (optionally minus exclude_artists/exclude_queries)"
                    }
                },
                "required": ["name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "play_playlist",
            "description": "Queue or immediately play an entire playlist on the radio station.",
            "parameters": {
                "type": "object",
                "properties": {
                    "playlist_name_or_id": {
                        "type": "string",
                        "description": "Name or ID of the playlist to play"
                    },
                    "interrupt_current": {
                        "type": "boolean",
                        "description": "If True, stops the current song and starts this playlist immediately. If False, queues it up."
                    }
                },
                "required": ["playlist_name_or_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "add_song_to_playlist",
            "description": "Add matching songs, all songs by an artist, or all library songs OTHER THAN specified excluded artists/songs to an existing playlist.",
            "parameters": {
                "type": "object",
                "properties": {
                    "playlist_name_or_id": {
                        "type": "string",
                        "description": "Name or ID of the playlist"
                    },
                    "song_query": {
                        "type": "string",
                        "description": "Title, artist, or ID of the song (or artist filter when add_all=true)"
                    },
                    "song_queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of multiple song titles, artists, or IDs to add in one batch"
                    },
                    "exclude_artists": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Artists or queries to EXCLUDE. When provided without song_query/song_queries, adds all remaining library songs other than these excluded ones."
                    },
                    "exclude_queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Alias for exclude_artists to exclude specific songs or artists"
                    },
                    "add_all": {
                        "type": "boolean",
                        "description": "Set true to add ALL songs matching song_query (or all remaining songs when using exclude_artists)"
                    },
                    "include_all": {
                        "type": "boolean",
                        "description": "Set true to add all library songs (minus any exclude_artists/exclude_queries)"
                    }
                },
                "required": ["playlist_name_or_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_event",
            "description": "Schedule a news bulletin or playlist on the radio station calendar for a specific airtime.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Name of the scheduled event (e.g. 'Evening News' or 'Weekend Vibes')"
                    },
                    "event_type": {
                        "type": "string",
                        "enum": ["news", "playlist"],
                        "description": "Type of event: 'news' for a news broadcast or 'playlist' for music"
                    },
                    "run_at": {
                        "type": "string",
                        "description": "When to broadcast: ISO timestamp (e.g. '2026-10-30T10:00:00') or relative offset like '+30m', '+1h', '+2h'"
                    },
                    "playlist_name_or_id": {
                        "type": "string",
                        "description": "Required if event_type is 'playlist': Name or ID of the playlist to air"
                    },
                    "prep_minutes": {
                        "type": "integer",
                        "description": "Minutes before airtime to prepare the news (5, 10, 15, 30)"
                    },
                    "duration_seconds": {
                        "type": "integer",
                        "description": "Duration of news bulletin in seconds (45, 60, 90)"
                    }
                },
                "required": ["name", "event_type", "run_at"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_schedules",
            "description": "List all upcoming scheduled events (news bulletins and playlists) on the radio station.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_schedule",
            "description": "Delete or cancel a scheduled event by its ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "schedule_id": {
                        "type": "integer",
                        "description": "The ID of the schedule to delete"
                    }
                },
                "required": ["schedule_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_music_online",
            "description": "Search external music databases (iTunes/Deezer) for song metadata, artist releases, and tracks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Artist or song to search online"
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_youtube",
            "description": "Search YouTube for a song and retrieve the direct watch link.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Song name or query to search on YouTube"
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "compose_rj_script",
            "description": "Compose direct spoken energetic radio presenter copy for a track or topic (no titles, labels, emojis, or dashes).",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic_or_mood": {
                        "type": "string",
                        "description": "Topic, mood, or song for the RJ script"
                    }
                },
                "required": ["topic_or_mood"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Fetch live current weather (temperature, feels-like, humidity, wind, rain chance, condition) for any city using Open-Meteo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "City name (optional, defaults to the station's configured city)."
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "deliver_announcement",
            "description": "Deliver a short live RJ introduction, weather update, or time announcement over background music while automatically ducking music volume to 15% (configurable 15-30%) instead of stopping playback.",
            "parameters": {
                "type": "object",
                "properties": {
                    "announcement_type": {
                        "type": "string",
                        "enum": ["rj_intro", "weather", "time", "announcement"],
                        "description": "Type of short on-air voiceover: rj_intro, weather, time, or announcement"
                    },
                    "spoken_text": {
                        "type": "string",
                        "description": "Short, natural spoken announcement text for NOVA to say live on air without titles, emojis, or dashes."
                    },
                    "duck_percent": {
                        "type": "integer",
                        "description": "Background music volume percentage during speech (15 to 30, default 15)",
                        "default": 15
                    }
                },
                "required": ["announcement_type", "spoken_text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "broadcast_news",
            "description": "Fetch verified live news headlines and broadcast a 1-minute on-air news bulletin immediately strictly in simple everyday Hindi (सरल हिंदी).",
            "parameters": {
                "type": "object",
                "properties": {
                    "duration_seconds": {
                        "type": "integer",
                        "description": "Duration of news bulletin in seconds (default 60)",
                        "default": 60
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_listener_recommendations",
            "description": "Fetch top recommended tracks ranked by listener Like, Fire, and Upvote engagement for programming and playlists.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of recommended songs to return (default 8)",
                        "default": 8
                    }
                }
            }
        }
    }
]


def parse_schedule_time(run_at_str: str, tz_name: str = "Asia/Kolkata") -> datetime:
    """Parse user or LLM schedule time into a timezone-aware UTC datetime.
    
    Accurately maps:
    1. Simple times ('12:00', '12:00 PM', '5pm') to the station's local timezone (Asia/Kolkata / IST = UTC+05:30).
    2. Relative offsets ('+15m', '+1h', '+30min').
    3. Naive ISO timestamps ('2026-10-30T12:00:00') -> treated as local station time, converted to UTC.
    4. Offset ISO timestamps ('2026-10-30T12:00:00+05:30' or '2026-10-30T06:30:00Z') -> converted directly to UTC.
    """
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")

    now_local = datetime.now(tz)
    s = run_at_str.strip()

    # 1. Relative offset (+15m, +1h, +30min, etc.)
    offset_match = re.match(r"^\+(\d+)\s*(m|min|minute|minutes|h|hr|hour|hours)$", s, re.I)
    if offset_match:
        qty = int(offset_match.group(1))
        unit = offset_match.group(2).lower()
        delta = timedelta(hours=qty) if "h" in unit else timedelta(minutes=qty)
        return (now_local + delta).astimezone(timezone.utc)

    # 2. Time-only string (e.g. '12:00', '12:00 PM', '12:00:00', '5pm', '17:30', '9:15 am')
    time_match = re.match(r"^(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm)?$", s, re.I)
    if time_match:
        hr = int(time_match.group(1))
        mn = int(time_match.group(2) or 0)
        sc = int(time_match.group(3) or 0)
        ampm = (time_match.group(4) or "").lower()
        if ampm == "pm" and hr < 12:
            hr += 12
        elif ampm == "am" and hr == 12:
            hr = 0
        candidate = now_local.replace(hour=hr, minute=mn, second=sc, microsecond=0)
        if candidate <= now_local:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc)

    # 3. ISO or date-time string
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            # Naive ISO string without timezone was intended as local station time (Asia/Kolkata)
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    # Default fallback: 10 minutes from now
    return (now_local + timedelta(minutes=10)).astimezone(timezone.utc)


def _resolve_playlist_song_queries(
    queries: list[str],
    library: list[Song],
    *,
    add_all: bool = False,
) -> list[Song]:
    """Resolve song or artist queries into deduplicated library tracks."""
    resolved: list[Song] = []
    seen_ids: set[int] = set()
    for raw_q in queries:
        q_item = str(raw_q).strip()
        if not q_item:
            continue
        matches = find_matching_songs(q_item, library)
        cleaned = clean_search_term(q_item)
        q_collapsed = _collapse_alnum(cleaned)
        low_tokens = set(re.findall(r"[a-z]+", q_item.lower()))
        explicit_multi = add_all or bool(
            low_tokens & {"all", "songs", "tracks", "gano", "gaano", "sabhi", "saare", "sare"}
        )
        artist_multi = bool(
            q_collapsed
            and len(matches) > 1
            and any(q_collapsed in _collapse_alnum(m.artist) for m in matches)
            and not any(q_collapsed in _collapse_alnum(m.title) for m in matches)
        )
        if explicit_multi or artist_multi:
            selected = matches
        else:
            single = find_matching_song(q_item, library)
            selected = [single] if single else []

        for song in selected:
            if song.id not in seen_ids:
                seen_ids.add(song.id)
                resolved.append(song)
    return resolved


def _normalize_query_list(*raw_values: Any) -> list[str]:
    """Normalize string or sequence tool inputs into deduplicated query strings."""
    items: list[str] = []
    for raw in raw_values:
        if not raw:
            continue
        seq = [raw] if isinstance(raw, str) else (list(raw) if isinstance(raw, (list, tuple, set)) else [])
        for elem in seq:
            text = str(elem).strip()
            if not text:
                continue
            parts = re.split(r"\s*,\s*(?:and\s+)?", text, flags=re.IGNORECASE) if isinstance(raw, str) and "," in text else [text]
            for part in parts:
                cleaned = re.sub(r"^(?:and\s+)", "", part.strip(), flags=re.IGNORECASE).strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
    return items


def _filter_songs_by_exclusions(candidates: list[Song], exclude_queries: list[str]) -> list[Song]:
    """Remove any candidate tracks matching any artist or song query in exclude_queries."""
    if not exclude_queries:
        return candidates
    excluded_ids: set[int] = set()
    for ex_q in exclude_queries:
        for matched in find_matching_songs(ex_q, candidates):
            excluded_ids.add(matched.id)
    return [song for song in candidates if song.id not in excluded_ids]


def _select_library_songs_for_playlist(
    queries: list[str],
    exclude_queries: list[str],
    library: list[Song],
    *,
    add_all: bool = False,
    include_all: bool = False,
) -> list[Song]:
    """Select library tracks from include queries (or full library when excluding) minus exclusions."""
    has_wildcard = any(
        q.strip().lower() in {"*", "all", "all songs", "sabhi", "saare", "sare", "library"}
        for q in queries
    )
    if include_all or has_wildcard or (not queries and exclude_queries):
        selected = list(library)
    else:
        selected = _resolve_playlist_song_queries(queries, library, add_all=add_all)
    return _filter_songs_by_exclusions(selected, exclude_queries)


def _format_song_list_preview(titles: list[str], limit: int = 8) -> str:
    """Format added song titles concisely for chat replies and TTS."""
    if len(titles) <= limit:
        return ", ".join(titles)
    shown = ", ".join(titles[:limit])
    return f"{shown}, and {len(titles) - limit} more"


def _find_matching_playlist(query: str, playlists: list[Any]) -> Any | None:
    """Resolve a playlist cleanly by numeric ID, exact name match, or substring match."""
    q = query.strip()
    if not q:
        return None
    if q.isdigit():
        q_id = int(q)
        return next((p for p in playlists if p.id == q_id), None)
    q_low = q.lower()
    exact = next((p for p in playlists if p.name.strip().lower() == q_low), None)
    if exact:
        return exact
    return next((p for p in playlists if q_low in p.name.lower()), None)


async def execute_nova_tool(
    name: str,
    args: dict[str, Any],
    session: AsyncSession,
    actor: str = "NOVA",
) -> dict[str, Any]:
    """Execute a radio station tool with full autonomous privileges."""
    radio_service = RadioService(session)
    radio_repo = RadioRepository(session)

    # Normalize tool aliases generated by LLM variants
    alias_map: dict[str, Any] = {
        "get_schedules": "list_schedules",
        "get_schedule": "list_schedules",
        "stop_playback": ("control_playback", {"action": "stop"}),
        "pause_playback": ("control_playback", {"action": "pause"}),
        "resume_playback": ("control_playback", {"action": "resume"}),
        "skip_track": ("control_playback", {"action": "skip"}),
        "get_news": "broadcast_news",
        "announce_on_air": "deliver_announcement",
    }
    if name in alias_map:
        mapped = alias_map[name]
        if isinstance(mapped, tuple):
            name, extra_args = mapped
            args = {**extra_args, **args}
        else:
            name = mapped

    try:
        if name == "play_song":
            song_query = str(args.get("song_query", "")).strip()
            library = list(await radio_repo.list_songs())
            song = find_matching_song(song_query, library)
            if not song:
                sample = [{"id": s.id, "title": s.title, "artist": s.artist} for s in library[:8]]
                return {
                    "status": "not_found",
                    "query": song_query,
                    "message": f"Song '{song_query}' was not found in the station library.",
                    "available_library_sample": sample,
                }
            state = await radio_service.play(song.id, actor)
            return {
                "status": "playing",
                "song_id": song.id,
                "title": song.title,
                "artist": song.artist,
                "duration_seconds": song.duration_seconds,
                "playback_status": state.status,
                "message": f"Now broadcasting '{song.title}' by {song.artist} on air.",
            }

        elif name == "control_playback":
            action = str(args.get("action", "")).lower().strip()
            if action in {"play", "resume"}:
                state = await radio_service.play(None, actor)
            elif action in {"pause", "stop", "skip", "previous"}:
                state = await radio_service.command(action, actor)
            else:
                return {"status": "error", "message": f"Unsupported action '{action}'"}
            return {
                "status": "success",
                "action": action,
                "playback_status": state.status,
                "current_song": state.current_song.title if state.current_song else None,
            }

        elif name == "set_volume":
            level = max(0, min(100, int(args.get("level", 50))))
            state = await radio_service.set_volume(level, actor)
            return {"status": "success", "volume": level, "message": f"Volume set to {level}%."}

        elif name == "get_station_status":
            state = await radio_service.state()
            station_state = await radio_repo.get_state()
            return {
                "status": "success",
                "mode": station_state.mode.value,
                "playback_status": state.status,
                "volume": state.volume,
                "current_song": {
                    "id": state.current_song.id,
                    "title": state.current_song.title,
                    "artist": state.current_song.artist,
                    "duration_seconds": state.current_song.duration_seconds,
                } if state.current_song else None,
                "queue_count": len(state.queue),
                "next_in_queue": state.queue[0].title if state.queue else None,
            }

        elif name == "set_autopilot":
            enabled = bool(args.get("enabled", True))
            from services.ai import AIService
            ai_status = await AIService(session).set_autopilot(enabled, actor)
            return {
                "status": "success",
                "mode": ai_status.mode,
                "autopilot_enabled": ai_status.autopilot_enabled,
                "message": f"Station switched to {'AUTOPILOT' if enabled else 'MANUAL'} mode.",
            }

        elif name == "list_library":
            query = str(args.get("query") or "").strip()
            exclude_list = _normalize_query_list(args.get("exclude_artists"), args.get("exclude_queries"))
            all_songs = list(await radio_repo.list_songs())
            songs = find_matching_songs(query, all_songs) if query else all_songs
            if exclude_list:
                songs = _filter_songs_by_exclusions(songs, exclude_list)
            artist_counts: dict[str, int] = {}
            for s in songs:
                artist_name = (s.artist or "Unknown Artist").strip()
                artist_counts[artist_name] = artist_counts.get(artist_name, 0) + 1
            return {
                "status": "success",
                "count": len(songs),
                "total_library_count": len(all_songs),
                "artist_counts": dict(sorted(artist_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
                "songs": [
                    {"id": s.id, "title": s.title, "artist": s.artist}
                    for s in songs[:25]
                ],
                "truncated": len(songs) > 25,
                "message": (
                    f"Found {len(songs)} matching track(s) out of {len(all_songs)} in the station library."
                    if songs
                    else f"No tracks matched in the station library ({len(all_songs)} total songs)."
                ),
            }

        elif name == "enqueue_song":
            song_query = str(args.get("song_query", "")).strip()
            library = list(await radio_repo.list_songs())
            song = find_matching_song(song_query, library)
            if not song:
                return {"status": "not_found", "message": f"Song '{song_query}' not found in library."}
            state = await radio_service.enqueue_song(song.id, actor)
            return {
                "status": "queued",
                "song_id": song.id,
                "title": song.title,
                "artist": song.artist,
                "queue_count": len(state.queue),
                "message": f"Queued '{song.title}' to play next.",
            }

        elif name == "clear_queue":
            state = await radio_service.clear_queue(actor)
            return {"status": "success", "message": "Broadcast queue cleared."}

        elif name == "list_playlists":
            playlists = list(await radio_repo.list_playlists())
            return {
                "status": "success",
                "playlists": [{"id": p.id, "name": p.name, "song_count": len(p.items)} for p in playlists],
            }

        elif name == "get_playlist":
            query = str(args.get("playlist_name_or_id", "")).strip()
            playlists = list(await radio_repo.list_playlists())
            matched = _find_matching_playlist(query, playlists)
            target = await radio_repo.get_playlist(matched.id) if matched else None
            if not target:
                return {"status": "not_found", "message": f"Playlist '{query}' not found."}
            return {
                "status": "success",
                "id": target.id,
                "name": target.name,
                "songs": [{"id": item.song.id, "title": item.song.title, "artist": item.song.artist} for item in target.items],
            }

        elif name == "create_playlist":
            name_val = str(args.get("name", "Nova Mix")).strip() or "Nova Mix"
            desc = str(args.get("description", "Curated by NOVA")).strip()
            queries_list = _normalize_query_list(args.get("song_queries"), args.get("song_query"))
            exclude_list = _normalize_query_list(args.get("exclude_artists"), args.get("exclude_queries"))
            add_all = bool(args.get("add_all", False))
            include_all = bool(args.get("include_all") or args.get("all_songs", False))

            # Ensure unique name to avoid Postgres unique constraint violations
            existing_pls = list(await radio_repo.list_playlists())
            existing_names = {p.name.lower() for p in existing_pls}
            final_name = name_val
            counter = 2
            while final_name.lower() in existing_names:
                final_name = f"{name_val} ({counter})"
                counter += 1

            playlist = await radio_service.create_playlist(PlaylistCreate(name=final_name, description=desc))

            added_songs = []
            if queries_list or exclude_list or include_all:
                library = list(await radio_repo.list_songs())
                selected = _select_library_songs_for_playlist(
                    queries_list,
                    exclude_list,
                    library,
                    add_all=add_all,
                    include_all=include_all,
                )
                for matched in selected:
                    await radio_repo.add_to_playlist(playlist, matched)
                    added_songs.append({"id": matched.id, "title": matched.title, "artist": matched.artist})

            await session.commit()
            await radio_service.emit_state()

            preview = _format_song_list_preview([s["title"] for s in added_songs])
            msg = (
                f"Playlist '{playlist.name}' created with {len(added_songs)} song(s): {preview}."
                if added_songs
                else f"Playlist '{playlist.name}' created with 0 song(s)."
            )
            return {
                "status": "created",
                "playlist_id": playlist.id,
                "name": playlist.name,
                "added_count": len(added_songs),
                "added_songs": added_songs[:25],
                "message": msg,
            }

        elif name == "play_playlist":
            query = str(args.get("playlist_name_or_id", "")).strip()
            interrupt = bool(args.get("interrupt_current", False))
            playlists = list(await radio_repo.list_playlists())
            target_id = None
            if query.isdigit():
                target_id = int(query)
            else:
                for p in playlists:
                    if query.lower() in p.name.lower():
                        target_id = p.id
                        break
            if target_id is None:
                return {"status": "not_found", "message": f"Playlist '{query}' not found."}
            state = await radio_service.run_playlist(target_id, actor, interrupt_current=interrupt)
            return {
                "status": "playing_playlist",
                "playlist_id": target_id,
                "interrupt_current": interrupt,
                "message": f"Playlist started on broadcast.",
            }

        elif name == "add_song_to_playlist":
            pl_query = str(args.get("playlist_name_or_id", "")).strip()
            song_query = str(args.get("song_query", "")).strip()
            queries_list = _normalize_query_list(args.get("song_queries"), song_query)
            exclude_list = _normalize_query_list(args.get("exclude_artists"), args.get("exclude_queries"))
            add_all = bool(args.get("add_all", False))
            include_all = bool(args.get("include_all") or args.get("all_songs", False))

            playlists = list(await radio_repo.list_playlists())
            matched_pl = _find_matching_playlist(pl_query, playlists)
            target_pl = await radio_repo.get_playlist(matched_pl.id) if matched_pl else None
            if not target_pl:
                return {"status": "not_found", "message": f"Playlist '{pl_query}' not found."}

            library = list(await radio_repo.list_songs())
            songs_to_add = _select_library_songs_for_playlist(
                queries_list,
                exclude_list,
                library,
                add_all=add_all,
                include_all=include_all,
            )

            if not songs_to_add:
                filter_desc = ", ".join(exclude_list) if exclude_list else (song_query or ", ".join(queries_list) or pl_query)
                return {"status": "not_found", "message": f"No songs matching '{filter_desc}' found in library."}

            existing_ids = {item.song_id for item in target_pl.items}
            added_titles: list[str] = []
            already_present: list[str] = []
            for s in songs_to_add:
                await radio_repo.add_to_playlist(target_pl, s)
                if s.id in existing_ids:
                    already_present.append(s.title)
                else:
                    existing_ids.add(s.id)
                    added_titles.append(s.title)

            await radio_service.emit_state()
            if added_titles:
                msg = f"Added {len(added_titles)} song(s) to playlist '{target_pl.name}': {_format_song_list_preview(added_titles)}."
            else:
                msg = f"All matching songs ({len(already_present)}) are already in playlist '{target_pl.name}'."
            return {
                "status": "added",
                "playlist": target_pl.name,
                "song": added_titles[0] if len(added_titles) == 1 else None,
                "added_count": len(added_titles),
                "added_songs": added_titles[:25],
                "already_in_playlist": already_present[:25],
                "message": msg,
            }

        elif name == "schedule_event":
            sched_name = str(args.get("name", "Scheduled Broadcast")).strip()
            event_type = str(args.get("event_type", "playlist")).strip().lower()
            run_at_str = str(args.get("run_at", "")).strip()
            playlist_name = str(args.get("playlist_name_or_id", "")).strip()
            prep_minutes = int(args.get("prep_minutes", 5))
            duration_seconds = int(args.get("duration_seconds", 60))

            # Robust schedule time parsing with local station timezone (Asia/Kolkata / IST)
            station_tz = ZoneInfo("Asia/Kolkata")
            run_at_dt = parse_schedule_time(run_at_str, "Asia/Kolkata")

            resolved_playlist_id = None
            if event_type == "playlist" and playlist_name:
                playlists = list(await radio_repo.list_playlists())
                if playlist_name.isdigit():
                    resolved_playlist_id = int(playlist_name)
                else:
                    for p in playlists:
                        if playlist_name.lower() in p.name.lower():
                            resolved_playlist_id = p.id
                            break

            metadata = {}
            if event_type == "news":
                metadata = {
                    "preparation_minutes": prep_minutes,
                    "duration_seconds": duration_seconds,
                    "mix": ["headlines", "weather", "station"],
                }

            sched = await radio_service.schedule(
                ScheduleCreate(
                    name=sched_name,
                    event_type=event_type,
                    playlist_id=resolved_playlist_id,
                    run_at=run_at_dt,
                    enabled=True,
                    metadata_json=metadata,
                )
            )
            await session.commit()
            from scheduler.service import station_scheduler
            station_scheduler.register_schedule(
                sched.id,
                sched.event_type,
                sched.playlist_id,
                sched.run_at,
                sched.metadata_json,
            )
            await radio_service.emit_state()

            local_time_display = sched.run_at.astimezone(station_tz).strftime("%I:%M %p").lstrip("0")
            local_date_display = sched.run_at.astimezone(station_tz).strftime("%Y-%m-%d %I:%M %p IST")
            return {
                "status": "scheduled",
                "id": sched.id,
                "name": sched.name,
                "event_type": sched.event_type,
                "run_at": sched.run_at.isoformat(),
                "local_time": local_date_display,
                "message": f"Scheduled '{sched.name}' ({sched.event_type}) for {local_time_display} today ({local_date_display}).",
            }

        elif name == "list_schedules":
            schedules = list(await radio_repo.list_schedules(upcoming_only=True))
            station_tz = ZoneInfo("Asia/Kolkata")
            return {
                "status": "success",
                "schedules": [
                    {
                        "id": s.id,
                        "name": s.name,
                        "event_type": s.event_type,
                        "run_at": s.run_at.isoformat(),
                        "local_time": s.run_at.astimezone(station_tz).strftime("%I:%M %p IST"),
                        "enabled": s.enabled,
                    }
                    for s in schedules
                ],
            }

        elif name == "delete_schedule":
            sched_id = int(args.get("schedule_id", 0))
            sched = await radio_repo.get_schedule(sched_id)
            if not sched:
                return {"status": "not_found", "message": f"Schedule {sched_id} not found."}
            await radio_repo.delete_schedule(sched)
            return {"status": "deleted", "schedule_id": sched_id, "message": f"Schedule {sched_id} removed."}

        elif name == "search_music_online":
            query = str(args.get("query", "")).strip()
            results = await MusicDiscoveryTool().search(query, 5)
            return {"status": "success", "query": query, "results": results}

        elif name == "search_youtube":
            query = str(args.get("query", "")).strip()
            url, autoplay = await YouTubeTool().play_url(query)
            return {"status": "success", "query": query, "url": url, "autoplay": autoplay}

        elif name == "compose_rj_script":
            topic = str(args.get("topic_or_mood", "station bridge")).strip()
            script = ScriptTool.compose(topic)
            return {"status": "success", "topic": topic, "script": script}

        elif name in {"get_weather", "weather"}:
            from tools.weather_tool import WeatherTool
            city = str(args.get("city") or "").strip() or None
            data = await WeatherTool.fetch(city)
            if not data:
                return {"status": "unavailable", "message": f"Live weather is currently unavailable for {city or 'the station city'}."}
            return {"status": "success", "weather": data, "message": data["summary_en"]}

        elif name in {"deliver_announcement", "announce_on_air"}:
            kind = str(args.get("announcement_type") or "announcement").strip()
            if kind not in {"rj_intro", "weather", "time", "announcement"}:
                kind = "announcement"
            spoken_text = str(args.get("spoken_text") or "").strip()
            if not spoken_text:
                if kind == "time":
                    now_ist = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%I:%M %p").lstrip("0")
                    spoken_text = f"RadioPilot AI पर अभी वक्त हुआ है {now_ist}, बने रहिए अच्छे संगीत के साथ।"
                elif kind == "weather":
                    from tools.weather_tool import WeatherTool
                    spoken_text = await WeatherTool.hindi_bullet()
                else:
                    spoken_text = ScriptTool.compose("short station intro")
            duck_percent = max(15, min(30, int(args.get("duck_percent", 15) or 15)))
            announcement = await radio_service.start_announcement(
                spoken_text,
                kind=kind,
                duck_percent=duck_percent,
                actor="nova_rj",
            )
            return {
                "status": "ducking_announcement",
                "duck_percent": duck_percent,
                "announcement": announcement,
                "message": spoken_text,
            }

        elif name in {"broadcast_news", "get_news"}:
            from tools.news_tool import NewsTool
            duration = int(args.get("duration_seconds", 60))
            bulletin = await NewsTool.automatic_bulletin(duration)
            await radio_service.start_live_news_broadcast(
                bulletin.get("bullets") or [],
                duration,
                actor="nova_news",
            )

            return {
                "status": "broadcasting",
                "duration_seconds": duration,
                "language": "hi",
                "bulletin": bulletin,
                "message": f"लाइव न्यूज़ बुलेटिन अब सरल हिंदी में ऑन एयर चल रहा है:\n{bulletin.get('script')}",
            }

        elif name == "get_listener_recommendations":
            limit = max(1, min(25, int(args.get("limit", 8))))
            state = await radio_service.get_engagement_state(limit=limit)
            return {
                "status": "success",
                "recommendations": [
                    {
                        "id": item.song.id,
                        "title": item.song.title,
                        "artist": item.song.artist,
                        "likes": item.likes,
                        "fires": item.fires,
                        "upvotes": item.upvotes,
                        "score": item.score,
                    }
                    for item in state.recommendations
                ],
            }

        return {"status": "error", "message": f"Unknown tool '{name}'"}

    except Exception as ex:
        logger.exception("Error executing Nova tool '%s': %s", name, ex)
        return {"status": "error", "error": str(ex)}


def detect_direct_station_intent(prompt: str) -> tuple[str, dict[str, Any]] | None:
    """Fast deterministic parser for unambiguous direct transport/station commands only."""
    p = prompt.strip().lower()

    # Rule 1: Never intercept questions, inquiries, or negations
    if any(q in p for q in ["?", "why", "how", "what", "where", "when", "can you", "could you", "would you", "kya", "kyun", "kaise", "kahan", "kab"]):
        return None
    if any(neg in p for neg in ["don't", "dont", "do not", "never", "mat", "nahi", "na "]):
        return None

    # Rule 2: Limit direct transport matching to concise imperative commands (<= 6 words, <= 45 chars)
    words = p.split()
    if len(words) > 6 or len(p) > 45:
        return None

    # Autopilot switches
    if p in {"start autopilot", "turn on autopilot", "enable autopilot", "autopilot on", "autopilot chalu", "autopilot chalao", "ऑटोपायलट चालू"}:
        return ("set_autopilot", {"enabled": True})
    if p in {"stop autopilot", "turn off autopilot", "disable autopilot", "autopilot off", "manual mode", "manual chalu", "manual chalao", "ऑटोपायलट बंद"}:
        return ("set_autopilot", {"enabled": False})

    # Playback transport
    if p in {"pause", "pause music", "stop music", "gaana roko", "gaana rok do", "music rok do", "pause radio", "रुक जाओ", "पॉज़ करो", "पॉज़", "रोको"}:
        return ("control_playback", {"action": "pause"})
    if p in {"resume", "resume music", "continue music", "play music", "gaana chalao", "continue", "रेज़्यूम करो", "चालू करो", "रेज़्यूम"}:
        return ("control_playback", {"action": "resume"})
    if p in {"skip", "skip song", "next", "next song", "next track", "skip track", "agla gaana", "अगला गाना", "आगे बढ़ाओ", "नेक्स्ट"}:
        return ("control_playback", {"action": "skip"})
    if p in {"previous", "previous song", "prev", "pichla gaana", "पिछला गाना", "प्रीवियस"}:
        return ("control_playback", {"action": "previous"})
    if p in {"stop", "stop playback", "stop radio", "बंद करो", "गाना बंद करो"}:
        return ("control_playback", {"action": "stop"})

    # Volume controls (e.g. "volume 80", "vol 70", "awaz 50")
    vol_match = re.match(r"^(?:volume|vol|awaz|sound|आवाज़)\s*(?:to|ko|pe|at|=|set to)?\s*(\d{1,3})%?$", p)
    if vol_match:
        lvl = max(0, min(100, int(vol_match.group(1))))
        return ("set_volume", {"level": lvl})

    # Clear queue
    if p in {"clear queue", "clear live queue", "queue saaf karo", "क्यू साफ़ करो", "clr", "clear"}:
        return ("clear_queue", {})

    # Station status
    if p in {"station status", "what is playing", "current song", "kya chal raha hai", "status", "क्या बज रहा है"}:
        return ("get_station_status", {})

    # Direct play song (e.g. "play Mala", "play Black Ride", "Mala bajao")
    play_match = (
        re.match(r"^(?:please\s+)?(?:play|chalao|bajao)\s+(?:song\s+|gaana\s+)?([a-zA-Z0-9\s\-_]+)$", p) or
        re.match(r"^([a-zA-Z0-9\s\-_]+)\s+(?:gaana\s+)?(?:chalao|bajao|baja do|chala do|play karo)$", p) or
        re.match(r"^(?:कृपया\s*)?(?:गाना\s*)?([a-zA-Z0-9\s\-_]+)\s*(?:बजाओ|चलाओ)$", prompt)
    )
    if play_match:
        cand = play_match.group(1).strip()
        if len(cand) >= 2 and not any(w in cand for w in ["autopilot", "playlist", "status", "queue", "news", "script", "help", "joke", "shayari"]):
            return ("play_song", {"song_query": cand})

    return None


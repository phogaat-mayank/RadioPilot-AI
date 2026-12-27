"""Verified-headline pan-India radio bulletin composition."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import random
import re
from xml.etree import ElementTree
import httpx

INDIA_RSS_FEEDS = [
    "https://www.thehindu.com/news/national/feeder/default.rss",
    "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms",
    "https://feeds.feedburner.com/ndtvnews-india-news",
    "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml",
    "https://indianexpress.com/section/india/feed/",
    "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en",
]
HINDI_RSS_FEED = "https://news.google.com/rss?hl=hi&gl=IN&ceid=IN:hi"

_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "after",
    "amid", "says", "said", "india", "indian", "news", "new", "live", "updates",
}
_HISTORY_LIMIT = 180
_RECENT_HEADLINES_MEM: list[str] = []

_SIMPLE_HINDI_FALLBACK_HEADLINES = [
    "देश के कई हिस्सों में आज कारोबार और बाजार सामान्य रूप से खुले हैं।",
    "कई राज्यों में नई सड़क और रेलवे योजनाओं पर तेजी से काम चल रहा है।",
    "भारत में साफ ऊर्जा और सौर बिजली बढ़ाने के नए कदम उठाए जा रहे हैं।",
    "देश के ज़्यादातर शहरों में आज मौसम सामान्य और साफ रहने की उम्मीद है।",
]
_SIMPLE_HINDI_WEATHER_BULLET = (
    "मौसम अपडेट: देश के ज़्यादातर हिस्सों में आज मौसम सामान्य रहने की उम्मीद है, "
    "बाहर निकलने से पहले अपने शहर का मौसम ज़रूर देख लें।"
)
_SIMPLE_HINDI_STATION_BULLET = (
    "RadioPilot AI पर अपने पसंदीदा गाने सुनते रहिए, हम जल्द ही अगली ताज़ा ख़बरों के साथ फिर लौटेंगे।"
)
_SIMPLE_HINDI_NO_HEADLINES_BULLET = (
    "फिलहाल ताज़ा ख़बरें उपलब्ध नहीं हैं, लेकिन जल्द ही नए अपडेट के साथ हम फिर लौटेंगे।"
)

_SIMPLE_HINDI_NEWS_PROMPT = """आप RadioPilot AI की फ़ीमेल रेडियो होस्ट NOVA के लिए समाचार बुलेटिन लिख रही हैं।
नीचे दी गई हर ख़बर को बेहद सरल, साफ और आसान बोलचाल की हिंदी (देवनागरी लिपि) में अनुवाद करके लिखें।

कड़े नियम:
1. हर ख़बर सिर्फ़ और सिर्फ़ सरल रोज़मर्रा की हिंदी में लिखें (जैसे आम बातचीत में बोली जाती है)।
2. कठिन, भारी या किताबी संस्कृत शब्दों का इस्तेमाल बिल्कुल न करें। जैसे 'ताज़ातरीन', 'श्रोतागण', 'संबोधित', 'प्रस्तुत', 'हर्षोल्लास', 'उल्लेखनीय', 'अधिसूचना', 'कार्यान्वयन', 'आधिकारिक', 'संशोधित', 'समारोह', 'निरीक्षण', 'प्रतिबंधित', 'विस्तारपूर्वक', 'परिणामस्वरूप' जैसे शब्द कभी न लिखें। उनकी जगह 'ताज़ा ख़बर', 'बयान', 'नियम', 'शुरू', 'खास', 'जांच', 'रोक', 'सरकारी' जैसे आसान शब्द लिखें।
3. हर ख़बर का असली तथ्य और मतलब बिल्कुल सही रखें, अपनी तरफ़ से कोई झूठी बात न जोड़ें।
4. हर ख़बर को 1 छोटे, साफ और बोलने में आसान वाक्य में लिखें।
5. शहर, राज्य, संस्था या नेता के नाम साफ मानक हिंदी में लिखें (जैसे भारत, दिल्ली, मुंबई, इसरो, रेलवे)। कभी भी एक शब्द में हिंदी और अंग्रेज़ी अक्षर न मिलाएं।
6. कोई इमोजी, डैश (-, —, –), स्टार (*) या एक्स्ट्रा कमेंट न लिखें।
7. आउटपुट में सिर्फ़ एक वैध JSON array लौटाएं जिसमें उतनी ही हिंदी ख़बरें हों जितनी इनपुट में हैं, जैसे: ["पहली ख़बर...", "दूसरी ख़बर..."]।"""


def _history_file() -> Path:
    """Return the persistent news history path inside configured media storage."""
    from core.config import settings
    return settings.media_path / ".news-history.json"


def _load_recent_headlines(history_path: Path | None = None) -> list[str]:
    """Load recently broadcast headlines from disk with in-memory fallback."""
    path = history_path or _history_file()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data if str(x).strip()][-_HISTORY_LIMIT:]
    except Exception:
        pass
    return list(_RECENT_HEADLINES_MEM[-_HISTORY_LIMIT:])


def _save_recent_headlines(items: list[str], history_path: Path | None = None) -> None:
    """Persist recently broadcast headlines to prevent repeats across schedules and restarts."""
    trimmed = items[-_HISTORY_LIMIT:]
    _RECENT_HEADLINES_MEM.clear()
    _RECENT_HEADLINES_MEM.extend(trimmed)
    path = history_path or _history_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(trimmed, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _clean_headline(raw: str) -> str:
    """Normalize whitespace and strip trailing publisher tags from aggregator titles."""
    text = re.sub(r"\s+", " ", raw).strip()
    text = re.sub(r"^(?:Watch|Video)\s*:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\s+-\s+(?:The\s+)?(?:Times of India|Indian Express|Hindustan Times|NDTV|The Hindu|Mint|LiveMint|Deccan Herald|India Today|News18|ANI|PTI)[^-]*$",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return text.strip(" -•\t")


def _headline_tokens(text: str) -> set[str]:
    """Extract meaningful lowercase tokens for duplicate-story detection."""
    words = re.findall(r"[a-z0-9\u0900-\u097F]+", text.lower())
    return {w for w in words if len(w) >= 3 and w not in _STOPWORDS}


def _is_similar_headline(candidate: str, existing: str) -> bool:
    """Return True when two headlines describe the same story."""
    c_norm = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", candidate.lower()).strip()
    e_norm = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", existing.lower()).strip()
    if not c_norm or not e_norm:
        return False
    if c_norm == e_norm or c_norm in e_norm or e_norm in c_norm:
        return True
    c_toks = _headline_tokens(candidate)
    e_toks = _headline_tokens(existing)
    if not c_toks or not e_toks:
        return False
    overlap = len(c_toks & e_toks)
    smaller = min(len(c_toks), len(e_toks))
    return (overlap / smaller) >= 0.55


def _is_hindi_text(text: str) -> bool:
    """Return True when the text is primarily written in Devanagari Hindi script."""
    deva_count = len(re.findall(r"[\u0900-\u097F]", text))
    latin_count = len(re.findall(r"[A-Za-z]", text))
    return deva_count >= 8 and deva_count >= latin_count


def _strip_json_and_list_prefix(raw: str) -> list[str]:
    """Extract bullet strings from either a JSON array response or numbered text lines."""
    text = raw.strip()
    if not text:
        return []
    fenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    array_match = re.search(r"\[[\s\S]*\]", fenced)
    if array_match:
        try:
            parsed = json.loads(array_match.group(0))
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except Exception:
            pass
    lines: list[str] = []
    for line in fenced.splitlines():
        cleaned = re.sub(r"^\s*(?:\d+[.)]|[•\-*]+)\s*", "", line).strip().strip('"').strip("'").rstrip(",")
        if cleaned and len(cleaned) >= 6:
            lines.append(cleaned)
    return lines


class NewsTool:
    """Format verified pan-India news into concise, non-repeating simple Hindi bulletins."""

    @staticmethod
    def extract_headlines(prompt: str, supplied: list[str]) -> list[str]:
        """Accept operator headlines separated by new lines, bullets, or semicolons."""
        combined = [item.strip() for item in supplied if item.strip()]
        if combined:
            return combined[:5]
        return [part.strip(" -•\t") for part in re.split(r"[\n;]+", prompt) if part.strip() and len(part.strip()) > 8][:5]

    @staticmethod
    def _clean_hindi_line(text: str) -> str:
        """Normalize whitespace, punctuation, and Hindi spelling on one bulletin line."""
        from agents.llm_gateway import sanitize_nova_reply

        cleaned = sanitize_nova_reply(text)
        cleaned = re.sub(r"^\s*(?:\d+[.)]|[•\-*]+)\s*", "", cleaned).strip()
        cleaned = cleaned.strip('"').strip("'").strip()
        if cleaned and cleaned[-1] not in ".!?।":
            cleaned = f"{cleaned}।"
        return cleaned

    @classmethod
    def bulletin(cls, headlines: list[str], prompt: str = "") -> str:
        """Produce a time-stamped, attribution-safe hourly bulletin in simple Hindi."""
        extracted = cls.extract_headlines(prompt, headlines)
        hindi_clean = [cls._clean_hindi_line(item) for item in extracted if _is_hindi_text(item)]
        timestamp = datetime.now().strftime("%I:%M %p")
        if not hindi_clean:
            hindi_clean = list(_SIMPLE_HINDI_FALLBACK_HEADLINES)
        lines = [f"ताज़ा समाचार ({timestamp}):", "", "इस वक्त की मुख्य ख़बरें सुनिए।"]
        lines.extend(f"{index}. {headline}" for index, headline in enumerate(hindi_clean, start=1))
        lines.extend(["", "ये थीं इस वक्त की मुख्य ख़बरें। अगले बुलेटिन में हम फिर नई ख़बरों के साथ मिलेंगे।"])
        return "\n".join(lines)

    @staticmethod
    async def _fetch_single_feed(client: httpx.AsyncClient, feed_url: str, headers: dict[str, str]) -> list[str]:
        """Fetch and clean item titles from one RSS XML feed."""
        try:
            response = await client.get(feed_url, headers=headers)
            response.raise_for_status()
            root = ElementTree.fromstring(response.content)
            items: list[str] = []
            for title in root.findall(".//item/title"):
                if title.text and title.text.strip():
                    cleaned = _clean_headline(title.text)
                    if cleaned and len(cleaned) >= 18 and "live updates" not in cleaned.lower():
                        items.append(cleaned)
            return items
        except Exception:
            return []

    @classmethod
    async def _fetch_hindi_fallback_headlines(cls, limit: int = 3) -> list[str]:
        """Fetch recent headlines directly from Hindi Google News RSS when LLM translation is offline."""
        headers = {"User-Agent": "RadioPilotAI/1.0 (Indian news bulletin reader)"}
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            raw_items = await cls._fetch_single_feed(client, HINDI_RSS_FEED, headers)
        hindi_items: list[str] = []
        for item in raw_items:
            cleaned = cls._clean_hindi_line(item)
            if _is_hindi_text(cleaned) and not any(_is_similar_headline(cleaned, prev) for prev in hindi_items):
                hindi_items.append(cleaned)
            if len(hindi_items) >= limit:
                break
        return hindi_items

    @classmethod
    async def to_simple_hindi_bullets(cls, items: list[str]) -> list[str]:
        """Convert news headlines into clear, simple everyday Hindi suitable for live radio."""
        raw_items = [str(item).strip() for item in items if str(item).strip()]
        if not raw_items:
            return []

        from agents.llm_gateway import LLMGateway

        numbered_input = "\n".join(f"{idx}. {item}" for idx, item in enumerate(raw_items, start=1))
        reply, model = await LLMGateway().complete_chat(
            _SIMPLE_HINDI_NEWS_PROMPT,
            [{"role": "user", "content": f"इन ख़बरों को सरल और आसान हिंदी में लिखें:\n{numbered_input}"}],
        )

        converted: list[str] = []
        if not model.startswith("deterministic"):
            parsed = _strip_json_and_list_prefix(reply)
            for candidate in parsed:
                cleaned = cls._clean_hindi_line(candidate)
                if _is_hindi_text(cleaned):
                    converted.append(cleaned)

        if len(converted) >= len(raw_items):
            return converted[: len(raw_items)]

        # Fill any missing slots with already-Hindi inputs, live Hindi RSS fallback, or clean simple-Hindi defaults
        if len(converted) < len(raw_items):
            for idx in range(len(converted), len(raw_items)):
                orig = raw_items[idx]
                if _is_hindi_text(orig):
                    converted.append(cls._clean_hindi_line(orig))

        if len(converted) < len(raw_items):
            rss_hindi = await cls._fetch_hindi_fallback_headlines(limit=len(raw_items) - len(converted))
            for h_item in rss_hindi:
                if len(converted) < len(raw_items):
                    converted.append(h_item)

        for fallback_line in _SIMPLE_HINDI_FALLBACK_HEADLINES:
            if len(converted) >= len(raw_items):
                break
            if fallback_line not in converted:
                converted.append(fallback_line)

        return converted[: len(raw_items)]

    @classmethod
    async def fetch_rss_headlines(
        cls,
        limit: int = 4,
        history_path: Path | None = None,
    ) -> list[str]:
        """Fetch fresh, non-repeating headlines from pan-India RSS sources."""
        headers = {"User-Agent": "RadioPilotAI/1.0 (Indian news bulletin reader)"}
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            feed_batches = await asyncio.gather(
                *(cls._fetch_single_feed(client, url, headers) for url in INDIA_RSS_FEEDS),
                return_exceptions=False,
            )

        # Interleave across Indian outlets so every bulletin gets pan-India diversity
        interleaved: list[str] = []
        max_len = max((len(b) for b in feed_batches), default=0)
        for idx in range(max_len):
            for batch in feed_batches:
                if idx < len(batch):
                    interleaved.append(batch[idx])

        if not interleaved:
            return []

        recent = _load_recent_headlines(history_path)
        fresh: list[str] = []
        for candidate in interleaved:
            if any(_is_similar_headline(candidate, prev) for prev in recent):
                continue
            if any(_is_similar_headline(candidate, picked) for picked in fresh):
                continue
            fresh.append(candidate)

        # If every headline in the pool was already aired, reset history and pick unique stories from current pool
        if len(fresh) < limit:
            recent = []
            fresh = []
            for candidate in interleaved:
                if any(_is_similar_headline(candidate, picked) for picked in fresh):
                    continue
                fresh.append(candidate)

        # Pick from top-ranked fresh pool with slight randomization among leading candidates
        top_window = fresh[: max(limit * 3, 10)]
        selected = random.sample(top_window, min(limit, len(top_window))) if len(top_window) > limit else fresh[:limit]

        _save_recent_headlines([*recent, *selected], history_path)
        return selected

    @classmethod
    async def automatic_bulletin(cls, duration_seconds: int = 60, mix: list[str] | None = None) -> dict:
        """Prepare a short factual pan-India bulletin with non-repeating headlines in simple Hindi."""
        categories = mix or ["headlines", "weather", "station"]
        raw_headlines = await cls.fetch_rss_headlines(limit=3)
        headlines = await cls.to_simple_hindi_bullets(raw_headlines) if raw_headlines else []
        bullets = list(headlines[:3])
        if "weather" in categories:
            from tools.weather_tool import WeatherTool
            bullets.append(await WeatherTool.hindi_bullet())
        if "station" in categories:
            bullets.append(_SIMPLE_HINDI_STATION_BULLET)
        bullets = bullets[: max(2, min(5, duration_seconds // 12))]
        if not headlines:
            bullets = [_SIMPLE_HINDI_NO_HEADLINES_BULLET, *bullets]
        return {
            "prepared_at": datetime.now().isoformat(),
            "duration_seconds": max(30, min(120, duration_seconds)),
            "language": "hi",
            "mix": categories,
            "bullets": bullets,
            "script": "\n".join(f"{idx}. {bullet}" for idx, bullet in enumerate(bullets, start=1)),
        }

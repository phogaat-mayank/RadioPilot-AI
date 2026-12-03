"""LiteLLM and Groq gateway with multi-model fallback and multi-turn chat."""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
from typing import Any, Callable, Coroutine
import httpx
from core.config import settings

logger = logging.getLogger(__name__)

# Preferred order of high-capacity models available on Groq
GROQ_FALLBACK_MODELS = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]

_TOOL_MARKUP_RE = re.compile(
    r"<(?:tool_call|function=[^>]*|parameter=[^>]*)>[\s\S]*?(?:</(?:tool_call|function|parameter)>|$)|</(?:tool_call|function|parameter)>",
    re.IGNORECASE,
)
_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?(?:</think>|$)", re.IGNORECASE)


def strip_tool_markup(content: str) -> str:
    """Remove leaked XML/pseudo-JSON tool call tags and think blocks before returning text to callers."""
    if not content:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", content)
    cleaned = _TOOL_MARKUP_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


_EMOJI_RE = re.compile(
    r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF\uFE0E\uFE0F]|"
    r"(?<![\u0900-\u097F])\u200D|\u200D(?![\u0900-\u097F])"
)
_SCRIPT_HEADER_LINE_RE = re.compile(
    r"^\s*(?:(?:sure|certainly|of course|okay|alright|ज़रूर|बिल्कुल|ठीक है|हा[ँं])[,\s!]*\n+)?"
    r"(?:here(?:'s| is)\s+|यहाँ\s+|ये\s+लीजिए\s+|नीचे\s+|now\s+presenting\s+|live\s+)?"
    r"(?:(?:a|an|the|your|one)\s+)?"
    r"(?:[\d१-९]+\s*(?:minute|min|मिनट)\s*(?:का|की|के)?\s*)?"
    r"(?:rj\s*nova|nova|rj\s*ai|rj\s*script|radio\s*script|presenter\s*link|intro|इंट्रो|outro|आउट्रो)?"
    r"[^\n]{0,80}?"
    r"(?:\brj\s*nova\b|\bintro\b|इंट्रो|\bscript\b|स्क्रिप्ट|\boutro\b|आउट्रो|\bpresenter\s*link\b)"
    r"[^\n]{0,60}?"
    r"(?:\([^)\n]*\))?\s*[:!]*\s*(?:\n+|$)",
    re.IGNORECASE,
)
_STAGE_CUE_PARENS_RE = re.compile(
    r"\(\s*(?:अब\s+चल\s+रहा[^)]*|अब\s+बज\s+रहा[^)]*|मुस्कुराते\s+हुए|हँसते\s+हुए|उत्साह\s+से|"
    r"live\s+now|now\s+playing|on\s+air|smiling|warmly|cheerfully|enthusiastically|"
    r"upbeat|laughing|chuckling|pause|beats|music[^)]*|fade\s*(?:in|out)|jingle)\s*\)!?",
    re.IGNORECASE,
)


_HINDI_WORD_CORRECTIONS = {
    "बीजेडपी": "बीजेपी",
    "बीज़ेडपी": "बीजेपी",
    "चहत्तीसगढ़": "छत्तीसगढ़",
    "चहत्तीसगढ": "छत्तीसगढ़",
    "चत्तीसगढ़": "छत्तीसगढ़",
    "चतीसगढ़": "छत्तीसगढ़",
    "चतीसगढ": "छत्तीसगढ़",
    "छतीसगढ़": "छत्तीसगढ़",
    "छतिसगढ़": "छत्तीसगढ़",
    "उतराखंड": "उत्तराखंड",
    "उतरप्रदेश": "उत्तर प्रदेश",
    "काँग्रेस्": "कांग्रेस",
    "रेडीयो": "रेडियो",
}

_DEVA_LATIN_MAP = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri",
    "ं": "n", "ँ": "n", "ः": "h", "्": "", "़": "",
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
}
_DEVA_CONSONANTS = set("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह")
_DEVA_VOWEL_OR_MARK = set("ािीुूेैोौृंँः्")

_MIXED_PROPER_NOUNS = [
    "Chhattisgarh", "Maharashtra", "Uttarakhand", "Rajasthan", "Karnataka", "Bengaluru", "Bangalore",
    "Hyderabad", "Ahmedabad", "Chandigarh", "Jharkhand", "Telangana", "Arunachal", "Himachal",
    "Kerala", "Odisha", "Gujarat", "Punjab", "Haryana", "Bihar", "Assam", "Delhi", "Mumbai",
    "Chennai", "Kolkata", "Jaipur", "Lucknow", "Raipur", "Bhopal", "Patna", "Indore", "Nagpur",
    "Pune", "Surat", "Kashmir", "Ladakh", "Parliament", "Government", "Minister", "Congress",
    "Cricket", "Bollywood", "Hollywood", "National", "Weather", "Modern", "Digital", "Studio",
    "Playlist", "Autopilot", "Station", "Listener", "Music", "RadioPilot",
]
_MIXED_NOUN_LOOKUP = {word.lower(): word for word in _MIXED_PROPER_NOUNS}


def _devanagari_to_latin_variants(chunk: str) -> tuple[str, str]:
    """Produce bare and schwa-expanded phonetic ASCII strings for a short Devanagari slice."""
    bare: list[str] = []
    with_a: list[str] = []
    chars = list(chunk)
    for idx, ch in enumerate(chars):
        mapped = _DEVA_LATIN_MAP.get(ch, "")
        bare.append(mapped)
        with_a.append(mapped)
        if ch in _DEVA_CONSONANTS:
            next_ch = chars[idx + 1] if idx + 1 < len(chars) else ""
            if next_ch not in _DEVA_VOWEL_OR_MARK:
                with_a.append("a")
    return "".join(bare), "".join(with_a)


def _enforce_female_nova_hindi(text: str) -> str:
    """Convert any stray masculine first-person Hindi verbs or host nouns for NOVA to feminine forms."""
    deva_letter = r"\u0900-\u0963\u0966-\u096F\u0971-\u097F"
    deva_boundary_l = rf"(?<![{deva_letter}])"
    deva_boundary_r = rf"(?![{deva_letter}])"

    # First-person habitual/present verbs ending in "-ता हूँ" (excluding nouns like नेता/श्रोता/विजेता/प्रवक्ता)
    text = re.sub(
        rf"{deva_boundary_l}(?!(?:नेता|श्रोता|विजेता|प्रवक्ता|दाता|माता|पिता)\s)([{deva_letter}]{{1,20}})ता\s+ह[ूु][ँं]{deva_boundary_r}",
        r"\1ती हूँ",
        text,
    )
    # First-person continuous ("रहा हूँ" -> "रही हूँ")
    text = re.sub(
        rf"{deva_boundary_l}रहा\s+ह[ूु][ँं]{deva_boundary_r}",
        "रही हूँ",
        text,
    )
    # First-person singular future ("-ऊँगा" / "-ूँगा" / "-ूंगा" -> "-ऊँगी" / "-ूँगी")
    text = re.sub(
        rf"{deva_boundary_l}([{deva_letter}]+)ऊ[ँं]गा{deva_boundary_r}",
        r"\1ऊँगी",
        text,
    )
    text = re.sub(
        rf"{deva_boundary_l}([{deva_letter}]+)[ूु][ँं]गा{deva_boundary_r}",
        r"\1ूँगी",
        text,
    )
    # Common first-person participles and "मैं ... हूँ" forms
    for masc, fem in (
        ("आया हूँ", "आई हूँ"),
        ("गया हूँ", "गई हूँ"),
        ("बैठा हूँ", "बैठी हूँ"),
        ("खड़ा हूँ", "खड़ी हूँ"),
        ("आया हूं", "आई हूँ"),
        ("गया हूं", "गई हूँ"),
        ("अकेला हूँ", "अकेली हूँ"),
        ("तैयार था", "तैयार थी"),
        ("रहा था", "रही थी"),
        ("ता था", "ती थी"),
    ):
        if masc.startswith(("ता ", "रहा ")):
            text = re.sub(rf"{deva_boundary_l}(मैं[^\n।!?]{{0,40}}?){masc}{deva_boundary_r}", rf"\1{fem}", text)
        else:
            text = re.sub(rf"{deva_boundary_l}{masc}{deva_boundary_r}", fem, text)

    # NOVA host self-titles ("आपका साथी / दोस्त / होस्ट / को-होस्ट" -> "आपकी ...")
    text = re.sub(
        rf"{deva_boundary_l}आपका\s+अपना\s+(साथी|दोस्त|होस्ट|को-?होस्ट|रेडियो\s*साथी|NOVA|नोवा){deva_boundary_r}",
        r"आपकी अपनी \1",
        text,
    )
    text = re.sub(
        rf"{deva_boundary_l}आपका\s+(साथी|दोस्त|होस्ट|को-?होस्ट|रेडियो\s*साथी|प्यारा|प्यारी){deva_boundary_r}",
        lambda m: "आपकी प्यारी" if m.group(1) == "प्यारा" else f"आपकी {m.group(1)}",
        text,
    )
    return text


def _repair_hindi_and_mixed_words(text: str) -> str:
    """Fix garbled Hindi transliterations and split/repair half-Hindi half-English words."""
    for bad, good in _HINDI_WORD_CORRECTIONS.items():
        text = text.replace(bad, good)

    def _fix_mixed_token(match: re.Match[str]) -> str:
        token = match.group(0)
        if "\x00" in token:
            return token
        segs = re.findall(r"[\u0900-\u097F]+|[A-Za-z]+", token)
        bare_parts: list[str] = []
        schwa_parts: list[str] = []
        for seg in segs:
            if re.match(r"^[\u0900-\u097F]+$", seg):
                b, s = _devanagari_to_latin_variants(seg)
                bare_parts.append(b)
                schwa_parts.append(s)
            else:
                low = seg.lower()
                bare_parts.append(low)
                schwa_parts.append(low)
        for cand in ("".join(bare_parts), "".join(schwa_parts)):
            best = difflib.get_close_matches(cand, _MIXED_NOUN_LOOKUP.keys(), n=1, cutoff=0.78)
            if best:
                return _MIXED_NOUN_LOOKUP[best[0]]
        return re.sub(r"(?<=[\u0900-\u097F])(?=[A-Za-z])|(?<=[A-Za-z])(?=[\u0900-\u097F])", " ", token)

    return re.sub(r"(?:[\u0900-\u097F]+[A-Za-z]+|[A-Za-z]+[\u0900-\u097F]+)[A-Za-z\u0900-\u097F]*", _fix_mixed_token, text)


def _sanitize_prose_segment(segment: str) -> str:
    """Clean one prose block (outside fenced code blocks) for direct natural NOVA output."""
    text = segment
    # Preserve URLs, inline code, and single-quoted track titles containing ASCII spaced hyphens
    preserved: dict[str, str] = {}

    def _stash(match: re.Match[str]) -> str:
        key = f"\x00KEEP{len(preserved)}\x00"
        preserved[key] = match.group(0)
        return key

    text = re.sub(r"https?://\S+", _stash, text)
    text = re.sub(r"`[^`\n]+`", _stash, text)
    text = re.sub(r"'[^'\n]{1,80}'", _stash, text)

    # Strip emojis, dingbats, and variation selectors
    text = _EMOJI_RE.sub("", text)

    # Strip stage-direction brackets/cues and speaker/section labels
    text = re.sub(r"\[[^\]\n]{1,80}\](?!\()", " ", text)
    text = _STAGE_CUE_PARENS_RE.sub(" ", text)
    text = re.sub(
        r"^\s*(?:RJ\s*NOVA|NOVA|RJ\s*AI|RJ|Host|Presenter|Announcer|OPEN|LINK|AUDIENCE\s*HOOK|OUTRO|INTRO|DELIVERY|CUE|SPEAKER)\s*:\s*",
        "",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )

    # Strip leading meta/intro caption lines when followed by actual reply text
    for _ in range(2):
        match = _SCRIPT_HEADER_LINE_RE.match(text)
        if not match:
            break
        remainder = text[match.end():].lstrip()
        if remainder:
            text = remainder
        else:
            break

    # Strip markdown formatting markup and decorative bullet symbols
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_\n]+)__", r"\1", text)
    text = re.sub(r"~~([^~\n]+)~~", r"\1", text)
    text = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", text)
    text = re.sub(r"^\s*#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[•●○▪▫▸▹►➤➢★\-–—*]+\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*#~•★●○▪▫▸▹►➤➢]", "", text)

    # Normalize decorative dashes (em/en dashes, double hyphens, spaced hyphens, Devanagari compound hyphens)
    text = re.sub(r"(?<=[.,!?।:])\s*[—–―−]+\s*|\s*[—–―−]+\s*$", " ", text)
    text = re.sub(r"^\s*[—–―−]+\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s*[—–―−]+\s*", ", ", text)
    text = re.sub(r"(?<=[.,!?।:])\s*-{2,}\s*|\s*-{2,}\s*$", " ", text)
    text = re.sub(r"\s*-{2,}\s*", ", ", text)
    text = re.sub(r"(?<=[\u0900-\u097F\d])-(?=[\u0900-\u097F])|(?<=[\u0900-\u097F])-(?=[\u0900-\u097F\d])", " ", text)
    text = re.sub(r"\s+-\s+(?!\d)", ", ", text)

    # Replace any remaining "RJ NOVA" title references with simply "NOVA"
    text = re.sub(
        r"(?:(?<![\u0900-\u097F\w])RJ|आर\.?जे\.?)\s*[-–—]?\s*(?:NOVA|नोवा)(?![\u0900-\u097F\w])",
        "NOVA",
        text,
        flags=re.IGNORECASE,
    )

    # Convert curly quotation marks; unwrap outer quotes if they wrap the whole spoken reply
    text = text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    stripped = text.strip()
    if len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"' and stripped.count('"') == 2:
        text = stripped[1:-1].strip()

    # Fix garbled Hindi transliterations and half-Hindi/half-English words
    text = _repair_hindi_and_mixed_words(text)
    # Guarantee NOVA always speaks with feminine Hindi grammar
    text = _enforce_female_nova_hindi(text)

    # Clean punctuation artifacts & extra whitespace
    text = re.sub(r",\s*,+", ",", text)
    text = re.sub(r"\s+([.,!?।])", r"\1", text)
    text = re.sub(r",\s*([.!?।])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text)

    for key, orig in preserved.items():
        text = text.replace(key, orig)

    return text.strip()


def sanitize_nova_reply(content: str) -> str:
    """Ensure NOVA speaks directly without script headers, emojis, or decorative dashes/symbols."""
    cleaned = strip_tool_markup(content)
    if not cleaned:
        return ""
    parts = re.split(r"(```[\s\S]*?```)", cleaned)
    out = [part if (part.startswith("```") and part.endswith("```")) else _sanitize_prose_segment(part) for part in parts]
    joined = "".join(out)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def _parse_param_value(raw_val: str) -> Any:
    """Coerce string parameter values inside XML tool call tags into native Python types."""
    val = raw_val.strip()
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if (val.startswith("[") and val.endswith("]")) or (val.startswith("{") and val.endswith("}")):
        try:
            return json.loads(val)
        except Exception:
            return val
    return val


def _extract_text_tool_calls(content: str) -> list[tuple[str, dict[str, Any]]]:
    """Extract XML or JSON `<tool_call>` blocks emitted in plain text by open-weight models."""
    if not content or ("<tool_call" not in content.lower() and "<function=" not in content.lower()):
        return []

    calls: list[tuple[str, dict[str, Any]]] = []
    # Format 1: <function=name><parameter=k>v</parameter>...</function>
    for func_name, body in re.findall(
        r"<function=([a-zA-Z0-9_]+)\s*>([\s\S]*?)(?:</function>|</tool_call>|$)",
        content,
        flags=re.IGNORECASE,
    ):
        args: dict[str, Any] = {}
        for key, raw_val in re.findall(
            r"<parameter=([a-zA-Z0-9_]+)\s*>([\s\S]*?)(?:</parameter>|(?=<parameter=)|$)",
            body,
            flags=re.IGNORECASE,
        ):
            args[key.strip()] = _parse_param_value(raw_val)
        calls.append((func_name.strip(), args))

    if calls:
        return calls

    # Format 2: <tool_call>{"name": "...", "arguments": {...}}</tool_call>
    for raw_json in re.findall(r"<tool_call>\s*(\{[\s\S]*?\})\s*(?:</tool_call>|$)", content, flags=re.IGNORECASE):
        try:
            obj = json.loads(raw_json)
            name = str(obj.get("name", "")).strip()
            raw_args = obj.get("arguments", {})
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args if isinstance(raw_args, dict) else {})
            if name:
                calls.append((name, args))
        except Exception:
            continue
    return calls


def _summarize_executed_actions(executed_actions: list[dict[str, Any]]) -> str:
    """Build a concise human-readable confirmation from executed station actions."""
    read_only_tools = {"list_library", "list_playlists", "get_playlist", "list_schedules", "get_station_status"}
    mutating_msgs: list[str] = []
    fallback_msgs: list[str] = []

    for act in executed_actions:
        tool_name = str(act.get("tool", ""))
        res = act.get("result", {})
        if not isinstance(res, dict):
            continue
        msg = str(res.get("message") or "").strip()
        if not msg:
            if tool_name == "list_library":
                count = res.get("count")
                if isinstance(count, int):
                    msg = f"Checked the station library and found {count} matching song(s)."
                else:
                    msg = "Checked the station music library."
            elif tool_name == "list_playlists":
                msg = f"Checked playlists ({len(res.get('playlists', []))} available)."
            elif tool_name == "control_playback":
                msg = f"Playback updated ({res.get('action', 'done')})."
            else:
                label = tool_name.replace("_", " ").strip() or "station task"
                msg = f"Completed {label}."
        if tool_name in read_only_tools:
            if msg not in fallback_msgs:
                fallback_msgs.append(msg)
        elif msg not in mutating_msgs:
            mutating_msgs.append(msg)

    chosen = mutating_msgs or fallback_msgs
    return "\n".join(chosen) if chosen else "Done!"


def _build_groq_payload(
    model_name: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float,
    max_tokens: int,
    tools: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build Groq chat payload with low reasoning overhead on gpt-oss models."""
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if "gpt-oss" in model_name.lower():
        payload["reasoning_effort"] = "low"
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    return payload


def _compact_oversized_tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shrink large tool JSON payloads before cascading to another Groq model after 429/overflow."""
    compacted: list[dict[str, Any]] = []
    for msg in messages:
        if msg.get("role") == "tool" and len(str(msg.get("content") or "")) > 1200:
            try:
                parsed = json.loads(str(msg["content"]))
                if isinstance(parsed, dict):
                    keep_keys = (
                        "status", "count", "total_library_count", "artist_counts",
                        "playlist", "playlist_id", "name", "added_count", "message",
                    )
                    slim = {k: parsed[k] for k in keep_keys if k in parsed}
                    if isinstance(parsed.get("songs"), list):
                        slim["songs"] = parsed["songs"][:10]
                        slim["truncated"] = True
                    msg = {**msg, "content": json.dumps(slim, ensure_ascii=False)}
            except Exception:
                pass
        compacted.append(msg)
    return compacted


class LLMGateway:
    """Centralize model-provider access, multi-turn history, and multi-model fallback."""

    async def complete(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        """Return model output for a single user turn."""
        return await self.complete_chat(system_prompt, [{"role": "user", "content": user_prompt}])

    async def complete_chat(self, system_prompt: str, messages: list[dict[str, str]]) -> tuple[str, str]:
        """Return model output given conversation history, falling back gracefully."""
        if not settings.litellm_model or not settings.litellm_api_key:
            return self._offline_response(messages), "deterministic-offline"

        if settings.litellm_model.startswith("groq/") or settings.litellm_api_key.startswith("gsk_"):
            return await self._complete_groq_chat(system_prompt, messages)

        try:
            from litellm import acompletion
            formatted_messages = [{"role": "system", "content": system_prompt}, *messages]
            result = await acompletion(
                model=settings.litellm_model,
                api_key=settings.litellm_api_key,
                messages=formatted_messages,
                max_tokens=2048,
                temperature=0.7,
            )
            content = sanitize_nova_reply(str(result.choices[0].message.content))
            return content, settings.litellm_model
        except Exception:
            logger.exception("LiteLLM request failed; trying Groq fallback")
            return await self._complete_groq_chat(system_prompt, messages)

    async def complete_agent_turn(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]],
        max_turns: int = 6,
    ) -> tuple[str, str, list[dict[str, Any]]]:
        """Execute autonomous tool calling with multi-turn loop and model cascading."""
        api_key = settings.litellm_api_key
        if not api_key:
            return self._offline_response(messages), "deterministic-offline", []

        raw_model = settings.litellm_model.removeprefix("groq/") if settings.litellm_model else "openai/gpt-oss-120b"
        candidate_models = [raw_model] + [m for m in GROQ_FALLBACK_MODELS if m != raw_model]

        executed_actions: list[dict[str, Any]] = []
        current_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *messages]

        async with httpx.AsyncClient(timeout=45.0) as client:
            for model_name in candidate_models:
                try:
                    turns = 0
                    while turns < max_turns:
                        turns += 1
                        # Keep tools enabled across turns so multi-step workflows complete;
                        # omit tools on the final turn to force a natural conversational closure.
                        turn_tools = tools if (tools and turns < max_turns) else None
                        payload = _build_groq_payload(
                            model_name,
                            current_messages,
                            temperature=0.8 if not tools else 0.75,
                            max_tokens=1536,
                            tools=turn_tools,
                        )

                        response = await client.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={
                                "Authorization": f"Bearer {api_key}",
                                "Content-Type": "application/json",
                            },
                            json=payload,
                        )
                        if response.status_code == 429:
                            logger.warning("Groq model %s hit 429 TPM limit: %s", model_name, response.text[:200])
                            current_messages = _compact_oversized_tool_messages(current_messages)
                            await asyncio.sleep(0.5)
                            break
                        if response.status_code != 200:
                            logger.warning("Groq model %s error %s: %s", model_name, response.status_code, response.text[:200])
                            break

                        data = response.json()
                        choices = data.get("choices", [])
                        if not choices:
                            break
                        assistant_msg = choices[0].get("message", {})
                        tool_calls = assistant_msg.get("tool_calls")

                        if tool_calls:
                            current_messages.append(assistant_msg)
                            for tc in tool_calls:
                                call_id = tc.get("id", f"call_{turns}")
                                func_info = tc.get("function", {})
                                func_name = func_info.get("name", "")
                                raw_args = func_info.get("arguments", "{}")
                                try:
                                    func_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                                except Exception:
                                    func_args = {}

                                logger.info("NOVA autonomous action: %s(%s)", func_name, func_args)
                                tool_result = await tool_executor(func_name, func_args)
                                executed_actions.append({"tool": func_name, "args": func_args, "result": tool_result})

                                current_messages.append({
                                    "role": "tool",
                                    "tool_call_id": call_id,
                                    "name": func_name,
                                    "content": json.dumps(tool_result, ensure_ascii=False),
                                })
                            continue

                        raw_content = str(assistant_msg.get("content") or "")
                        xml_calls = _extract_text_tool_calls(raw_content)
                        if xml_calls:
                            tool_outcomes: list[dict[str, Any]] = []
                            for func_name, func_args in xml_calls:
                                logger.info("NOVA recovered XML tool call: %s(%s)", func_name, func_args)
                                tool_result = await tool_executor(func_name, func_args)
                                executed_actions.append({"tool": func_name, "args": func_args, "result": tool_result})
                                tool_outcomes.append({"tool": func_name, "result": tool_result})

                            if turns < max_turns:
                                visible_prefix = strip_tool_markup(raw_content)
                                if visible_prefix:
                                    current_messages.append({"role": "assistant", "content": visible_prefix})
                                current_messages.append({
                                    "role": "system",
                                    "content": (
                                        f"Executed station actions: {json.dumps(tool_outcomes, ensure_ascii=False)}. "
                                        "If more actions remain, call tools using JSON function calling; otherwise reply clearly in natural language without any XML or <tool_call> tags."
                                    ),
                                })
                                continue

                        clean_content = sanitize_nova_reply(raw_content)
                        if clean_content:
                            return clean_content, f"groq/{model_name}", executed_actions
                        current_messages = _compact_oversized_tool_messages(current_messages)
                        break
                except Exception as ex:
                    logger.warning("Groq agent loop exception on %s: %s", model_name, ex)

        if executed_actions:
            return sanitize_nova_reply(_summarize_executed_actions(executed_actions)), "deterministic-agent", executed_actions

        return self._offline_response(messages), "deterministic-fallback", []

    async def _complete_groq_chat(self, system_prompt: str, messages: list[dict[str, str]]) -> tuple[str, str]:
        """Attempt completion against Groq API with automatic model cascading."""
        api_key = settings.litellm_api_key
        if not api_key:
            return self._offline_response(messages), "deterministic-offline"

        raw_model = settings.litellm_model.removeprefix("groq/") if settings.litellm_model else "openai/gpt-oss-120b"
        
        # Build candidate models list starting with the configured model
        candidate_models = [raw_model] + [m for m in GROQ_FALLBACK_MODELS if m != raw_model]
        formatted_messages = [{"role": "system", "content": system_prompt}, *messages]

        async with httpx.AsyncClient(timeout=45.0) as client:
            for model_name in candidate_models:
                try:
                    response = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json=_build_groq_payload(
                            model_name,
                            formatted_messages,
                            temperature=0.7,
                            max_tokens=768,
                        ),
                    )
                    if response.status_code == 200:
                        payload: dict[str, Any] = response.json()
                        choices = payload.get("choices", [])
                        if choices and "message" in choices[0]:
                            content = sanitize_nova_reply(choices[0]["message"].get("content") or "")
                            if content:
                                return content, f"groq/{model_name}"
                    elif response.status_code == 429:
                        logger.warning("Groq model %s hit 429 TPM limit: %s", model_name, response.text[:200])
                        await asyncio.sleep(1.0)
                        continue
                    logger.warning("Groq model %s returned status %s: %s", model_name, response.status_code, response.text[:200])
                except Exception as ex:
                    logger.warning("Groq call failed for model %s: %s", model_name, ex)

        logger.error("All Groq model attempts failed; using fallback response")
        return self._offline_response(messages), "deterministic-fallback"

    def _offline_response(self, messages: list[dict[str, str]]) -> str:
        """Provide a helpful fallback answer when no LLM connection is available."""
        latest = messages[-1]["content"].lower() if messages else ""
        if "playlist" in latest:
            return "I can generate automated playlists organized by mood, tempo, and artist separation! Click the 'Generate playlist' button or specify your mood and duration."
        if "script" in latest or "intro" in latest:
            return "Welcome back to RadioPilot! You are tuned into the freshest sound in town. Keep the energy high as we dive into our next track!"
        if "news" in latest:
            return "लाइव न्यूज़ बुलेटिन हमेशा सरल हिंदी में चलाए जाते हैं। ताज़ा ख़बरें सुनने के लिए 'समाचार बुलेटिन' शेड्यूल करें या मुझसे पूछें।"
        if "schedule" in latest:
            return "You can schedule upcoming music shows, commercial breaks, and news bulletins directly in the Schedules & Automation workspace."
        return "I am NOVA (RJ AI), your live FM Radio Jockey co-host and universal assistant. I am right here and ready for your music requests, questions, or station controls!"


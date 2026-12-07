from functools import lru_cache
import json
import logging
from pathlib import Path
import re
from typing import Any

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@lru_cache(maxsize=1)
def load_hooks() -> list[dict[str, Any]]:
    """Load the 26 scored Reel/video hook formulas from app/data/hooks.json."""
    path = _DATA_DIR / "hooks.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("hooks", []) if isinstance(data, dict) else []
    except Exception as exc:
        logger.warning("Failed to load hooks.json: %s", exc)
        return []


@lru_cache(maxsize=1)
def _load_slop_replacements() -> list[tuple[re.Pattern[str], str]]:
    path = _DATA_DIR / "slop.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to load slop.json: %s", exc)
        return []

    pairs: list[tuple[re.Pattern[str], str]] = []
    for section in ("phrases", "words"):
        for entry in data.get(section, []) or []:
            if not isinstance(entry, dict):
                continue
            find = str(entry.get("find") or "").strip()
            replace = str(entry.get("replace") or "").strip()
            if find:
                pattern = re.compile(rf"\b{re.escape(find)}\b", re.IGNORECASE)
                pairs.append((pattern, replace))
    return pairs


def humanize_text(text: str) -> str:
    """Strip common AI-sounding slop words/phrases using slop.json rules."""
    if not text:
        return text
    cleaned = text
    for pattern, repl in _load_slop_replacements():
        cleaned = pattern.sub(repl, cleaned)
    # Collapse accidental double spaces left by empty replacements
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def format_hook_prompt_guide() -> str:
    """Format the 26 hook formulas into a compact prompt guide for Gemini."""
    hooks = load_hooks()
    if not hooks:
        return ""
    lines = [
        "Use the best-fitting proven hook formula from this list (adapt it naturally to what happens in THIS video; never sound robotic or use corporate AI buzzwords):"
    ]
    for h in hooks:
        hid = h.get("id", "")
        name = h.get("name", "")
        template = h.get("template") or h.get("formula") or ""
        if name and template:
            lines.append(f"  {hid}. {name}: {template}")
    return "\n".join(lines)


def format_youtube_growth_rules() -> str:
    """Proven YouTube Shorts CTR, SEO, and subscriber conversion rules."""
    return (
        "YOUTUBE SHORTS GROWTH & SUBSCRIBER CONVERSION RULES:\n"
        "1. TITLE (Mobile CTR): Keep under 52 characters so it never truncates on mobile. "
        "Front-load the core topic/emotion in the first 3-4 words. Never use generic filler.\n"
        "2. DESCRIPTION (Algorithmic SEO): Put the primary keyword/hook in line 1, add 1-2 short "
        "first-person lines with a Value-Exchange Subscribe CTA (e.g. 'Hit subscribe so you do not miss tomorrow\\'s drop' — NEVER generic 'Subscribe for more'), "
        "and end with 3-4 targeted hashtags including #Shorts.\n"
        "3. ON-SCREEN HOOK: 5-9 punchy words that create an open loop or instant curiosity in the first 2 seconds."
    )

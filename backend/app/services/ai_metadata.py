import asyncio
import base64
import json
import logging
import re
import subprocess

from app.services.win_subprocess import no_window_kwargs
import tempfile
from pathlib import Path
from typing import Any, Optional

import cv2
import httpx
from google import genai
from google.genai import types

from app.config import settings
from app.services.gemini_pool import get_gemini_keys, run_with_gemini_keys
from app.services.hook_formulas import format_hook_prompt_guide, format_youtube_growth_rules, humanize_text
from app.services.learning_memory import (
    _HEX_TITLE_RE as _HEX_LINE_RE,
    get_recent_channel_titles,
    is_cliche_or_noise_title,
    normalize_title_key,
)

logger = logging.getLogger(__name__)

_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_]+)")
_PART_PREFIX_RE = re.compile(r"\b(?:part|pt|ep|episode)\s*[-:#.]?\s*\d+\b", re.IGNORECASE)
_NARRATION_LANG_RE = re.compile(r"\[Narration Language:\s*([a-zA-Z]+)\]", re.IGNORECASE)
_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_DEVANAGARI_CHAR_RE = re.compile(r"[\u0900-\u097F]")
_NUMBERED_TITLE_RE = re.compile(r"(?:^\s*\d+\s*[.):\-–]|#\s*\d+\b|\b(?:part|pt|ep|episode)\s*\d+\b)", re.IGNORECASE)
_NOISE_LINE_RE = re.compile(
    r"^(?:video|reel|post)\s+by\s+@?\S+$|^follow\s+for\s+more\b|^link\s+in\s+bio\b|^(?:good\s+(?:morning|night)(?:\s+(?:everyone|all|friends|guys))?)\b",
    re.IGNORECASE,
)
_GEMINI_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

_SPAM_HASHTAGS = {
    "fyp", "foryou", "foryoupage", "fypage", "fy", "viral100k", "viralvideos",
    "follow4follow", "f4f", "followforfollow", "like4like", "l4l", "likeforlike",
    "explore", "explorepage", "instagood", "instadaily", "instagram", "igers",
    "photooftheday", "reelkarofeelkaro", "reelitfeelit", "trendingnow", "instalike",
}

_NICHE_TAG_CLUSTERS: tuple[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("saree", "lehenga", "kurti", "ethnic", "bindi", "jhumka", "dupatta", "traditional", "desi", "చీర"),
        ("indian fashion", "saree look", "ethnic wear", "desi aesthetic", "traditional outfit", "outfit ideas"),
        ("#IndianFashion", "#EthnicLook", "#DesiAesthetic"),
    ),
    (
        ("dance", "choreo", "rhythm", "beat", "groove", "velocity", "music", "song", "డ్యాన్స్", "పాట"),
        ("dance shorts", "beat sync edit", "trending song shorts", "music edit", "rhythm edit"),
        ("#DanceShorts", "#BeatSync", "#TrendingSong"),
    ),
    (
        ("crimson", "emerald", "velvet", "golden", "rose", "royal", "lavender", "coral", "midnight", "ivory", "dress", "outfit", "look", "style", "fashion", "transition", "turn", "glam"),
        ("outfit transition", "fashion shorts", "aesthetic edit", "style inspiration", "portrait reel", "glow up"),
        ("#OutfitInspo", "#AestheticEdit", "#StyleShorts"),
    ),
    (
        ("smile", "blush", "reaction", "eyes", "expression", "laugh", "caught", "twist", "నవ్వు"),
        ("cute reaction", "wholesome moment", "caught on camera", "relatable shorts"),
        ("#CuteMoments", "#Relatable", "#ViralEdit"),
    ),
    (
        ("rain", "monsoon", "coffee", "chai", "window", "evening", "cozy", "walk", "breeze", "వాన", "కాఫీ"),
        ("cozy aesthetic", "golden hour aesthetic", "cinematic shorts", "moody vlog"),
        ("#CozyVibes", "#GoldenHour", "#AestheticShorts"),
    ),
)

_FALLBACK_HOOK_POOL = (
    "Wait Until You Catch This Moment ✨",
    "Did You Notice What Changed Here? 👀",
    "That Sudden Reaction Said Everything 🤭",
    "Not Expecting This Twist Today 🦋",
    "This 5-Second Look Hit Different 🌸",
    "Why Did Everyone Replay This Part? 🎀",
)

_CUTE_FALLBACK_EMOJIS = ("🦋", "🌸", "🎀", "🌷", "✨", "🌼", "🎶", "🌙", "🫶", "🎊", "🛵", "🍛")
_SCENE_EMOJI_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("wedding", "marriage", "bride", "groom", "పెళ్లి", "పెళ్ళి", "వివాహం", "ఫ్రెండ్", "స్నేహితు"), ("🎊", "💐", "💍", "🌸")),
    (("scooter", "scooty", "bike", "ride", "drive", "traffic", "స్కూటీ", "బైక్", "రైడ్", "రోడ్"), ("🛵", "💨", "🌧️")),
    (("cook", "food", "biryani", "lunch", "dinner", "recipe", "వంట", "బిర్యానీ", "టిఫిన్", "భోజనం"), ("🍛", "😋", "🍲")),
    (("butterfly", "flutter", "wings", "free", "breeze", "fly", "twirl", "bloom", "glow", "aesthetic", "sky"), ("🦋", "🌸")),
    (("saree", "lehenga", "flower", "garden", "rose", "floral", "petal", "nature", "spring", "pink", "smile", "చీర", "పువ్వు"), ("🌸", "🌷", "🦋")),
    (("kurti", "dress", "outfit", "hair", "mirror", "ribbon", "bow", "look", "fashion", "cute", "pretty", "makeup", "రెడీ"), ("🎀", "🦋", "✨")),
    (("rain", "monsoon", "drizzle", "umbrella", "cloud", "storm", "wet", "weather", "వర్షం", "వాన"), ("🌧️", "☔")),
    (("coffee", "chai", "tea", "cafe", "breakfast", "oats", "office", "morning", "work", "kitchen", "ఆఫీస్", "టీ", "కాఫీ"), ("☕", "🌤️")),
    (("dance", "song", "music", "beat", "vibe", "sing", "lyric", "groove", "reel", "పాట", "డ్యాన్స్"), ("🎶", "🦋")),
    (("night", "evening", "moon", "sleep", "late", "home", "cozy", "window", "రాత్రి", "ఇల్లు"), ("🌙", "✨")),
    (("laugh", "funny", "face", "caught", "tease", "reaction", "blush", "secret", "wait", "ట్విస్ట్", "నవ్వు"), ("🤭", "👀", "✨")),
)

_DEFAULT_SEO_TAGS = [
    "shorts",
    "youtubeshorts",
    "viralshorts",
    "trendingshorts",
    "minivlog",
    "storytime",
    "dailyvlog",
    "relatable",
    "indianreels",
    "aestheticvlog",
    "lifestyle",
    "shortvideo",
]


def _extract_hashtags(text: str) -> list[str]:
    seen: set[str] = set()
    tags: list[str] = []
    for match in _HASHTAG_RE.findall(text or ""):
        lower = match.lower()
        if lower not in seen and len(lower) > 1 and lower not in _SPAM_HASHTAGS:
            seen.add(lower)
            tags.append(lower)
    return tags


def build_smart_seo_tags(
    raw_tags: Any,
    context_text: str = "",
    narration_lang: str = "",
) -> tuple[str, list[str]]:
    """Build a 3-tier YouTube Shorts SEO tag pyramid + 4 clean description hashtags matched to video content."""
    if isinstance(raw_tags, list):
        ai_items = [str(t).strip().lstrip("#") for t in raw_tags if str(t).strip()]
    elif isinstance(raw_tags, str):
        ai_items = [t.strip().lstrip("#") for t in raw_tags.split(",") if t.strip()]
    else:
        ai_items = []

    low_ctx = (context_text or "").lower()
    # Tier 1: Mandatory YouTube Shorts shelf triggers
    tier1 = ["shorts", "youtubeshorts", "ytshorts"]
    # Tier 2: Content-matched niche tags (never dump 'storytime/minivlog' onto silent fashion Reels!)
    tier2: list[str] = []
    desc_hashtags: list[str] = ["#Shorts"]

    if narration_lang == "telugu":
        tier2.extend(["telugu shorts", "telugu minivlog", "telugu storytime", "hyderabad vlog", "telugu trending"])
        desc_hashtags.extend(["#TeluguShorts", "#TeluguVlog", "#TrendingShorts"])
    elif narration_lang == "hindi":
        tier2.extend(["hindi shorts", "hindi minivlog", "desi storytime", "hindi trending"])
        desc_hashtags.extend(["#HindiShorts", "#DesiVlog", "#TrendingShorts"])

    for triggers, cluster_tags, cluster_hashes in _NICHE_TAG_CLUSTERS:
        if any(k in low_ctx for k in triggers):
            tier2.extend(cluster_tags)
            for ch in cluster_hashes:
                if ch not in desc_hashtags and len(desc_hashtags) < 4:
                    desc_hashtags.append(ch)

    if not tier2:
        tier2.extend(["aesthetic shorts", "fashion edit", "portrait transition", "lifestyle shorts"])
    while len(desc_hashtags) < 4:
        for fallback_h in ("#YouTubeShorts", "#AestheticEdit", "#TrendingShorts", "#ViralShorts"):
            if fallback_h not in desc_hashtags:
                desc_hashtags.append(fallback_h)
                break

    # Tier 3: Cleaned AI tags + source topic hashtags + high-intent discovery long-tail
    clean_ai = [
        t for t in ai_items
        if 2 <= len(t) <= 34 and t.lower() not in _SPAM_HASHTAGS
        and not (narration_lang == "english" and t.lower() in {"storytime", "minivlog", "dailyvlog"} and "story" not in low_ctx)
    ]
    src_hashes = _extract_hashtags(context_text)
    tier3 = ["viral shorts", "trending shorts", "visual edit", "short video"]

    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in [*tier1, *tier2[:8], *clean_ai, *src_hashes[:4], *tier3]:
        key = candidate.strip().lower()
        if key and key not in seen and key not in _SPAM_HASHTAGS:
            seen.add(key)
            ordered.append(candidate.strip())
        if len(ordered) >= 18:
            break
    return ", ".join(ordered), desc_hashtags[:4]


def _normalize_tags(raw_tags: Any) -> str:
    if isinstance(raw_tags, list):
        items = [str(t).strip().lstrip("#") for t in raw_tags if str(t).strip()]
    elif isinstance(raw_tags, str):
        items = [t.strip().lstrip("#") for t in raw_tags.split(",") if t.strip()]
    else:
        items = []

    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return ", ".join(deduped[:20])


def _append_attribution(description: str, ig_username: str) -> str:
    return (description or "").strip()


def _clean_source_caption(ig_caption: str) -> str:
    """Strip IG attribution noise, generic greetings, and filename hashes so AI focuses on visuals."""
    raw = (ig_caption or "").strip()
    if not raw:
        return "(No informative IG caption — rely strictly on what happens visually & audibly in this video)"
    if raw.startswith("[Narration Language:"):
        return raw

    kept_lines: list[str] = []
    for line in raw.splitlines():
        no_hash = re.sub(r"#\S+", "", line).strip(" |-–—:.,")
        if not no_hash:
            continue
        norm = normalize_title_key(no_hash)
        if not norm or _HEX_LINE_RE.match(norm) or _NOISE_LINE_RE.match(norm):
            continue
        kept_lines.append(no_hash)

    cleaned = "\n".join(kept_lines).strip()
    if not cleaned or len(normalize_title_key(cleaned)) < 5:
        return "(No informative IG caption — rely strictly on what happens visually & audibly in this video)"
    return cleaned


def _is_weak_or_duplicate_title(title: str, recent_keys: set[str]) -> tuple[bool, str]:
    """Check whether a generated title is generic/greeting filler or repeats a recent channel title."""
    if is_cliche_or_noise_title(title):
        return True, "generic greeting/cliché or filename noise"
    norm = normalize_title_key(title)
    if norm.startswith(("good morning", "good night", "happy morning", "follow for more", "video by ")):
        return True, "starts with banned generic greeting or filler"
    if norm in recent_keys:
        return True, "duplicates an already uploaded channel title"
    words = {w for w in norm.split() if len(w) > 2}
    if len(words) >= 3:
        for rk in recent_keys:
            rwords = {w for w in rk.split() if len(w) > 2}
            if len(rwords) >= 3:
                overlap = len(words & rwords) / max(1, len(words | rwords))
                if overlap >= 0.80:
                    return True, "too similar to a recent channel title"
    return False, ""


def _fallback_metadata(
    ig_caption: str,
    ig_username: str,
    recent_keys: Optional[set[str]] = None,
    visual_context: str = "",
) -> dict[str, str]:
    clean_caption = (ig_caption or "").strip()
    used_keys = recent_keys or set()
    combined_ctx = f"{clean_caption} {visual_context}".strip()

    no_hash = re.sub(r"#\S+", "", clean_caption).strip()
    first_line = no_hash.splitlines()[0].strip() if no_hash else ""
    first_line = _PART_PREFIX_RE.sub("", first_line).strip(" |-–—:.,")
    if first_line and not _is_weak_or_duplicate_title(first_line, used_keys)[0]:
        title = _diversify_title_emoji(
            first_line[:49] + ("..." if len(first_line) > 49 else ""),
            combined_ctx,
        )
    else:
        # Build visual-grounded curiosity hooks when local computer-vision telemetry is present
        dynamic_pool: list[str] = []
        m_col = re.search(r"outfit_color=([a-z ]+)", visual_context, re.IGNORECASE)
        m_smile = re.search(r"smile_at=(\d+(?:\.\d+)?)s", visual_context, re.IGNORECASE)
        m_shots = re.search(r"shots=(\d+)", visual_context, re.IGNORECASE)
        color_lbl = m_col.group(1).strip() if m_col else ""
        if m_smile and float(m_smile.group(1)) >= 2.2:
            sec_i = int(round(float(m_smile.group(1))))
            dynamic_pool.append(f"Wait For That Smile At 0:{sec_i:02d} ✨")
            dynamic_pool.append("Watch Her Expression Change Here 🌸")
        if color_lbl and color_lbl not in {"neutral", "classic"}:
            dynamic_pool.append(f"That {color_lbl.title()} Look Hit Different 🦋")
            dynamic_pool.append(f"Wait For The Turn In {color_lbl.title()} ✨")
        if m_shots and int(m_shots.group(1)) >= 3:
            dynamic_pool.append("Don't Blink On The 2nd Cut 👀")
            dynamic_pool.append("Which Transition Won — 1, 2 Or 3? ✨")
        base_pool = dynamic_pool + list(_FALLBACK_HOOK_POOL)
        candidates = [
            c for c in base_pool
            if normalize_title_key(c) not in used_keys
        ] or base_pool
        idx = sum(ord(ch) for ch in (combined_ctx + ig_username or "reel")) % len(candidates)
        title = candidates[idx]

    tags_str, desc_hashes = build_smart_seo_tags([], combined_ctx, narration_lang="english")
    desc_body = "" if _is_weak_or_duplicate_title(no_hash[:60], set())[0] else no_hash[:200].strip()
    desc_body = desc_body or title
    top_hash = " ".join(desc_hashes)
    description = (
        f"{desc_body}\n"
        "Which moment caught your eye first? Drop it in the comments!\n"
        "Hit subscribe so you don't miss tomorrow's edit.\n"
        f"{top_hash}"
    ).strip()

    hook_txt = re.sub(r"\s+", " ", title).strip()[:34]
    return {
        "ai_title": title[:52],
        "ai_description": description,
        "ai_tags": tags_str,
        "ai_hook_text": hook_txt,
    }


def _parse_gemini_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    # Fallback: extract first {...} JSON object if model wrapped it in prose
    if not cleaned.startswith("{"):
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if m:
            cleaned = m.group(0)
    return json.loads(cleaned)


def _extract_video_keyframes_b64(video_path: Optional[str], max_frames: int = 4) -> list[str]:
    """Extract up to 4 evenly spaced JPEG frames from video_path as base64 strings."""
    if not video_path or not Path(video_path).is_file():
        return []
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total <= 0:
            return []
        fractions = [0.12, 0.37, 0.62, 0.87][:max_frames]
        frames_b64: list[str] = []
        for frac in fractions:
            idx = max(0, min(total - 1, int(total * frac)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            max_dim = max(h, w)
            if max_dim > 512:
                scale = 512.0 / max_dim
                frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
            ok_enc, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if ok_enc:
                frames_b64.append(base64.b64encode(buf.tobytes()).decode("ascii"))
        return frames_b64
    except Exception as exc:
        logger.debug("Keyframe extraction failed: %s", exc)
        return []
    finally:
        cap.release()


async def _transcribe_with_groq_whisper(video_path: Optional[str], groq_key: str) -> str:
    """Use Groq's free whisper-large-v3-turbo to transcribe spoken dialogue in the video."""
    if not video_path or not Path(video_path).is_file() or not groq_key.strip():
        return ""
    with tempfile.TemporaryDirectory() as tmpdir:
        audio_out = Path(tmpdir) / "speech.mp3"
        cmd = [
            "ffmpeg", "-y", "-i", str(video_path),
            "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
            str(audio_out),
        ]
        try:
            res = await asyncio.to_thread(
                subprocess.run,
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                **no_window_kwargs(),
            )
            if res.returncode != 0 or not audio_out.is_file() or audio_out.stat().st_size < 1000:
                return ""
            async with httpx.AsyncClient(timeout=30.0) as client:
                with audio_out.open("rb") as f:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {groq_key.strip()}"},
                        files={"file": ("speech.mp3", f, "audio/mpeg")},
                        data={"model": "whisper-large-v3-turbo", "response_format": "text"},
                    )
                if resp.status_code == 200:
                    return resp.text.strip()[:800]
        except Exception as exc:
            logger.debug("Groq Whisper transcription skipped: %s", exc)
    return ""


def _detect_narration_language(clean_caption: str, explicit_lang: Optional[str] = None) -> str:
    if explicit_lang and explicit_lang.strip():
        return explicit_lang.strip().lower()
    m = _NARRATION_LANG_RE.search(clean_caption or "")
    return m.group(1).strip().lower() if m else ""


def _build_metadata_prompt(
    clean_caption: str,
    transcript: str,
    learning_context: str,
    recent_titles: Optional[list[str]] = None,
    rejected_feedback: str = "",
    narration_language: str = "",
    visual_context: str = "",
) -> str:
    yt_rules = format_youtube_growth_rules()
    hook_guide = format_hook_prompt_guide()
    hook_guide_block = f"\n{hook_guide}\n" if hook_guide else ""
    visual_block = (
        f"\nVERIFIED LOCAL COMPUTER-VISION TELEMETRY FOR THIS EXACT VIDEO:\n{visual_context}\n"
        if visual_context.strip()
        else ""
    )
    memory_block = f"\n{learning_context}\n" if learning_context.strip() else ""
    transcript_block = f"\nSpoken dialogue / audio transcript:\n{transcript}\n" if transcript.strip() else ""
    recent_block = ""
    if recent_titles:
        listed = "\n".join(f"  - {t}" for t in recent_titles[:20])
        recent_block = (
            "\nALREADY USED ON THIS CHANNEL (STRICTLY FORBIDDEN to repeat, copy, or paraphrase — also DO NOT copy their ❤️ emoji pattern):\n"
            f"{listed}\n"
        )
    retry_block = f"\nCORRECTION REQUIRED:\n{rejected_feedback}\n" if rejected_feedback.strip() else ""

    lang_block = ""
    if narration_language == "telugu":
        lang_block = (
            "\nMANDATORY TELUGU LANGUAGE & GROUNDING RULES (CRITICAL — OVERRIDES ENGLISH EXAMPLES):\n"
            "- This video is narrated in TELUGU. Viewers MUST immediately see that it is a Telugu Short!\n"
            "- PROVEN CHANNEL TELUGU TITLE STYLE (learn this warm, short, conversational Telugu tone — DO NOT copy verbatim, match the style):\n"
            "  * 'అమ్మ ఫోన్ కాల్.. మనసు నిండా జ్ఞాపకాలు 🌸'\n"
            "  * 'అమ్మ కోసం ఆ పట్టు చీర సెలెక్ట్ చేశా 🌸'\n"
            "  * 'అనుకోకుండా నాన్న ఇచ్చిన సర్ప్రైజ్ 🚗✨'\n"
            "  * 'వానలో కాఫీ తాగితే ఆ కిక్కే వేరబ్బా! 🥰'\n"
            "  * 'స్నేహితుడి పెళ్లికి వెళ్లా 🎊'\n"
            "- `ai_title`: MUST be written in **pure, catchy, natural spoken Telugu** (6–8 words, conversational & heartfelt — Trivikram-like wit or emotional hook).\n"
            "  * STRICTLY NO Tenglish-in-Telugu-script! NEVER write English words in Telugu letters like 'సాటిస్ఫైయింగ్', 'రూటీన్', 'మార్నింగ్', 'డే', 'డైలీ', 'వ్లాగ్', 'సెలెక్ట్', 'బెస్ట్'. Use pure Telugu words (e.g. 'అద్భుతమైన రోజు', 'ఉదయం', 'సాయంత్రం', 'మనసు నిండిన క్షణం', 'అసలైన మజా').\n"
            "  * STRICTLY NO English-only titles! STRICTLY NO numbers or numbering (NEVER '1.', '2.', 'Part 1', '#2').\n"
            "  * Ground the title in the EXACT event shown in the video & Story Voiceover (never invent generic phrases like 'పెళ్ళి సందడి మొదలైంది' or awkward transliterations like 'కడి').\n"
            "  * For cities/destinations in Telugu vlogs, use **Hyderabad (హైదరాబాద్)** or **Vizag (వైజాగ్)** — NEVER Mumbai/Delhi.\n"
            "- `ai_description`: MUST be written **100% in natural Telugu script** (2 engaging story teaser lines + 1 Telugu question for comments + Telugu Subscribe CTA + `#Shorts #TeluguShorts #TeluguVlog`). NEVER write English sentences in `ai_description`.\n"
            "- `ai_hook_text`: 3 to 5 punchy words in **Telugu script** with **ZERO emojis** matching the opening moment.\n"
            "- `ai_tags`: 15 to 20 YouTube SEO search tags (mix of English, Tenglish, and Telugu keywords without #).\n"
        )
    elif narration_language == "hindi":
        lang_block = (
            "\nMANDATORY HINDI LANGUAGE RULES (CRITICAL — OVERRIDES ENGLISH EXAMPLES):\n"
            "- `ai_title`: MUST be written in natural spoken Hindi (Devanagari script), strictly NO numbers/part labels, grounded in the exact story.\n"
            "- `ai_description`: MUST be written 100% in Hindi (Devanagari script) + `#Shorts #HindiShorts`.\n"
            "- `ai_hook_text`: 3 to 5 punchy words in Hindi (Devanagari script).\n"
        )
    elif narration_language == "english":
        lang_block = (
            "\nMANDATORY ENGLISH-ONLY RULES (CRITICAL):\n"
            "- Write `ai_title`, `ai_description`, `ai_hook_text`, and `ai_tags` 100% in natural English.\n"
            "- STRICTLY NO Telugu, Hindi, Devanagari, or non-Latin script characters anywhere in the output.\n"
        )

    return (
        "You are a viral YouTube Shorts strategist & creator posting THIS specific video to hook viewers and win subscribers.\n"
        "Carefully inspect what is ACTUALLY visible in the attached video / frames AND any spoken audio/transcript.\n"
        "Ground your title in ONE concrete visual or story detail from THIS clip (outfit/color, location/weather, sudden smile/look, transition, movement, mood, or dialogue).\n"
        f"{lang_block}\n"
        "HOOK ARCHETYPES THAT WORK FOR VISUAL/POV SHORTS:\n"
        "- Specific Visual Curiosity: tease a real visible moment (e.g. 'That green kurti turn caught me off guard 🦋', 'Wait until she notices the camera 👀')\n"
        "- Micro-Story Tension: 'I was trying to stay serious... then this happened 🤭'\n"
        "- Scene / Mood Contrast: 'Rain outside, cozy vibe inside 🌧️☕'\n"
        "- Aesthetic Outfit / Vibe Hook: 'Pink saree + golden hour glow 🌸✨'\n"
        "- Relatable POV Question tied to THIS clip's action/outfit/expression\n\n"
        "EMOJI VARIETY RULE (CRITICAL):\n"
        "- DO NOT default to the red heart ❤️ emoji! Recent channel titles already overused ❤️.\n"
        "- ALWAYS pick ONE fresh, different emoji that specifically matches THIS video's scene/mood and was NOT used in recent titles (e.g., 🎊💍💐 for wedding, 🛵🌧️ for scooter/rain, 🍛😋 for food/cooking, 🦋 for graceful/outdoor, 🌸🌷 for floral/saree, 🎀 for outfit/cute look, ✨ for glam, ☕ for chai/office, 🎶 for music/dance, 🌙 for night/cozy, 🤭👀 for funny/twist).\n\n"
        "STRICTLY FORBIDDEN (never output these or variations of them):\n"
        "- NEVER write generic greetings or empty filler like 'Good morning everyone', 'Good night', 'This is for you', 'Are you the one?', 'Just for you', 'Follow for more'.\n"
        "- NEVER include numbers or part labels like '1.', '2.', 'Part 1/2/3/4', raw source captions, @handles, hex filenames, or example titles from memory.\n"
        "- NEVER write third-person narrator summaries ('In this video...', 'She shares...', 'The creator shows...').\n"
        "- Write in FIRST-PERSON ('I', 'my' or Telugu first-person) or directly to the viewer.\n\n"
        f"{yt_rules}\n"
        f"{hook_guide_block}\n"
        f"{visual_block}"
        f"{memory_block}"
        f"{recent_block}"
        f"{transcript_block}"
        f"{retry_block}\n"
        f"Cleaned source context (optional hint only — NEVER copy generic lines): {clean_caption}\n\n"
        "Return ONLY valid JSON with keys:\n"
        '- "ai_title": unique, curiosity-driven YouTube Short title STRICTLY under 52 characters anchored to what happens in THIS video with a matching cute emoji (avoid ❤️).\n'
        '- "ai_hook_text": 4 to 6 word open-loop top video banner hook (STRICTLY under 34 characters, e.g. "Wait for that smile at 0:07 ✨" or "Don\'t blink on the 2nd cut 👀") — NEVER passive labels like "Golden hour glow".\n'
        '- "ai_description": 2 engaging creator lines teasing the moment + a short comment question + a Value-Exchange Subscribe CTA + 4 targeted hashtags including #Shorts.\n'
        '- "ai_tags": array of 16 to 18 high-intent YouTube Shorts SEO search tags (strings without #, zero spam tags like fyp/foryou/viral100k) covering shelf triggers, exact visual niche/outfit/edit style, and mood.\n'
    )


def _pick_scene_emoji(context_text: str, recent_titles: Optional[list[str]] = None) -> str:
    """Choose a cute, non-heart emoji matched to the video's visual/story context."""
    low = (context_text or "").lower()
    recent_tail = " ".join((recent_titles or [])[:5])
    seed = sum(ord(c) for c in low)

    for keywords, choices in _SCENE_EMOJI_RULES:
        if any(kw in low for kw in keywords):
            unused = [e for e in choices if e not in recent_tail]
            pool = unused or list(choices)
            return pool[seed % len(pool)]

    unused_fallback = [e for e in _CUTE_FALLBACK_EMOJIS if e not in recent_tail]
    pool = unused_fallback or list(_CUTE_FALLBACK_EMOJIS)
    return pool[seed % len(pool)]


def _diversify_title_emoji(
    title: str,
    context_text: str,
    recent_titles: Optional[list[str]] = None,
) -> str:
    """Replace overused ❤️ heart symbols with a cute, video-matched emoji (e.g. 🦋, 🌸, 🎀)."""
    if not title or ("\u2764" not in title and "\u2665" not in title):
        return title
    recent_three = " ".join((recent_titles or [])[:3])
    low = f"{title} {context_text}".lower()
    is_explicit_love = any(k in low for k in ("love", "crush", "romantic", "valentine", "heart"))
    if is_explicit_love and "\u2764" not in recent_three and "\u2665" not in recent_three:
        return title
    replacement = _pick_scene_emoji(low, recent_titles)
    updated = re.sub(r"[\u2764\u2665]\ufe0f?", replacement, title)
    return re.sub(r"[ \t]{2,}", " ", updated).strip()


def _format_ai_result(
    parsed: dict[str, Any],
    ig_caption: str,
    ig_username: str,
    clean_user: str,
    recent_titles: Optional[list[str]] = None,
    narration_lang: str = "",
    visual_context: str = "",
) -> dict[str, str]:
    title = (parsed.get("ai_title") or parsed.get("title") or "").strip()
    description = (parsed.get("ai_description") or parsed.get("description") or "").strip()
    hook_text = (parsed.get("ai_hook_text") or parsed.get("hook_text") or title).strip()

    if not title:
        raise ValueError("AI returned empty title")

    ctx_for_emoji = f"{title} {description} {ig_caption} {visual_context}"
    smart_tags, clean_hashes = build_smart_seo_tags(
        parsed.get("ai_tags") or parsed.get("tags") or [],
        context_text=ctx_for_emoji,
        narration_lang=narration_lang,
    )
    clean_title = _diversify_title_emoji(humanize_text(title), ctx_for_emoji, recent_titles)[:60]
    clean_hook = _diversify_title_emoji(humanize_text(hook_text), ctx_for_emoji, recent_titles)[:36]
    clean_desc = humanize_text(description) or clean_title
    if "#shorts" not in clean_desc.lower():
        clean_desc = f"{clean_desc.rstrip()}\n{' '.join(clean_hashes)}"
    return {
        "ai_title": clean_title,
        "ai_description": _append_attribution(clean_desc, clean_user),
        "ai_tags": smart_tags,
        "ai_hook_text": clean_hook,
    }


async def _call_openai_compatible(
    provider: str,
    api_key: str,
    base_url: str,
    models: tuple[tuple[str, bool], ...],
    prompt: str,
    frames_b64: list[str],
    extra_headers: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    if extra_headers:
        headers.update(extra_headers)

    last_exc: Optional[Exception] = None
    async with httpx.AsyncClient(timeout=45.0) as client:
        for model_name, supports_vision in models:
            try:
                if supports_vision and frames_b64:
                    user_content: Any = [{"type": "text", "text": prompt}]
                    for b64 in frames_b64:
                        user_content.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        })
                else:
                    user_content = prompt

                body: dict[str, Any] = {
                    "model": model_name,
                    "messages": [{"role": "user", "content": user_content}],
                    "temperature": 0.7,
                }
                if provider in {"groq", "grok"}:
                    body["response_format"] = {"type": "json_object"}

                resp = await client.post(
                    f"{base_url.rstrip('/')}/chat/completions",
                    headers=headers,
                    json=body,
                )
                if resp.status_code >= 400:
                    raise RuntimeError(f"{provider} HTTP {resp.status_code}: {resp.text[:220]}")
                data = resp.json()
                raw_text = data["choices"][0]["message"]["content"]
                return _parse_gemini_json(raw_text)
            except Exception as exc:
                last_exc = exc
                logger.warning("%s model %s failed: %s", provider, model_name, exc)

    raise RuntimeError(f"{provider} failed: {last_exc}")


async def generate_metadata(
    ig_caption: str,
    ig_username: str,
    api_key: Optional[str],
    video_path: Optional[str] = None,
    learning_context: str = "",
    narration_language: Optional[str] = None,
    visual_context: str = "",
) -> dict[str, str]:
    """Generate high-CTR YouTube Shorts title, description, 15-20 SEO tags, and banner hook
    using Groq (Free), OpenRouter (Free), xAI Grok, Ollama, or Gemini with anti-cliche retry.
    """
    raw_user = (ig_username or "").strip().lstrip("@")
    clean_user = "" if (not raw_user or raw_user.isdigit()) else raw_user
    clean_caption = _clean_source_caption(ig_caption)
    narration_lang = _detect_narration_language(clean_caption, narration_language)

    groq_key = (getattr(settings, "GROQ_API_KEY", "") or "").strip()
    openrouter_key = (getattr(settings, "OPENROUTER_API_KEY", "") or "").strip()
    xai_key = (getattr(settings, "XAI_API_KEY", "") or "").strip()
    ollama_url = (getattr(settings, "OLLAMA_BASE_URL", "") or "").strip()
    ollama_model = (getattr(settings, "OLLAMA_MODEL", "") or "qwen2.5:7b").strip()
    pref = (getattr(settings, "METADATA_AI_PROVIDER", "auto") or "auto").strip().lower()

    recent_titles = get_recent_channel_titles(limit=30)
    if narration_lang == "english":
        recent_titles = [
            t for t in recent_titles
            if not _TELUGU_CHAR_RE.search(t) and not _DEVANAGARI_CHAR_RE.search(t)
        ]
    recent_keys = {normalize_title_key(t) for t in recent_titles if normalize_title_key(t)}

    all_providers = ["groq", "openrouter", "grok", "gemini", "ollama"]
    if pref in all_providers:
        order = [pref] + [p for p in all_providers if p != pref]
    elif narration_lang in ("telugu", "hindi") and get_gemini_keys(api_key):
        order = ["gemini", "groq", "openrouter", "grok"]
    else:
        order = ["groq", "openrouter", "grok", "gemini"]

    frames_b64: Optional[list[str]] = None
    transcript = ""
    if groq_key and any(p in order for p in ("groq", "openrouter", "grok", "ollama")):
        transcript = await _transcribe_with_groq_whisper(video_path, groq_key)

    def _prompt_for(rejected_feedback: str = "") -> str:
        return _build_metadata_prompt(
            clean_caption=clean_caption,
            transcript=transcript,
            learning_context=learning_context,
            recent_titles=recent_titles,
            rejected_feedback=rejected_feedback,
            narration_language=narration_lang,
            visual_context=visual_context,
        )

    def _reject_reason(res: dict[str, str]) -> str:
        title = res.get("ai_title", "")
        desc = res.get("ai_description", "")
        if _NUMBERED_TITLE_RE.search(title):
            return "title contains numbering or part prefix (forbidden)"
        if narration_lang == "telugu":
            if not _TELUGU_CHAR_RE.search(title):
                return "title must be written in Telugu script to match Telugu narration"
            if re.search(r"సాటిస్ఫైయింగ్|రూటీన్|మార్నింగ్|డైలీ|వ్లాగ్|సెలెక్ట్|\bడే\b", title):
                return "title uses transliterated English (Tenglish) words — rewrite in pure natural Telugu"
            desc_no_tags = re.sub(r"#\S+", "", desc).strip()
            if not _TELUGU_CHAR_RE.search(desc_no_tags):
                return "description must be written completely in Telugu script"
        elif narration_lang == "hindi":
            if not _DEVANAGARI_CHAR_RE.search(title):
                return "title must be written in Hindi Devanagari script"
            desc_no_tags = re.sub(r"#\S+", "", desc).strip()
            if not _DEVANAGARI_CHAR_RE.search(desc_no_tags):
                return "description must be written completely in Hindi Devanagari script"
        elif narration_lang == "english":
            if _TELUGU_CHAR_RE.search(title + desc) or _DEVANAGARI_CHAR_RE.search(title + desc):
                return "English-only metadata requested — remove all Telugu/Hindi script characters"
        is_bad, reason = _is_weak_or_duplicate_title(title, recent_keys)
        return reason if is_bad else ""

    openai_configs: dict[str, tuple[str, str, tuple[tuple[str, bool], ...], Optional[dict[str, str]]]] = {}
    if groq_key:
        openai_configs["groq"] = (
            groq_key,
            "https://api.groq.com/openai/v1",
            (("meta-llama/llama-4-scout-17b-16e-instruct", True), ("llama-3.3-70b-versatile", False)),
            None,
        )
    if openrouter_key:
        openai_configs["openrouter"] = (
            openrouter_key,
            "https://openrouter.ai/api/v1",
            (
                ("qwen/qwen2.5-vl-72b-instruct:free", True),
                ("meta-llama/llama-3.3-70b-instruct:free", False),
                ("deepseek/deepseek-chat-v3-0324:free", False),
            ),
            {"HTTP-Referer": "http://localhost:3000", "X-Title": "Insta2Tube"},
        )
    if xai_key:
        openai_configs["grok"] = (
            xai_key,
            "https://api.x.ai/v1",
            (("grok-2-vision-1212", True), ("grok-3-mini", False)),
            None,
        )
    if ollama_url and pref == "ollama":
        openai_configs["ollama"] = ("", ollama_url, ((ollama_model, False),), None)

    best_partial: Optional[dict[str, str]] = None

    for prov in order:
        try:
            if prov in openai_configs:
                key_val, url_val, models_val, headers_val = openai_configs[prov]
                if prov != "ollama" and video_path and frames_b64 is None:
                    frames_b64 = await asyncio.to_thread(_extract_video_keyframes_b64, video_path, 4)
                use_frames = [] if prov == "ollama" else (frames_b64 or [])

                feedback = ""
                for _attempt in range(2):
                    parsed = await _call_openai_compatible(
                        provider=prov,
                        api_key=key_val,
                        base_url=url_val,
                        models=models_val,
                        prompt=_prompt_for(feedback),
                        frames_b64=use_frames,
                        extra_headers=headers_val,
                    )
                    res = _format_ai_result(
                        parsed, ig_caption, ig_username, clean_user, recent_titles, narration_lang, visual_context
                    )
                    best_partial = res
                    reason = _reject_reason(res)
                    if not reason:
                        return res
                    logger.warning("%s returned weak/duplicate title %r (%s); retrying with visual focus", prov, res["ai_title"], reason)
                    feedback = (
                        f"Your previous draft title '{res['ai_title']}' was REJECTED ({reason}). "
                        "Inspect the attached frames/audio carefully and mention ONE concrete visual action, "
                        "outfit/color, location, expression, or twist from THIS clip in a 100% unique title under 52 chars."
                    )
                continue

            if prov == "gemini" and get_gemini_keys(api_key):
                def _call_gemini_with_key(active_key: str) -> dict[str, str]:
                    client = genai.Client(
                        api_key=active_key.strip(),
                        http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
                    )
                    last_exc: Optional[Exception] = None

                    media_part: Any = None
                    uploaded_file: Any = None
                    if video_path:
                        vp = Path(video_path)
                        if vp.is_file():
                            if vp.stat().st_size <= 18 * 1024 * 1024:
                                media_part = types.Part.from_bytes(data=vp.read_bytes(), mime_type="video/mp4")
                            else:
                                import time

                                uploaded_file = client.files.upload(file=str(vp))
                                while uploaded_file.state.name == "PROCESSING":
                                    time.sleep(2.0)
                                    uploaded_file = client.files.get(name=uploaded_file.name)
                                if uploaded_file.state.name == "ACTIVE":
                                    media_part = uploaded_file

                    try:
                        feedback = ""
                        last_result: Optional[dict[str, str]] = None
                        for _attempt in range(2):
                            cur_prompt = _prompt_for(feedback)
                            cur_contents: Any = [media_part, cur_prompt] if media_part is not None else cur_prompt

                            attempt_res: Optional[dict[str, str]] = None
                            for model_name in _GEMINI_MODELS:
                                try:
                                    response = client.models.generate_content(
                                        model=model_name,
                                        contents=cur_contents,
                                        config=types.GenerateContentConfig(
                                            response_mime_type="application/json",
                                        ),
                                    )
                                    parsed_g = _parse_gemini_json(response.text or "")
                                    attempt_res = _format_ai_result(
                                        parsed_g, ig_caption, ig_username, clean_user, recent_titles, narration_lang, visual_context
                                    )
                                    break
                                except Exception as exc:
                                    last_exc = exc
                                    logger.warning("Gemini model %s failed: %s", model_name, exc)

                            if attempt_res is None:
                                kf_b64 = _extract_video_keyframes_b64(video_path, 4)
                                if kf_b64:
                                    kf_contents: list[Any] = [
                                        types.Part.from_bytes(data=base64.b64decode(b), mime_type="image/jpeg")
                                        for b in kf_b64
                                    ]
                                    kf_contents.append(cur_prompt)
                                    for model_name in ("gemini-3.6-flash", "gemini-3.5-flash"):
                                        try:
                                            response = client.models.generate_content(
                                                model=model_name,
                                                contents=kf_contents,
                                                config=types.GenerateContentConfig(
                                                    response_mime_type="application/json",
                                                ),
                                            )
                                            parsed_g = _parse_gemini_json(response.text or "")
                                            attempt_res = _format_ai_result(
                                                parsed_g, ig_caption, ig_username, clean_user, recent_titles, narration_lang, visual_context
                                            )
                                            break
                                        except Exception as exc:
                                            last_exc = exc

                            if attempt_res is None:
                                break

                            last_result = attempt_res
                            reason = _reject_reason(attempt_res)
                            if not reason:
                                return attempt_res
                            logger.warning("Gemini returned weak/duplicate title %r (%s); retrying with visual focus", attempt_res["ai_title"], reason)
                            feedback = (
                                f"Your previous draft title '{attempt_res['ai_title']}' was REJECTED ({reason}). "
                                "Look directly at the attached video frames — describe ONE concrete outfit/color, setting, "
                                "expression, action, or unexpected twist you see in THIS clip in a completely unique title under 52 chars."
                            )

                        if last_result is not None:
                            return last_result
                    finally:
                        if uploaded_file is not None:
                            try:
                                client.files.delete(name=uploaded_file.name)
                            except Exception:
                                pass

                    raise RuntimeError(f"All Gemini models failed: {last_exc}")

                res_g = await asyncio.to_thread(run_with_gemini_keys, _call_gemini_with_key, api_key)
                best_partial = res_g
                if not _reject_reason(res_g):
                    return res_g
        except Exception as exc:
            logger.warning("Metadata provider %s failed: %s", prov, exc)
            continue

    if best_partial is not None:
        fallback_unique = _fallback_metadata(ig_caption, ig_username, recent_keys, visual_context=visual_context)
        if not _reject_reason(best_partial):
            return best_partial
        if not _is_weak_or_duplicate_title(best_partial.get("ai_hook_text", ""), recent_keys)[0]:
            best_partial["ai_title"] = best_partial["ai_hook_text"]
        else:
            best_partial["ai_title"] = fallback_unique["ai_title"]
        return best_partial

    logger.warning("All AI metadata providers failed or unconfigured; using smart fallback metadata.")
    return _fallback_metadata(ig_caption, ig_username, recent_keys, visual_context=visual_context)

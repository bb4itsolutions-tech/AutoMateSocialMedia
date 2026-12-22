"""Story-First Continuous 2D/Ghibli AI Narrator:
1. Detects visual scene flow so the continuous story progresses cleanly with on-screen events.
2. Writes a flowing, cute, emotional first-person Story-First narration (Hindi, English, Telugu)
   with natural conversational expressions — NO choppy fragments and NO awkward silent gaps.
3. Mutes original video audio 100% (eliminating Hindi clash & copyright claims), mixes a gentle
   royalty-free background music bed underneath, and synthesizes expressive cute voice via
   Gemini Native TTS (Leda/Aoede/Puck, single continuous pass) with automatic edge-tts fallback.
4. Burns a FULL-VIDEO sticky Hook Banner, punctuation-weighted synced captions (Nirmala UI for
   Telugu/Hindi), yellow top progress bar, and final Subscribe CTA pill in ONE clean FFmpeg pass.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import shutil
import subprocess

from app.services.win_subprocess import no_window_kwargs
from app.services.media_tools import ensure_ffmpeg_on_path

ensure_ffmpeg_on_path()
import tempfile
import textwrap
import time
import wave
from pathlib import Path
from typing import Any, Literal, Optional

import edge_tts
from google import genai
from google.genai import types
import numpy as np

from app.services.bgm_synth import generate_dynamic_bgm
from app.services.gemini_pool import (
    get_gemini_keys,
    get_key_slot_label,
    is_model_exhausted_today,
    record_gemini_usage,
    run_with_gemini_keys,
)
from app.services.thumbnail_gen import generate_ai_thumbnail

logger = logging.getLogger(__name__)

NarratorLanguage = Literal["english", "hindi", "telugu"]
CaptionScriptMode = Literal["native", "romanized"]
NarratorTone = Literal["satire", "storytelling", "energetic"]
VoiceProfile = Literal["cute_female", "warm_female", "male"]

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
BGM_DIR = _BACKEND_DIR / "data" / "bgm"

_GEMINI_SCRIPT_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)

# Ordered Gemini Native TTS models supporting Leda/Aoede/Puck (auto-rotates if one hits 10 RPD free-tier cap)
_GEMINI_TTS_MODELS = (
    "gemini-2.5-flash-preview-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
)

GEMINI_TTS_VOICES: dict[VoiceProfile, str] = {
    "cute_female": "Leda",     # Cute, bright, expressive young female storyteller
    "warm_female": "Aoede",    # Warm, soothing storytelling female
    "male": "Puck",            # Upbeat, expressive male
}

# Fallback edge-tts voices (cute warm pitch/rate without robotic distortion)
EDGE_FALLBACK_VOICES: dict[NarratorLanguage, dict[VoiceProfile, tuple[str, str, str]]] = {
    "english": {
        "cute_female": ("en-IN-NeerjaExpressiveNeural", "+4%", "+5Hz"),
        "warm_female": ("en-US-AvaNeural", "+2%", "+0Hz"),
        "male": ("en-IN-PrabhatNeural", "+3%", "+0Hz"),
    },
    "hindi": {
        "cute_female": ("hi-IN-SwaraNeural", "+4%", "+6Hz"),
        "warm_female": ("hi-IN-SwaraNeural", "+1%", "+0Hz"),
        "male": ("hi-IN-MadhurNeural", "+3%", "+0Hz"),
    },
    "telugu": {
        "cute_female": ("te-IN-ShrutiNeural", "+4%", "+6Hz"),
        "warm_female": ("te-IN-ShrutiNeural", "+1%", "+0Hz"),
        "male": ("te-IN-MohanNeural", "+3%", "+0Hz"),
    },
}

LANGUAGE_PROMPTS: dict[NarratorLanguage, dict[str, str]] = {
    "english": {
        "persona": (
            "Write in cute, witty, emotional first-person storytelling English like a beloved creator telling a real story. "
            "Include what the characters feel or say naturally inside the story narrative, with smooth connecting transitions."
        ),
        "caption_rule": "Set `caption_text` identical to `narration`.",
    },
    "hindi": {
        "persona": (
            "Write in NATURAL, cute, everyday spoken Hindi (Devanagari script) — the way a charming creator shares a personal "
            "story with her best friend! Mix gentle emotion, relatable Indian family humor, and natural everyday Hinglish words "
            "written in Devanagari (like मॉर्निंग, पार्लर, ऑफिस, मम्मी-पापा, चाय, रेडी)."
        ),
        "caption_rule": (
            "For `narration`, use natural spoken Devanagari Hindi ONLY. For `caption_text`: if romanized is requested, "
            "write clean natural Hinglish (Latin script); if native is requested, set `caption_text` identical to `narration`."
        ),
    },
    "telugu": {
        "persona": (
            "Write in NATURAL, cute, gentle, short everyday spoken Telugu (Telugu script) — like a sweet, charming young Telugu woman "
            "warmly sharing her real life story! Keep sentences SHORT, simple, and conversational (avoid long poetic or complex compound words "
            "so the voiceover stays slow, cute, and perfectly synced with every scene). "
            "Weave any on-screen conversations smoothly into the first-person story so ZERO Hindi remains. "
            "Use relatable, natural Telugu expressions (like అమ్మ-నాన్న, టిఫిన్, రెడీ అవ్వడం, హడావిడి, ఫ్యామిలీ). "
            "CULTURAL LOCALIZATION (CRITICAL): "
            "1) DESTINATION/CITY: Whenever a city, office commute, traffic, beach, or trip is mentioned (even if original Hindi says Mumbai/Delhi/Gurgaon/Pune), ALWAYS localize it to **Hyderabad (హైదరాబాద్)** or **Vizag (వైజాగ్)** (e.g., హైదరాబాద్ ఆఫీస్, హైదరాబాద్ ట్రాఫిక్, వైజాగ్ బీచ్) — NEVER say Mumbai or Delhi! "
            "2) FOOD: NEVER literally transliterate North Indian dishes like Kadhi ('కడి'), Chole, or Rajma! Always adapt to natural Telugu comfort food (e.g., వేడి వేడి అన్నం, పప్పు, రసం, బజ్జీలు, పకోడీ, బిర్యానీ, వేడి వేడి కాఫీ/టీ)."
        ),
        "caption_rule": (
            "For `narration`, use natural spoken Telugu script ONLY (zero Hindi words/script, ZERO emojis). "
            "For `caption_text`: if romanized is requested, write crisp natural Tenglish (Latin script, ZERO emojis); "
            "if native is requested, set `caption_text` identical to `narration`."
        ),
    },
}

TONE_HINTS: dict[NarratorTone, str] = {
    "satire": "Blend playful everyday humor and cute relatable commentary with genuine emotional warmth.",
    "storytelling": "Lean into warm, heartfelt, captivating first-person storytelling with gentle smile-worthy moments.",
    "energetic": "Keep the pacing bright, cheerful, cute, and addictive for high YouTube retention.",
}

_PTS_RE = re.compile(r"pts_time:(\d+(?:\.\d+)?)")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]+")
_TELUGU_RE = re.compile(r"[\u0C00-\u0C7F]+")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E0-\U0001F1FF"
    "\ufe0f\u200d"
    "]+",
    flags=re.UNICODE,
)


def _strip_emojis(text: str) -> str:
    """Remove emojis from burned-in libass subtitles/banners (Nirmala UI renders emojis as ugly yellow outlines)."""
    if not text:
        return ""
    return re.sub(r"\s{2,}", " ", _EMOJI_RE.sub("", text)).strip()


def _has_wrong_script(text: str, language: NarratorLanguage) -> bool:
    if not text:
        return False
    if language == "telugu":
        return bool(_DEVANAGARI_RE.search(text))
    if language == "hindi":
        return bool(_TELUGU_RE.search(text))
    if language == "english":
        return bool(_DEVANAGARI_RE.search(text) or _TELUGU_RE.search(text))
    return False


def _strip_wrong_script(text: str, language: NarratorLanguage) -> str:
    if not text:
        return ""
    if language == "telugu":
        cleaned = _DEVANAGARI_RE.sub("", text)
    elif language == "hindi":
        cleaned = _TELUGU_RE.sub("", text)
    elif language == "english":
        cleaned = _TELUGU_RE.sub("", _DEVANAGARI_RE.sub("", text))
    else:
        cleaned = text
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _purify_mixed_text_sync(text: str, language: NarratorLanguage, api_key: str) -> str:
    """Convert any accidentally mixed script (e.g. Hindi word inside Telugu) into 100% pure target script."""
    if not _has_wrong_script(text, language):
        return text
    if api_key and api_key.strip():
        try:
            client = genai.Client(api_key=api_key.strip())
            prompt = (
                f"Rewrite this exact phrase in 100% pure natural {language.upper()} script ONLY "
                f"(keep the exact meaning, ZERO words or letters from any other Indian script):\n\n{text}"
            )
            for model_name in ("gemini-3.5-flash-lite", "gemini-flash-latest"):
                try:
                    resp = client.models.generate_content(model=model_name, contents=prompt)
                    fixed = (resp.text or "").strip().strip('"').strip("'")
                    if fixed and not _has_wrong_script(fixed, language):
                        return fixed
                except Exception:
                    continue
        except Exception as exc:
            logger.warning("Script purity rewrite failed (%s); stripping foreign glyphs.", exc)
    return _strip_wrong_script(text, language)


def _ensure_soft_bgm_track() -> Optional[Path]:
    """Return an existing custom BGM track in data/bgm/ or synthesize a soft, zero-claim ambient pad."""
    BGM_DIR.mkdir(parents=True, exist_ok=True)
    for ext in ("*.mp3", "*.wav", "*.m4a", "*.ogg"):
        found = sorted(BGM_DIR.glob(ext))
        if found:
            return found[0]

    out_mp3 = BGM_DIR / "soft_story_pad.mp3"
    sr = 44100
    duration_sec = 24.0
    total_samples = int(sr * duration_sec)
    t = np.linspace(0, duration_sec, total_samples, endpoint=False, dtype=np.float64)

    # Warm dreamy Ghibli-inspired chords: Fmaj7 -> G6 -> Em7 -> Am7
    chords = [
        (174.61, 220.00, 261.63, 329.63),
        (196.00, 246.94, 293.66, 329.63),
        (164.81, 196.00, 246.94, 293.66),
        (220.00, 261.63, 329.63, 392.00),
    ]
    chord_len = duration_sec / len(chords)
    audio = np.zeros(total_samples, dtype=np.float64)

    for idx, freqs in enumerate(chords):
        start_s = idx * chord_len
        end_s = (idx + 1) * chord_len
        mask = (t >= start_s) & (t < end_s)
        local_t = t[mask] - start_s
        fade = np.minimum(1.0, local_t / 0.5) * np.minimum(1.0, (chord_len - local_t) / 0.5)
        pad = np.zeros_like(local_t)
        for f in freqs:
            pad += 0.30 * np.sin(2.0 * math.pi * f * local_t)
            pad += 0.08 * np.sin(2.0 * math.pi * (f * 2.0) * local_t)
        audio[mask] = pad * fade

    # Gentle soft heart-pulse + smooth loop edges
    loop_fade = np.minimum(1.0, t / 0.35) * np.minimum(1.0, (duration_sec - t) / 0.35)
    audio *= loop_fade
    peak = np.max(np.abs(audio)) or 1.0
    audio = (audio / peak) * 0.38
    pcm = np.clip(audio * 32767.0, -32767, 32767).astype(np.int16)
    stereo = np.column_stack((pcm, pcm)).flatten()

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_wav = Path(tmp.name)
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(stereo.tobytes())

        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin:
            proc = subprocess.run(
                [ffmpeg_bin, "-y", "-i", str(tmp_wav), "-c:a", "libmp3lame", "-b:a", "160k", str(out_mp3)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and out_mp3.is_file():
                return out_mp3
        fallback_wav = BGM_DIR / "soft_story_pad.wav"
        shutil.copy2(tmp_wav, fallback_wav)
        return fallback_wav
    except Exception as exc:
        logger.warning("Could not synthesize soft BGM (%s); proceeding with voice-only audio.", exc)
        return None
    finally:
        tmp_wav.unlink(missing_ok=True)


def probe_video_info(video_path: str) -> dict[str, Any]:
    """Return duration (sec), width, height, and has_audio for a video via ffprobe."""
    from app.services.media_tools import has_ffprobe, probe_video_basic

    if not has_ffprobe():
        return probe_video_basic(video_path)
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration:stream=codec_type,width,height",
        "-of", "json",
        video_path,
    ]
    out = subprocess.check_output(cmd, stdin=subprocess.DEVNULL, text=True, **no_window_kwargs())
    data = json.loads(out)
    duration = float((data.get("format") or {}).get("duration") or 0.0)
    width, height = 720, 1280
    has_audio = False
    for stream in data.get("streams") or []:
        if stream.get("codec_type") == "video" and stream.get("width"):
            width = int(stream["width"])
            height = int(stream["height"])
        elif stream.get("codec_type") == "audio":
            has_audio = True
    return {"duration": duration, "width": width, "height": height, "has_audio": has_audio}


# Natural cute-story speaking rates (words/sec) with 0.5s breathing pauses between scenes
WORDS_PER_SEC_BY_LANG: dict[NarratorLanguage, float] = {
    "english": 1.45,
    "hindi": 1.30,
    "telugu": 1.25,
}

# Subtle per-emotion delivery guidance for expressive TTS matching on-screen action
EMOTION_TTS_HINTS: dict[str, tuple[str, int, int]] = {
    # emotion: (gemini_delivery_hint, edge_rate_delta_pct, edge_pitch_delta_hz)
    "excited": ("bright, excited, high-energy smiling delivery", 4, 3),
    "funny": ("playful, mischievous, witty comedic timing", 2, 2),
    "surprised": ("genuinely surprised, curious, dramatic reaction", 3, 4),
    "warm": ("warm, affectionate, cozy storytelling voice", 0, 0),
    "emotional": ("soft, heartfelt, touching emotional voice", -4, -2),
    "suspense": ("hushed, intriguing, suspenseful build-up", -3, -2),
    "calm": ("gentle, relaxed, natural conversational pace", -1, 0),
}


def _parse_pct(val: str) -> int:
    m = re.search(r"([+-]?\d+)", val or "0")
    return int(m.group(1)) if m else 0


def _adjust_edge_prosody(base_rate: str, base_pitch: str, emotion: str) -> tuple[str, str]:
    _, dr, dp = EMOTION_TTS_HINTS.get(emotion, EMOTION_TTS_HINTS["warm"])
    r = max(-15, min(20, _parse_pct(base_rate) + dr))
    p = max(-10, min(15, _parse_pct(base_pitch) + dp))
    return f"{r:+d}%", f"{p:+d}Hz"


_BLACK_END_RE = re.compile(r"black_end:(\d+(?:\.\d+)?)")
_BLACK_START_RE = re.compile(r"black_start:(\d+(?:\.\d+)?)")


def detect_video_scenes(
    video_path: str,
    duration: float,
    min_scene_sec: Optional[float] = None,
    max_scenes: Optional[int] = None,
    max_single_scene_sec: float = 14.0,
) -> list[dict[str, Any]]:
    """Detect visual shot cuts + fade-to-black transitions and subdivide long shots for tight sync."""
    ensure_ffmpeg_on_path()
    if min_scene_sec is None:
        min_scene_sec = 3.0 if duration <= 65.0 else 4.0
    if max_scenes is None:
        max_scenes = max(3, min(22, round(duration / 7.5)))

    strong_cuts: list[float] = []
    soft_cuts: list[float] = []
    fade_cuts: list[float] = []

    # 1. Primary: PySceneDetect AdaptiveDetector (industry-standard shot boundary detection)
    try:
        from scenedetect import AdaptiveDetector, detect as scenedetect_detect

        sd_list = scenedetect_detect(video_path, AdaptiveDetector(adaptive_threshold=2.6, min_scene_len=24))
        for _start_tc, end_tc in sd_list[:-1]:
            t = round(float(end_tc.seconds), 2)
            if 1.5 < t < max(2.0, duration - 1.5):
                strong_cuts.append(t)
    except Exception as sd_exc:
        logger.debug("PySceneDetect skipped (%s), using FFmpeg detector", sd_exc)

    try:
        # 2. FFmpeg fade-to-black + soft transition detection (supplements PySceneDetect)
        proc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-i", video_path,
                "-vf", "blackdetect=d=0.14:pix_th=0.10,select='gt(scene,0.16)',showinfo",
                "-f", "null", "-",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            **no_window_kwargs(),
        )
        for line in (proc.stderr or "").splitlines():
            bm_end = _BLACK_END_RE.search(line)
            if bm_end:
                t = float(bm_end.group(1))
                if 1.5 < t < max(2.0, duration - 1.5):
                    fade_cuts.append(round(t, 2))
            else:
                bm_start = _BLACK_START_RE.search(line)
                if bm_start:
                    t = float(bm_start.group(1))
                    if 1.5 < t < max(2.0, duration - 1.5):
                        fade_cuts.append(round(t, 2))
            m = _PTS_RE.search(line)
            if m:
                t = float(m.group(1))
                if 1.5 < t < max(2.0, duration - 1.5):
                    soft_cuts.append(round(t, 2))
    except Exception as exc:
        logger.warning("FFmpeg scene detection fallback (%s)", exc)

    # Secondary higher-confidence cut list (>= 0.25) so true shot cuts beat minor motion jitter
    try:
        proc_hi = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-i", video_path,
                "-vf", "select='gt(scene,0.25)',showinfo",
                "-f", "null", "-",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            **no_window_kwargs(),
        )
        for line in (proc_hi.stderr or "").splitlines():
            m = _PTS_RE.search(line)
            if m:
                t = float(m.group(1))
                if 1.5 < t < max(2.0, duration - 1.5):
                    strong_cuts.append(round(t, 2))
    except Exception:
        pass

    # Merge fades + strong cuts first; use soft cuts to fill gaps where shots have gentle transitions
    primary_cuts = sorted(set(fade_cuts + strong_cuts))
    if len(primary_cuts) < max(2, int(duration / 18.0)) and soft_cuts:
        primary_cuts = sorted(set(primary_cuts + soft_cuts))

    filtered_cuts: list[float] = []
    last_cut = 0.0
    for c in primary_cuts:
        if c - last_cut >= min_scene_sec and (duration - c) >= 2.2:
            filtered_cuts.append(c)
            last_cut = c

    # Subdivide any overly long continuous shot (> max_single_scene_sec) so narration never drifts
    def _subdivide_long_spans(cuts: list[float]) -> list[float]:
        pts = [0.0, *cuts, duration]
        new_cuts = list(cuts)
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            span = b - a
            if span <= max_single_scene_sec:
                continue
            pieces = max(2, round(span / 9.5))
            step = span / pieces
            for k in range(1, pieces):
                target_t = a + k * step
                # Prefer a real soft visual change near the ideal split point (+/- 2.2s)
                near_soft = [sc for sc in soft_cuts if (target_t - 2.2) <= sc <= (target_t + 2.2)]
                chosen = min(near_soft, key=lambda x: abs(x - target_t)) if near_soft else round(target_t, 2)
                if (chosen - a) >= 2.5 and (b - chosen) >= 2.5:
                    new_cuts.append(round(chosen, 2))
        deduped: list[float] = []
        prev = 0.0
        for c in sorted(set(new_cuts)):
            if c - prev >= max(2.4, min_scene_sec * 0.8) and (duration - c) >= 2.0:
                deduped.append(c)
                prev = c
        return deduped

    filtered_cuts = _subdivide_long_spans(filtered_cuts)

    # Cap total scenes by iteratively merging the shortest adjacent span
    while len(filtered_cuts) + 1 > max_scenes:
        pts = [0.0, *filtered_cuts, duration]
        durations = [pts[i + 1] - pts[i] for i in range(len(pts) - 1)]
        min_idx = min(range(len(durations)), key=lambda i: durations[i])
        drop_idx = min(len(filtered_cuts) - 1, min_idx if min_idx < len(filtered_cuts) else min_idx - 1)
        filtered_cuts.pop(drop_idx)

    if not filtered_cuts:
        count = max(3, min(max_scenes, round(duration / 8.0)))
        step = duration / count
        return [
            {
                "beat": i + 1,
                "start_sec": round(i * step, 2),
                "end_sec": round(duration if i == count - 1 else (i + 1) * step, 2),
                "cut_type": "paced",
            }
            for i in range(count)
        ]

    fade_set = set(fade_cuts)
    strong_set = set(strong_cuts)
    boundaries = [0.0, *filtered_cuts, round(duration, 2)]
    results: list[dict[str, Any]] = []
    for i in range(len(boundaries) - 1):
        s_t = boundaries[i]
        e_t = boundaries[i + 1]
        if i == 0:
            ctype = "opening"
        elif s_t in fade_set:
            ctype = "fade"
        elif s_t in strong_set:
            ctype = "cut"
        else:
            ctype = "paced"
        results.append(
            {
                "beat": i + 1,
                "start_sec": s_t,
                "end_sec": e_t,
                "cut_type": ctype,
            }
        )
    return results


def _get_audio_duration(path: Path) -> float:
    from app.services.media_tools import has_ffprobe, probe_duration

    if not has_ffprobe():
        return probe_duration(path)
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        stdin=subprocess.DEVNULL,
        text=True,
    ).strip()
    return float(out or 0.0)


def _write_pcm_wav(pcm_bytes: bytes, out_wav: Path, rate: int = 24000) -> None:
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm_bytes)


def _trim_beat_to_word_budget(text: str, max_words: int) -> str:
    """Trim excess words cleanly at a sentence/clause boundary if Gemini writes more than a scene can hold."""
    words = text.split()
    if len(words) <= max_words:
        return text
    # Prefer cutting at sentence punctuation within [65%..100%] of max_words
    best_cut = max_words
    lo = max(3, int(max_words * 0.65))
    for i in range(max_words, lo - 1, -1):
        if words[i - 1].endswith((".", "!", "?", "।", "...")):
            best_cut = i
            break
    else:
        for i in range(max_words, lo - 1, -1):
            if words[i - 1].endswith((",", ";", ":")):
                best_cut = i
                break
    trimmed = " ".join(words[:best_cut]).rstrip(",;:")
    if trimmed and not trimmed.endswith((".", "!", "?", "।", "...")):
        trimmed += "."
    return trimmed


class ScriptTooShortError(ValueError):
    """Raised when the narration script cannot cover the video, BEFORE any TTS quota is spent."""


async def generate_narrator_script(
    video_path: str,
    api_key: str,
    language: NarratorLanguage = "english",
    caption_script: CaptionScriptMode = "native",
    tone: NarratorTone = "satire",
    learning_context: str = "",
    allow_short_draft: bool = False,
) -> dict[str, Any]:
    """Understand the full video + scene cuts and write a continuous, flowing Story-First narrative with zero gaps."""
    if not get_gemini_keys(api_key):
        raise ValueError("Gemini API is switched off or no Gemini API keys are configured.")

    info = await asyncio.to_thread(probe_video_info, video_path)
    duration = max(5.0, info["duration"])
    raw_scenes = await asyncio.to_thread(
        detect_video_scenes, video_path, duration, 3.5, max(4, min(20, round(duration / 6.5))), 14.0
    )
    if len(raw_scenes) >= 2:
        intro = dict(raw_scenes[0])
        if float(intro["end_sec"]) > 9.0:
            intro["end_sec"] = 7.5
            raw_scenes[1] = {**raw_scenes[1], "start_sec": 7.5}
        min_rest = 6.5 if duration <= 65.0 else 10.5
        grouped_rest: list[dict[str, Any]] = []
        for s in raw_scenes[1:]:
            if not grouped_rest:
                grouped_rest.append(dict(s))
            else:
                cur_dur = float(grouped_rest[-1]["end_sec"]) - float(grouped_rest[-1]["start_sec"])
                if cur_dur < min_rest:
                    grouped_rest[-1]["end_sec"] = float(s["end_sec"])
                else:
                    grouped_rest.append(dict(s))
        scenes = [intro, *grouped_rest]
        for idx, sc in enumerate(scenes):
            sc["beat"] = idx + 1
    else:
        scenes = raw_scenes

    # Calibrate words/sec per language so EVERY scene's voice fits its exact video timestamps
    wps = WORDS_PER_SEC_BY_LANG.get(language, 2.0)
    total_target_words = max(18, round(duration * wps))
    scene_lines = []
    for s in scenes:
        s_dur = max(2.0, s["end_sec"] - s["start_sec"])
        w_est = max(4, round(s_dur * wps))
        w_max = max(w_est + 2, round(s_dur * (wps * 1.15)))
        scene_lines.append(
            f"- Beat {s['beat']} ({s['start_sec']:.1f}s -> {s['end_sec']:.1f}s, {s_dur:.1f}s): target ~{w_est} words (STRICT MAX {w_max} words)"
        )
    scene_guide = "\n".join(scene_lines)

    lang_cfg = LANGUAGE_PROMPTS[language]
    tone_hint = TONE_HINTS[tone]
    learning_block = f"\n{learning_context}\n" if learning_context.strip() else ""

    prompt = f"""You are an expert viral YouTube storyteller, dubbing director, and scriptwriter.
Watch this entire video ({duration:.1f} seconds long — visuals, characters, expressions, actions, AND original audio) from start to finish.
{learning_block}
EXACT VISUAL SCENE TIMELINE ({len(scenes)} beats covering 0.0s to {duration:.1f}s, totaling ~{total_target_words} words at ~{wps:.2f} words/sec):
{scene_guide}

CRITICAL SYNC & QUALITY RULES (FOLLOW STRICTLY):
1. **Strict Visual-to-Audio Sync FIRST (Every Beat Matches What Is On Screen):**
   - You MUST output EXACTLY {len(scenes)} beats matching the timestamps above (`beat` 1 to {len(scenes)}).
   - Each beat's `narration` MUST directly correspond to the exact characters, actions, expressions, or dialogue happening on screen between `start_sec` and `end_sec`.
   - NEVER describe a scene early or late! If a character laughs, enters a room, cooks, rides a bike, or reacts at 18.0s–25.0s, that reaction MUST be narrated inside that exact beat — not in Beat 1 or Beat 5.
   - You may add witty inner thoughts, emotional commentary, or extra storytelling flavor ONLY after anchoring what is visibly happening in that beat, and ONLY while staying within that beat's STRICT MAX word limit!
2. **Look-Ahead Montage Flow & Continuous Story:**
   - First understand the entire video from 0.0s to {duration:.1f}s so every beat knows what scene comes NEXT.
   - Keep each beat's line short, cute, conversational, and punchy (around 6-14 words per scene) so it breathes naturally with the visuals instead of sounding rushed.
3. **Character & Emotion Awareness:**
   - For each beat, identify who is on screen (`characters`) and choose the exact matching `emotion` from: `"excited"`, `"funny"`, `"surprised"`, `"warm"`, `"emotional"`, `"suspense"`, `"calm"`.
   - Adapt the storytelling perspective naturally to the characters and mood of the video (whether it's a cute 2D story, family comedy, emotional moment, travel vlog, or dramatic twist).
4. **All Spoken Dialogue Absorbed into Target Language:**
   - Original ambient sound is kept softly in the background while our cute voice leads the story.
   - Whenever anyone speaks on screen in another language, weave what they say cleanly into the {language.upper()} narration during THAT exact beat — ZERO foreign-script words!
5. **Exact Word-Budget Discipline (Works for ANY Video Length):**
   - Respect EACH beat's word target (~{wps:.2f} words/sec for {language}) and NEVER exceed its STRICT MAX words. This guarantees the voice and captions stay 100% locked to the video whether the clip is 15 seconds, 2 minutes, or 5 minutes long.
6. **Retention, Subscribe Ending & Cover:**
   - Beat 1: Open with a punchy, curiosity-sparking line grounded in the opening visual/character so viewers don't scroll away.
   - Final Beat (CRITICAL): Reserve the final 5–7 words specifically as a natural, cute Subscribe CTA sentence (e.g., in Telugu: `"ఇలాంటి మరిన్ని వీడియోస్ కోసం మన ఛానెల్‌ని సబ్‌స్క్రైబ్ చేసుకోండి!"`, in Hindi: `"ऐसे ही और वीडियो के लिए चैनल को सब्सक्राइब ज़रूर करें!"`, in English: `"Hit subscribe so you don't miss the next story!"`) fitting cleanly inside the final beat's word budget before {duration:.1f}s!
   - `hook_headline`: 3–5 word curiosity/reaction banner (max 28 chars) in {language} with **ZERO emojis**.
   - `thumbnail_timestamp`: float seconds (0.5 to {max(1.0, duration - 0.5):.1f}) of the most expressive hero frame.
   - `music_mood`: one of `"romantic_warm"`, `"cozy_lofi"`, `"emotional_piano"`, `"playful_quirky"`, `"dramatic_twist"`.
   - `music_bpm`: integer 68 to 116.
6. **Language & Script Rules:**
   - {lang_cfg["persona"]}
   - Tone: {tone_hint}
   - {lang_cfg["caption_rule"]} (Requested caption_script = "{caption_script}")

Return ONLY valid JSON (no markdown fences):
{{
  "series_context": "Short label of the story/video theme",
  "dominant_gender": "female",
  "hook_headline": "Short 3-5 word sticky banner title",
  "thumbnail_timestamp": 2.5,
  "music_mood": "romantic_warm",
  "music_bpm": 86,
  "beats": [
    {{
      "beat": 1,
      "start_sec": 0.0,
      "end_sec": 6.5,
      "speaker": "narrator",
      "characters": "Who is on screen in this beat",
      "emotion": "warm",
      "visual": "Exact visual action happening in this beat",
      "narration": "Synced, expressive narration strictly fitting this beat's word budget.",
      "caption_text": "Same synced text formatted for {caption_script}"
    }}
  ]
}}
"""

    def _call_gemini_with_key(active_key: str) -> tuple[dict[str, Any], str, str]:
        client = genai.Client(api_key=active_key.strip())
        video_file = client.files.upload(file=video_path)
        min_required_words = max(18, int(total_target_words * 0.92))
        try:
            while video_file.state.name == "PROCESSING":
                time.sleep(2.5)
                video_file = client.files.get(name=video_file.name)
            if video_file.state.name != "ACTIVE":
                raise RuntimeError(f"Gemini file processing failed: {video_file.state.name}")

            def _count_words(obj: Any) -> int:
                if not isinstance(obj, dict):
                    return 0
                return sum(len(str(b.get("narration") or "").split()) for b in (obj.get("beats") or []))

            def _gen_json(model_name: str, contents: Any, temperature: float) -> Optional[dict[str, Any]]:
                """Call one model (SDK already handles transient retries). Returns parsed JSON dict or None."""
                nonlocal last_err
                if is_model_exhausted_today(active_key, model_name):
                    return None
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=temperature,
                        ),
                    )
                    parsed_obj = json.loads((resp.text or "").strip())
                    if isinstance(parsed_obj, dict) and parsed_obj.get("beats"):
                        return parsed_obj
                    return None
                except Exception as exc:
                    last_err = exc
                    msg = str(exc)
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg.upper():
                        record_gemini_usage(active_key, model_name, kind="script", exhausted=True)
                        logger.warning("Narrator %s quota exhausted on this key", model_name)
                        return None
                    logger.warning("Narrator Gemini %s failed: %s", model_name, msg[:160])
                    return None

            last_err: Optional[Exception] = None
            best: Optional[dict[str, Any]] = None
            best_model = ""
            best_words = 0

            # Attach labeled middle keyframes per chapter so Gemini anchors visuals to exact timestamps
            from app.services.lab_studio import _extract_scene_keyframes

            kf_items = _extract_scene_keyframes(Path(video_path), scenes)
            draft_contents: list[Any] = [video_file]
            if kf_items:
                draft_contents.append("LABELED CHAPTER KEYFRAMES (exact visual anchor for each chapter):")
                for sc, jpg_bytes in kf_items:
                    draft_contents.append(f"Chapter {sc['beat']} ({sc['start_sec']:.1f}s -> {sc['end_sec']:.1f}s):")
                    draft_contents.append(types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg"))
            draft_contents.append(prompt)

            # 1. Draft: try each model until one returns a FULL-LENGTH script (keep the longest as fallback)
            for model_name in _GEMINI_SCRIPT_MODELS:
                draft = _gen_json(model_name, draft_contents, 0.80)
                if draft is None:
                    continue
                words = _count_words(draft)
                logger.info("Narrator draft from %s: %d words (target %d)", model_name, words, total_target_words)
                if words > best_words:
                    best, best_model, best_words = draft, model_name, words
                if words >= min_required_words:
                    break

            # 2. Expand: if still short, try lightweight text-only expansion first (fast & avoids 503) across models
            if best is not None and best_words < min_required_words:
                per_beat = round(total_target_words / max(1, len(scenes)))
                exp_order = [best_model] + [m for m in _GEMINI_SCRIPT_MODELS if m != best_model]
                for exp_round in range(2):
                    if best_words >= min_required_words:
                        break
                    for exp_model in exp_order:
                        if best_words >= min_required_words:
                            break
                        logger.warning(
                            "Narrator script too short (%d/%d words for %.1fs video); expanding round %d with %s",
                            best_words, total_target_words, duration, exp_round + 1, exp_model,
                        )
                        expand_prompt = (
                            f"This narration JSON has only {best_words} words for a {duration:.1f}-second video, so the voice "
                            f"would stop early and leave silence. Rewrite the COMPLETE JSON keeping the exact same {len(scenes)} beats "
                            f"and timestamps, making EVERY beat ~{per_beat} words of rich, cute, conversational {language.upper()} "
                            f"that matches what happens on screen in that beat. TOTAL must be ~{total_target_words} words "
                            f"(STRICT MINIMUM {min_required_words}). Keep all other fields.\n\n"
                            f"Draft:\n{json.dumps(best, ensure_ascii=False)}"
                        )
                        expanded = _gen_json(exp_model, expand_prompt, 0.82)
                        exp_words = _count_words(expanded)
                        if expanded is not None and exp_words > best_words:
                            best, best_words = expanded, exp_words
                            if exp_model not in best_model:
                                best_model = f"{best_model}+{exp_model}"
                            break

            if best is None:
                raise RuntimeError(f"All Gemini models failed for narration: {last_err}")
            if not allow_short_draft and best_words < int(total_target_words * 0.80):
                raise ScriptTooShortError(
                    f"Gemini script models are overloaded right now (503) — the script came back with only "
                    f"{best_words} of ~{total_target_words} words needed for this {duration:.0f}s video, which would "
                    f"leave silence after ~{round(best_words / max(0.5, wps))}s. No voice quota was used. "
                    f"Please try again in 1-2 minutes."
                )
            record_gemini_usage(active_key, best_model.split("+")[0], kind="script")
            return best, best_model, get_key_slot_label(active_key)
        finally:
            try:
                client.files.delete(name=video_file.name)
            except Exception:
                pass

    parsed_res, model_used, script_key_label = await asyncio.to_thread(
        run_with_gemini_keys, _call_gemini_with_key, api_key
    )
    raw_beats = parsed_res.get("beats") or []
    final_words = sum(len(str(b.get("narration") or "").split()) for b in raw_beats)
    # FAIL-SAFE: never hand a too-short script to TTS (it would waste quota and leave silence at the end)
    short_warning: Optional[str] = None
    if final_words < int(total_target_words * 0.80):
        if not allow_short_draft:
            raise ScriptTooShortError(
                f"Gemini script models are overloaded right now (503) — the script came back with only "
                f"{final_words} of ~{total_target_words} words needed for this {duration:.0f}s video, which would "
                f"leave silence after ~{round(final_words / max(0.5, wps))}s. No voice quota was used. "
                f"Please try again in 1-2 minutes."
            )
        short_warning = (
            f"Draft has {final_words}/{total_target_words} words (~{round(final_words / max(0.5, wps))}s for {duration:.0f}s video). "
            f"Expand a few beats before clicking Render Edited Script."
        )
    dominant_gender = str(parsed_res.get("dominant_gender") or "female").strip().lower()
    if dominant_gender not in ("female", "male"):
        dominant_gender = "female"

    normalized_beats: list[dict[str, Any]] = []
    for idx, src in enumerate(raw_beats):
        scene = scenes[idx] if idx < len(scenes) else {
            "start_sec": round((idx / max(1, len(raw_beats))) * duration, 2),
            "end_sec": round(((idx + 1) / max(1, len(raw_beats))) * duration, 2),
        }
        narration = str(src.get("narration") or "").strip()
        cap_txt = str(src.get("caption_text") or narration).strip()
        if not narration:
            continue
        s_dur = max(2.0, float(scene["end_sec"]) - float(scene["start_sec"]))
        strict_max_w = max(6, round(s_dur * (wps * 1.25)))
        if len(narration.split()) > strict_max_w + 3:
            same_cap = (cap_txt == narration)
            narration = _trim_beat_to_word_budget(narration, strict_max_w)
            cap_txt = narration if same_cap else _trim_beat_to_word_budget(cap_txt, strict_max_w)
        raw_emotion = str(src.get("emotion") or "warm").strip().lower()
        if raw_emotion not in EMOTION_TTS_HINTS:
            raw_emotion = "warm"
        normalized_beats.append({
            "beat": len(normalized_beats) + 1,
            "start_sec": round(float(scene["start_sec"]), 2),
            "end_sec": round(float(scene["end_sec"]), 2),
            "speaker": "narrator",
            "characters": str(src.get("characters") or "").strip(),
            "emotion": raw_emotion,
            "visual": str(src.get("visual") or "").strip(),
            "narration": narration,
            "caption_text": cap_txt,
        })

    hook_headline = _strip_emojis(str(parsed_res.get("hook_headline") or "").strip())
    if hook_headline and _has_wrong_script(hook_headline, language):
        hook_headline = await asyncio.to_thread(_purify_mixed_text_sync, hook_headline, language, api_key)
    for b in normalized_beats:
        b["narration"] = _strip_emojis(b["narration"])
        b["caption_text"] = _strip_emojis(b["caption_text"])
        if _has_wrong_script(b["narration"], language):
            b["narration"] = await asyncio.to_thread(_purify_mixed_text_sync, b["narration"], language, api_key)
        if _has_wrong_script(b["caption_text"], language):
            b["caption_text"] = await asyncio.to_thread(_purify_mixed_text_sync, b["caption_text"], language, api_key)

    if not hook_headline:
        first_narr = next((b["caption_text"] for b in normalized_beats if b["caption_text"]), "")
        hook_headline = " ".join(first_narr.split()[:5])

    suggested_profile: VoiceProfile = "male" if dominant_gender == "male" else "cute_female"
    raw_mood = str(parsed_res.get("music_mood") or "cozy_lofi").strip().lower()
    if raw_mood not in {"romantic_warm", "cozy_lofi", "emotional_piano", "playful_quirky", "dramatic_twist"}:
        raw_mood = "cozy_lofi"
    try:
        raw_bpm = max(68, min(116, int(parsed_res.get("music_bpm") or 84)))
    except Exception:
        raw_bpm = 84
    try:
        thumb_ts = max(0.5, min(max(0.6, duration - 0.5), float(parsed_res.get("thumbnail_timestamp") or min(2.0, duration * 0.25))))
    except Exception:
        thumb_ts = min(2.0, duration * 0.25)

    return {
        "series_context": str(parsed_res.get("series_context") or "").strip(),
        "dominant_gender": dominant_gender,
        "suggested_voice_profile": suggested_profile,
        "hook_headline": hook_headline,
        "music_mood": raw_mood,
        "music_bpm": raw_bpm,
        "thumbnail_timestamp": round(thumb_ts, 2),
        "beats": normalized_beats,
        "scenes": scenes,
        "model": model_used,
        "api_key_label": script_key_label,
        "duration": duration,
        "video_info": info,
        "short_warning": short_warning,
    }


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _build_ass_subtitles(
    words: list[dict[str, Any]],
    ass_path: Path,
    width: int,
    height: int,
    video_dur: float,
    language: NarratorLanguage,
    caption_script: CaptionScriptMode,
    hook_headline: str = "",
    include_subscribe_cta: bool = True,
    subscribe_text: str = "Subscribe for more",
) -> None:
    """Write ASS subtitles with sticky FULL-VIDEO Hook Banner, weighted word sync, and Subscribe CTA."""
    use_indic_font = language in ("hindi", "telugu") and caption_script == "native"
    font_name = "Nirmala UI" if use_indic_font else "Arial"
    font_size = max(28, round(min(width, height) * (0.060 if use_indic_font else 0.066)))
    hook_font_size = max(24, round(font_size * 0.72))
    sub_font_size = max(24, round(font_size * 0.78))
    margin_v = round(height * (0.23 if height > width else 0.10))
    hook_margin_v = round(height * (0.085 if height > width else 0.055))
    sub_margin_v = round(height * (0.14 if height > width else 0.05))
    margin_lr = round(width * 0.07)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},&H00FFFFFF,&H0000E6FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,4,2,2,{margin_lr},{margin_lr},{margin_v},1
Style: Hook,{font_name},{hook_font_size},&H0000E6FF,&H00FFFFFF,&H00000000,&HC80F172A,-1,0,0,0,100,100,0,0,3,10,0,8,{margin_lr},{margin_lr},{hook_margin_v},1
Style: Subscribe,{font_name},{sub_font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&HE61D1AE1,-1,0,0,0,100,100,0,0,3,12,0,2,{margin_lr},{margin_lr},{sub_margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    if hook_headline.strip():
        clean_hook = _strip_emojis(hook_headline).replace("{", "").replace("}", "")
        wrapped_hook = r"\N".join(textwrap.wrap(clean_hook, width=22)[:2]) or clean_hook
        # Stick across the COMPLETE video duration!
        lines.append(
            f"Dialogue: 1,0:00:00.00,{_fmt_ass_time(video_dur)},Hook,,0,0,0,,{{\\fad(250,250)}}{wrapped_hook}\n"
        )

    if include_subscribe_cta and subscribe_text.strip() and video_dur > 4.0:
        sub_s = max(0.0, video_dur - 2.8)
        clean_sub = subscribe_text.strip().replace("{", "").replace("}", "")
        lines.append(
            f"Dialogue: 2,{_fmt_ass_time(sub_s)},{_fmt_ass_time(video_dur)},Subscribe,,0,0,0,,{{\\fad(220,220)}}🔔 {clean_sub}\n"
        )

    chunk_size = 3
    for i in range(0, len(words), chunk_size):
        group = words[i : i + chunk_size]
        if not group:
            continue
        g_start = group[0]["start"]
        g_end = group[-1]["end"] + 0.04
        if i + chunk_size < len(words):
            next_start = words[i + chunk_size]["start"]
            if g_end > next_start:
                g_end = max(g_start + 0.05, next_start - 0.01)

        for active_idx in range(len(group)):
            w_start = group[active_idx]["start"]
            w_end = group[active_idx + 1]["start"] if active_idx + 1 < len(group) else g_end
            if w_end <= w_start:
                w_end = w_start + 0.05

            styled_parts = []
            for j, w in enumerate(group):
                txt = _strip_emojis(str(w["word"])).replace("{", "").replace("}", "")
                if not txt:
                    continue
                if j == active_idx:
                    styled_parts.append(r"{\c&H0000E6FF&}" + txt + r"{\c&H00FFFFFF&}")
                else:
                    styled_parts.append(txt)
            lines.append(
                f"Dialogue: 0,{_fmt_ass_time(w_start)},{_fmt_ass_time(w_end)},Default,,0,0,0,,{' '.join(styled_parts)}\n"
            )

    ass_path.write_text("".join(lines), encoding="utf-8")


def _build_weighted_word_timings(
    tokens: list[str],
    start_sec: float,
    dur_sec: float,
) -> list[dict[str, Any]]:
    """Distribute continuous caption tokens proportionally by syllable weight + punctuation pauses."""
    if not tokens:
        return []
    weights: list[float] = []
    for tok in tokens:
        clean = re.sub(r"[^\w\u0900-\u097F\u0C00-\u0C7F]", "", tok)
        base = max(2.0, float(len(clean)))
        if tok.endswith((".", "!", "?", "।")):
            base += 5.5
        elif tok.endswith((",", ";", ":")):
            base += 2.5
        weights.append(base)
    total_w = sum(weights) or 1.0
    words: list[dict[str, Any]] = []
    cursor = start_sec
    for tok, w in zip(tokens, weights):
        seg_dur = dur_sec * (w / total_w)
        words.append({
            "word": tok,
            "start": cursor,
            "end": cursor + seg_dur,
        })
        cursor += seg_dur
    return words


def _trim_silence_pcm(pcm: np.ndarray, sr: int = 24000, thresh: int = 240, pad_ms: int = 45) -> np.ndarray:
    """Trim leading and trailing dead-air silence while keeping a small natural breath pad."""
    if len(pcm) == 0:
        return pcm
    nz = np.flatnonzero(np.abs(pcm) > thresh)
    if len(nz) == 0:
        return pcm
    pad = int(sr * (pad_ms / 1000.0))
    lo = max(0, int(nz[0]) - pad)
    hi = min(len(pcm), int(nz[-1]) + pad)
    return pcm[lo:hi]


def _decode_audio_to_pcm24k(audio_path: Path, tmp_dir: Path, tag: str) -> np.ndarray:
    """Decode any audio file (mp3/wav) to 24kHz mono 16-bit PCM numpy array."""
    out_wav = tmp_dir / f"dec_{tag}.wav"
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", str(audio_path), "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        **no_window_kwargs(),
    )
    if proc.returncode != 0 or not out_wav.is_file():
        return np.zeros(0, dtype=np.int16)
    with wave.open(str(out_wav), "rb") as wf:
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)


def _fit_pcm_to_slot(
    pcm: np.ndarray,
    sr: int,
    max_slot_sec: float,
    tmp_dir: Path,
    tag: str,
    max_speedup: float = 1.15,
) -> tuple[np.ndarray, float]:
    """Trim dead air and gently nudge a beat (max 1.15x so cute slow voice stays natural) if it exceeds its scene slot."""
    trimmed = _trim_silence_pcm(pcm, sr=sr)
    if len(trimmed) == 0:
        return trimmed, 1.0
    seg_dur = len(trimmed) / float(sr)
    if seg_dur <= max_slot_sec or max_slot_sec <= 0.4:
        return trimmed, 1.0

    ratio = min(max_speedup, seg_dur / max_slot_sec)
    if ratio <= 1.02:
        return trimmed, 1.0

    in_wav = tmp_dir / f"fit_in_{tag}.wav"
    out_wav = tmp_dir / f"fit_out_{tag}.wav"
    _write_pcm_wav(trimmed.tobytes(), in_wav, rate=sr)
    proc = subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(in_wav),
            "-filter:a", f"atempo={ratio:.4f}",
            "-ar", str(sr), "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        **no_window_kwargs(),
    )
    if proc.returncode == 0 and out_wav.is_file():
        with wave.open(str(out_wav), "rb") as wf:
            fitted = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        if len(fitted) > 0:
            return fitted, ratio
    return trimmed, 1.0


def _git_short_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(_BACKEND_DIR.parent),
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
            **no_window_kwargs(),
        ).strip()
    except Exception:
        return "unknown"


def _align_voice_and_captions_to_beats(
    raw_voice_path: Path,
    narrated_beats: list[dict[str, Any]],
    video_dur: float,
    tmp_dir: Path,
    use_whisper_sync: bool = True,
) -> Optional[tuple[Path, list[dict[str, Any]], float, list[dict[str, Any]], str]]:
    """Slice single-pass cute TTS audio at natural breath pauses and lock each beat + its captions to its video scene."""
    if not narrated_beats:
        return None
    pcm = _decode_audio_to_pcm24k(raw_voice_path, tmp_dir, "single_pass")
    sr = 24000
    pcm = _trim_silence_pcm(pcm, sr=sr, thresh=240, pad_ms=50)
    if len(pcm) < int(sr * 0.6):
        return None

    # Character/syllable weights track spoken duration far more accurately than word count in Telugu/Hindi
    beat_weights = [
        max(4, len(re.sub(r"\s+", "", str(b.get("narration") or ""))))
        for b in narrated_beats
    ]
    total_w = float(sum(beat_weights)) or 1.0
    cuts: list[int] = [0]

    if len(narrated_beats) >= 2:
        whisper_cuts = None
        if use_whisper_sync:
            from app.services.lab_studio import _whisper_chapter_splits

            whisper_cuts = _whisper_chapter_splits(raw_voice_path, narrated_beats, len(pcm), sr)
        if whisper_cuts and len(whisper_cuts) == len(narrated_beats) + 1:
            cuts = whisper_cuts
            sync_method = "whisper"
        else:
            sync_method = "rms"
            win = max(1, int(sr * 0.07))
            hop = max(1, int(sr * 0.015))
            global_rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2))) + 1.0
            cum_w = 0.0
            for w in beat_weights[:-1]:
                cum_w += w
                est_idx = int((cum_w / total_w) * len(pcm))
                radius = int(sr * 2.8)
                search_lo = max(cuts[-1] + int(sr * 0.45), est_idx - radius)
                search_hi = min(len(pcm) - int(sr * 0.45), est_idx + radius)
                if search_hi <= search_lo + win:
                    cuts.append(max(cuts[-1] + 1, min(len(pcm) - 1, est_idx)))
                    continue
                best_pos = est_idx
                best_score = float("inf")
                for pos in range(search_lo, search_hi - win, hop):
                    seg = pcm[pos : pos + win].astype(np.float32)
                    local_rms = float(np.sqrt(np.mean(seg * seg))) / global_rms
                    dist_penalty = 0.18 * (abs((pos + win // 2) - est_idx) / float(radius))
                    score = local_rms + dist_penalty
                    if score < best_score:
                        best_score = score
                        best_pos = pos + (win // 2)
                cuts.append(best_pos)
            cuts.append(len(pcm))
    else:
        sync_method = "single"
        cuts.append(len(pcm))

    out_samples = int(math.ceil(video_dur * sr))
    canvas = np.zeros(out_samples, dtype=np.int16)
    aligned_words: list[dict[str, Any]] = []
    timeline_lines: list[dict[str, Any]] = []
    cursor_sample = int(0.18 * sr)
    total_beats = len(narrated_beats)

    for idx, beat in enumerate(narrated_beats):
        raw_seg = pcm[cuts[idx] : cuts[idx + 1]]
        if len(raw_seg) == 0:
            continue
        default_start = (idx / max(1, total_beats)) * video_dur
        default_end = ((idx + 1) / max(1, total_beats)) * video_dur
        b_start = float(beat.get("start_sec") if beat.get("start_sec") is not None else default_start)
        b_end = float(beat.get("end_sec") if beat.get("end_sec") is not None else default_end)
        if idx + 1 < total_beats:
            next_s = narrated_beats[idx + 1].get("start_sec")
            scene_limit = float(next_s) if next_s is not None else b_end
        else:
            scene_limit = video_dur - 0.15

        place_at = max(cursor_sample, int(max(0.18, b_start) * sr))
        if idx > 0:
            # Cap silent gap between beats to <= 0.48s so voice never waits awkwardly
            place_at = min(place_at, cursor_sample + int(0.48 * sr))
        if place_at >= out_samples - int(0.2 * sr):
            break

        avail_slot_sec = max(0.8, min(video_dur - 0.10, scene_limit) - (place_at / float(sr)) - 0.08)
        fitted_seg, speed_ratio = _fit_pcm_to_slot(raw_seg, sr, avail_slot_sec, tmp_dir, f"sp_{idx}", max_speedup=1.15)
        max_fit = out_samples - place_at
        if len(fitted_seg) > max_fit:
            fitted_seg = fitted_seg[:max_fit]
        if len(fitted_seg) == 0:
            continue

        canvas[place_at : place_at + len(fitted_seg)] = fitted_seg
        seg_start_s = place_at / float(sr)
        seg_dur_s = len(fitted_seg) / float(sr)
        timeline_lines.append({
            "beat": int(beat.get("beat") or (idx + 1)),
            "scene_start": round(b_start, 3),
            "scene_end": round(b_end, 3),
            "voice_start": round(seg_start_s, 3),
            "voice_end": round(seg_start_s + seg_dur_s, 3),
            "speed_ratio": round(float(speed_ratio), 3),
            "text": str(beat.get("narration") or "").strip(),
        })
        cap_tokens = str(beat.get("caption_text") or beat.get("narration") or "").strip().split()
        if cap_tokens:
            aligned_words.extend(_build_weighted_word_timings(cap_tokens, seg_start_s, max(0.25, seg_dur_s)))
        cursor_sample = place_at + len(fitted_seg) + int(0.10 * sr)

    aligned_wav = tmp_dir / "aligned_voice.wav"
    _write_pcm_wav(canvas.tobytes(), aligned_wav, rate=sr)
    eff_dur = min(video_dur, cursor_sample / float(sr))
    return aligned_wav, aligned_words, eff_dur, timeline_lines, sync_method


async def render_narrated_video(
    input_path: str,
    output_path: str,
    beats: list[dict[str, Any]],
    api_key: Optional[str] = None,
    language: NarratorLanguage = "english",
    caption_script: CaptionScriptMode = "native",
    voice_profile: VoiceProfile = "cute_female",
    tone: NarratorTone = "satire",
    voice_override: Optional[str] = None,
    include_captions: bool = True,
    duck_original_audio: float = 0.25,  # Keep 25% original ambient audio under voiceover (rain, cooking, footsteps)
    clean_2d_hook: bool = True,
    hook_headline: str = "",
    show_progress_bar: bool = True,
    include_subscribe_cta: bool = True,
    subscribe_text: str = "Subscribe for more",
    bgm_volume: float = 0.14,
    music_mood: str = "cozy_lofi",
    music_bpm: int = 84,
    thumbnail_timestamp: float = 1.5,
    prepend_hook_cover: bool = True,
    thumbnail_output_path: Optional[str] = None,
    rate: int = 5,
    pitch: int = 2,
    volume_db: float = 3.0,
    cuteness: int = 20,
    allow_edge_fallback: bool = True,
    use_whisper_sync: bool = True,
) -> dict[str, Any]:
    """Mute original audio completely, synthesize per-video mood music + cute continuous voice + Frame-0 hook thumbnail."""
    if not beats:
        raise ValueError("No narration chapters provided.")

    info = await asyncio.to_thread(probe_video_info, input_path)
    video_dur = max(1.0, info["duration"])

    narrated_beats = [b for b in beats if str(b.get("narration") or "").strip()]
    if not narrated_beats:
        raise ValueError("All story chapters have empty narration.")

    if hook_headline and _has_wrong_script(hook_headline, language):
        hook_headline = await asyncio.to_thread(
            _purify_mixed_text_sync, hook_headline, language, api_key or ""
        )

    full_spoken = " ".join(str(b["narration"]).strip() for b in narrated_beats)
    full_caption_tokens = " ".join(
        str(b.get("caption_text") or b["narration"]).strip() for b in narrated_beats
    ).split()

    # FAIL-SAFE (also covers edited/old beats from the editor): refuse BEFORE spending TTS quota
    spoken_words = len(full_spoken.split())
    est_voice_sec = spoken_words / max(0.5, WORDS_PER_SEC_BY_LANG.get(language, 1.35))
    if video_dur >= 20 and est_voice_sec < video_dur * 0.65:
        need_words = round((video_dur - 1.0) * WORDS_PER_SEC_BY_LANG.get(language, 1.35))
        raise ScriptTooShortError(
            f"This script has only {spoken_words} words (~{est_voice_sec:.0f}s of voice) for a {video_dur:.0f}s video — "
            f"the voice would stop early. About {need_words} words are needed. No voice quota was used. "
            f"Click 'Write Story Script' again (or clear the old beats) to generate a full-length script."
        )

    with tempfile.TemporaryDirectory(prefix="narrator_story_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        raw_voice_path = tmp_dir / "voice_raw.wav"

        # Generate a fresh non-repetitive BGM track matched to THIS video's mood, BPM & story seed
        try:
            bgm_path: Optional[Path] = await asyncio.to_thread(
                generate_dynamic_bgm,
                tmp_dir / "dynamic_bgm.mp3",
                music_mood,
                music_bpm,
                f"{Path(input_path).name}|{hook_headline}|{full_spoken[:80]}",
                28.0,
            )
        except Exception as exc:
            logger.warning("Dynamic mood BGM synth failed (%s); falling back to default pad.", exc)
            bgm_path = await asyncio.to_thread(_ensure_soft_bgm_track)

        # Generate high-CTR AI Hook Thumbnail & prepare Frame-0 built-in cover
        cover_path: Optional[Path] = None
        if prepend_hook_cover or thumbnail_output_path:
            cov_target = tmp_dir / "hook_cover.jpg"
            try:
                await generate_ai_thumbnail(
                    video_path=input_path,
                    output_path=str(cov_target),
                    hook_text=hook_headline or "WATCH TILL END",
                    timestamp_sec=thumbnail_timestamp,
                    clean_style=True,
                )
                if cov_target.is_file():
                    if thumbnail_output_path:
                        Path(thumbnail_output_path).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(cov_target, thumbnail_output_path)
                    if prepend_hook_cover:
                        cover_path = cov_target
            except Exception as exc:
                logger.warning("Built-in Frame-0 cover generation skipped: %s", exc)
        used_voice = ""
        tts_engine = "gemini_tts"
        tts_model_used = ""
        tts_key_label = ""
        all_words: list[dict[str, Any]] = []

        gemini_voice = (voice_override or GEMINI_TTS_VOICES[voice_profile]).strip()
        edge_voice, base_edge_rate, base_edge_pitch = EDGE_FALLBACK_VOICES[language][voice_profile]

        tone_desc = {
            "cute_female": "a very cute, warm, expressive, smiling young female storyteller voice",
            "warm_female": "a warm, soothing, natural female storyteller voice",
            "male": "a clear, cheerful, expressive male storyteller voice",
        }[voice_profile]

        # 1. Single continuous Gemini Expressive TTS pass (NO beat slicing, NO artificial gaps!)
        # Try gemini-2.5-flash-preview-tts across ALL active keys first (exact original cute Leda voice),
        # then fall back to newer Gemini TTS models before ever touching edge-tts.
        if get_gemini_keys(api_key) and len(full_spoken) <= 6500:
            from app.services.lab_studio import _build_leda_tts_prompt

            tts_prompt = _build_leda_tts_prompt(full_spoken, gemini_voice, language, cuteness, narrated_beats)
            pcm_bytes: Optional[bytes] = None
            for tts_model in _GEMINI_TTS_MODELS:
                try:
                    def _call_model_with_key(active_key: str, _m: str = tts_model) -> tuple[bytes, str]:
                        if is_model_exhausted_today(active_key, _m):
                            raise RuntimeError(f"{_m} already exhausted today on {get_key_slot_label(active_key)}")
                        client = genai.Client(
                            api_key=active_key.strip(),
                            http_options=types.HttpOptions(api_version="v1beta"),
                        )
                        try:
                            resp = client.models.generate_content(
                                model=_m,
                                contents=tts_prompt,
                                config=types.GenerateContentConfig(
                                    response_modalities=["AUDIO"],
                                    speech_config=types.SpeechConfig(
                                        voice_config=types.VoiceConfig(
                                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=gemini_voice)
                                        )
                                    ),
                                ),
                            )
                            data = resp.candidates[0].content.parts[0].inline_data.data
                            record_gemini_usage(active_key, _m, kind="tts")
                            return data, get_key_slot_label(active_key)
                        except Exception as inner_exc:
                            if "429" in str(inner_exc) or "RESOURCE_EXHAUSTED" in str(inner_exc).upper():
                                record_gemini_usage(active_key, _m, kind="tts", exhausted=True)
                            raise

                    pcm_bytes, tts_key_label = await asyncio.to_thread(
                        run_with_gemini_keys, _call_model_with_key, api_key
                    )
                    if pcm_bytes:
                        tts_model_used = tts_model
                        break
                except Exception as m_exc:
                    logger.warning("Gemini TTS model %s failed across keys (%s); trying next TTS model", tts_model, str(m_exc)[:140])
                    continue

            if pcm_bytes:
                await asyncio.to_thread(_write_pcm_wav, pcm_bytes, raw_voice_path, 24000)
                used_voice = f"{gemini_voice} ({tts_key_label} · {tts_model_used})"
            else:
                if not allow_edge_fallback:
                    raise RuntimeError(
                        "All configured Gemini API keys & TTS models are exhausted or failed. "
                        "Add another Gemini key in Settings or enable Edge TTS fallback."
                    )
                logger.warning("All Gemini TTS models/keys exhausted; falling back to cute edge-tts")
                tts_engine = "edge_tts"
        else:
            if not allow_edge_fallback:
                raise RuntimeError("Gemini TTS is disabled or script exceeded 6500 chars and Edge TTS fallback is off.")
            tts_engine = "edge_tts"

        # 2. Automatic fallback to continuous edge-tts ONLY if every Gemini TTS model & key is exhausted
        edge_events: list[dict[str, Any]] = []
        if tts_engine == "edge_tts":
            used_voice = f"{edge_voice} (Edge Cute Sync)"
            communicate = edge_tts.Communicate(
                full_spoken,
                edge_voice,
                rate=base_edge_rate,
                pitch=base_edge_pitch,
                boundary="WordBoundary",
            )
            audio_chunks = bytearray()
            async for chunk in communicate.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    audio_chunks.extend(chunk["data"])
                elif ctype == "WordBoundary":
                    start_s = float(chunk.get("offset", 0)) / 10_000_000.0
                    dur_s = max(0.05, float(chunk.get("duration", 1_000_000)) / 10_000_000.0)
                    w_txt = str(chunk.get("text") or "").strip()
                    if w_txt:
                        edge_events.append({"word": w_txt, "start": start_s, "end": start_s + dur_s})
            fallback_mp3 = tmp_dir / "edge_voice.mp3"
            fallback_mp3.write_bytes(bytes(audio_chunks))
            raw_voice_path = fallback_mp3

        # Apply Lab-matched cute vocal mastering chain (highpass, pitch/formant lift, warmth/air EQ, boost, limiter)
        if tts_engine == "gemini" and (rate != 0 or pitch != 0 or volume_db != 0.0 or cuteness != 0):
            from app.services.lab_studio import _build_atempo_chain

            fx_filters: list[str] = ["highpass=f=85"]
            eff_p = (pitch * 0.004) + (cuteness * 0.0020)
            p_mult = max(0.88, min(1.13, 1.0 + eff_p))
            s_mult = max(0.65, min(1.50, 1.0 + (rate / 100.0)))
            if abs(p_mult - 1.0) >= 0.004:
                fx_filters.append(f"asetrate=24000*{p_mult:.4f},aresample=24000")
                fx_filters.extend(_build_atempo_chain((1.0 / p_mult) * s_mult))
            elif abs(s_mult - 1.0) >= 0.005:
                fx_filters.extend(_build_atempo_chain(s_mult))
            if cuteness > 0:
                fx_filters.append(f"equalizer=f=230:t=q:w=1.2:g={min(2.2, 0.8 + cuteness * 0.035):.2f}")
                fx_filters.append("equalizer=f=2900:t=q:w=1.8:g=-1.2")
                fx_filters.append(f"treble=g={min(4.8, 1.0 + cuteness * 0.095):.2f}:f=6200")
            elif cuteness < 0:
                fx_filters.append(f"bass=g={min(3.5, abs(cuteness) * 0.15):.2f}:f=180")
            if volume_db != 0.0:
                fx_filters.append(f"volume={volume_db:+.1f}dB")
            fx_filters.append("alimiter=limit=0.95:attack=5:release=50")
            mastered_wav = tmp_dir / "mastered_voice.wav"
            m_proc = await asyncio.to_thread(
                subprocess.run,
                ["ffmpeg", "-y", "-i", str(raw_voice_path), "-af", ",".join(fx_filters), "-ar", "24000", "-ac", "1", str(mastered_wav)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, **no_window_kwargs(),
            )
            if m_proc.returncode == 0 and mastered_wav.is_file():
                raw_voice_path = mastered_wav

        # 3. Beat-locked Whisper/RMS voice + caption alignment (matches YouTube Lab)
        voice_dur = await asyncio.to_thread(_get_audio_duration, raw_voice_path)
        tempo = 1.0
        voice_start_pad = 0.20
        eff_dur = voice_dur

        aligned_res = None
        if not (
            edge_events
            and len(edge_events) >= max(3, int(len(full_caption_tokens) * 0.7))
            and caption_script == "native"
        ):
            aligned_res = await asyncio.to_thread(
                _align_voice_and_captions_to_beats,
                raw_voice_path,
                narrated_beats,
                video_dur,
                tmp_dir,
                use_whisper_sync,
            )

        timeline_lines: list[dict[str, Any]] = []
        sync_method = "continuous"
        if aligned_res is not None:
            raw_voice_path, all_words, eff_dur, timeline_lines, sync_method = aligned_res
            tempo = 1.0
            voice_start_pad = 0.0
        else:
            target_dur = max(1.0, video_dur - 0.8)
            if voice_dur > target_dur:
                tempo = max(1.0, min(1.08, voice_dur / target_dur))
            elif voice_dur < target_dur * 0.95:
                tempo = max(0.97, voice_dur / target_dur)
            eff_dur = voice_dur / tempo

            if (
                edge_events
                and len(edge_events) >= max(3, int(len(full_caption_tokens) * 0.7))
                and caption_script == "native"
            ):
                ev_count = len(edge_events)
                for idx, tok in enumerate(full_caption_tokens):
                    ev_i = min(ev_count - 1, round(idx * (ev_count - 1) / max(1, len(full_caption_tokens) - 1))) if len(full_caption_tokens) > 1 else 0
                    w_s = voice_start_pad + (edge_events[ev_i]["start"] / tempo)
                    w_e = voice_start_pad + (edge_events[ev_i]["end"] / tempo)
                    if idx + 1 < len(full_caption_tokens) and ev_count > ev_i + 1:
                        w_e = min(w_e, voice_start_pad + (edge_events[ev_i + 1]["start"] / tempo))
                    all_words.append({"word": tok, "start": w_s, "end": max(w_s + 0.05, w_e)})
            else:
                all_words = _build_weighted_word_timings(full_caption_tokens, voice_start_pad, eff_dur)

        def _mux() -> None:
            filter_parts: list[str] = []
            v_cur = "0:v"

            if (
                (include_captions and all_words)
                or (clean_2d_hook and hook_headline.strip())
                or include_subscribe_cta
            ):
                ass_path = tmp_dir / "captions.ass"
                _build_ass_subtitles(
                    words=all_words if include_captions else [],
                    ass_path=ass_path,
                    width=info["width"],
                    height=info["height"],
                    video_dur=video_dur,
                    language=language,
                    caption_script=caption_script,
                    hook_headline=hook_headline if clean_2d_hook else "",
                    include_subscribe_cta=include_subscribe_cta,
                    subscribe_text=subscribe_text,
                )
                ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")
                filter_parts.append(f"[{v_cur}]ass='{ass_escaped}'[v_ass]")
                v_cur = "v_ass"

            if clean_2d_hook and show_progress_bar:
                bar_h = max(4, round(info["height"] * 0.004))
                filter_parts.append(f"color=c=#FFE600:s={info['width']}x{bar_h}[pbar]")
                filter_parts.append(
                    f"[{v_cur}][pbar]overlay=x='-W+(W*t/{video_dur:.2f})':y=0:shortest=1[vout]"
                )
                v_cur = "vout"

            t_flt = f"atempo={tempo:.4f}," if abs(tempo - 1.0) > 0.005 else ""
            delay_ms = round(voice_start_pad * 1000)
            delay_flt = f"adelay={delay_ms}|{delay_ms}," if delay_ms > 0 else ""

            cmd = ["ffmpeg", "-y", "-i", input_path, "-i", str(raw_voice_path)]
            next_idx = 2

            # Mix voiceover + optional 25% original ambient audio + optional dynamic mood BGM
            filter_parts.append(
                f"[1:a]aformat=sample_rates=44100:channel_layouts=stereo,{t_flt}"
                f"{delay_flt}volume=1.45[vo]"
            )
            mix_labels = ["[vo]"]
            if info.get("has_audio") and duck_original_audio > 0.01:
                filter_parts.append(
                    f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo,volume={duck_original_audio:.2f}[orig]"
                )
                mix_labels.append("[orig]")
            if bgm_path and bgm_path.is_file():
                bgm_idx = next_idx
                next_idx += 1
                cmd.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
                fade_out_st = max(0.5, round(video_dur - 1.0, 2))
                bgm_vol = bgm_volume * (0.55 if "[orig]" in mix_labels else 1.0)
                filter_parts.append(
                    f"[{bgm_idx}:a]atrim=0:{video_dur:.2f},asetpts=PTS-STARTPTS,"
                    f"aformat=sample_rates=44100:channel_layouts=stereo,"
                    f"volume={bgm_vol:.2f},afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_st}:d=1.0[bgm]"
                )
                mix_labels.append("[bgm]")
            if len(mix_labels) > 1:
                filter_parts.append(
                    f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95:attack=5:release=50,loudnorm=I=-14:TP=-1:LRA=11[aout]"
                )
            else:
                filter_parts.append("[vo]alimiter=limit=0.95:attack=5:release=50,loudnorm=I=-14:TP=-1:LRA=11[aout]")

            # Overlay AI Hook Thumbnail cleanly on Frames 0..5 (0.00s -> 0.18s) as built-in cover!
            if cover_path and cover_path.is_file():
                cov_idx = next_idx
                next_idx += 1
                cmd.extend(["-loop", "1", "-t", "0.25", "-i", str(cover_path)])
                filter_parts.append(
                    f"[{cov_idx}:v]scale={info['width']}:{info['height']}:force_original_aspect_ratio=increase,"
                    f"crop={info['width']}:{info['height']}[cov_scaled]"
                )
                filter_parts.append(
                    f"[{v_cur}][cov_scaled]overlay=0:0:enable='between(t,0,0.18)'[v_covered]"
                )
                v_cur = "v_covered"

            video_map = f"[{v_cur}]" if v_cur != "0:v" else "0:v"

            cmd.extend([
                "-filter_complex", ";".join(filter_parts),
                "-map", video_map,
                "-map", "[aout]",
                "-c:v", "libx264" if video_map != "0:v" else "copy",
            ])
            if video_map != "0:v":
                cmd.extend(["-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p"])
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-t", f"{video_dur:.2f}", output_path])

            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, **no_window_kwargs())
            if proc.returncode != 0:
                raise RuntimeError(f"FFmpeg narrator mux failed: {proc.stderr[-700:]}")

        await asyncio.to_thread(_mux)

    timeline_payload = {
        "tts_engine": tts_engine,
        "tts_model": tts_model_used,
        "voice": used_voice,
        "language": language,
        "caption_script": caption_script,
        "wps": WORDS_PER_SEC_BY_LANG.get(language, 1.35),
        "prompt_version": "narrator_v1",
        "git_commit": _git_short_commit(),
        "sync_method": sync_method,
        "video_duration_sec": round(video_dur, 3),
        "voice_duration_sec": round(eff_dur, 3),
        "lines": timeline_lines,
        "beats": narrated_beats,
    }
    timeline_path = Path(output_path).parent / "timeline.json"
    with suppress(OSError):
        timeline_path.write_text(json.dumps(timeline_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "voice": used_voice,
        "tts_engine": tts_engine,
        "tts_model": tts_model_used,
        "api_key_label": tts_key_label,
        "voice_profile": voice_profile,
        "language": language,
        "caption_script": caption_script,
        "beats_count": len(narrated_beats),
        "character_speech_scenes": 0,
        "music_mood": music_mood,
        "music_bpm": music_bpm,
        "has_hook_cover_frame": bool(cover_path),
        "bgm_track": bgm_path.name if bgm_path else None,
        "voice_duration_sec": round(eff_dur, 2),
        "video_duration_sec": round(video_dur, 2),
        "timeline_path": str(timeline_path),
        "sync_method": sync_method,
    }

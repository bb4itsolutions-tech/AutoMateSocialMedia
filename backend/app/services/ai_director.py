import asyncio
import json
import logging
from pathlib import Path
import re
import shutil
import subprocess

from app.services.win_subprocess import no_window_kwargs
from typing import Any, Literal, Optional

import cv2
import numpy as np
from google import genai
from google.genai import types

from app.services.gemini_pool import get_gemini_keys, run_with_gemini_keys
from app.services.hook_formulas import format_hook_prompt_guide, humanize_text

logger = logging.getLogger(__name__)

VibeType = Literal["auto", "ai_girl", "cinematic", "hype", "retro", "minimal"]

_GEMINI_MODELS = ("gemini-3-flash-preview", "gemini-flash-latest", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

_VALID_EFFECTS = {
    "zoom_in",
    "zoom_out",
    "punch_in",
    "shake",
    "scribble_outline",
    "subject_glow",
    "clone_echo",
    "clone_slide",
    "split_swap",
    "scatter_brain",
    "rgb_split",
    "dither",
    "bloom",
    "crt",
    "doodle",
}

_VALID_GRADES = {"teal_orange", "moody_film", "vibrant_pop", "warm_golden", "none"}
_VALID_DOODLES = {"heart", "sparkles", "arrow", "crown", "lightning", "circle"}


def _probe_duration(video_path: str) -> float:
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return 15.0
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    cap.release()
    if fps <= 0 or frames <= 0:
        return 15.0
    return round(float(frames / fps), 2)


def _detect_audio_peaks(video_path: str, duration: float, max_peaks: int = 5) -> list[float]:
    """Extract lightweight 8kHz mono PCM via FFmpeg and return top energy peak timestamps (seconds)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not Path(video_path).is_file():
        return []
    cmd = [
        ffmpeg_bin, "-v", "error", "-i", video_path,
        "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=12,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or len(proc.stdout) < 4000:
            return []
        pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32)
        win = 2000  # 0.25s windows
        n_wins = len(pcm) // win
        if n_wins < 4:
            return []
        rms = np.sqrt(np.mean(pcm[: n_wins * win].reshape(n_wins, win) ** 2, axis=1))
        # Onset flux (sudden jump in energy = beat drop / accent)
        diff = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
        score = 0.45 * (rms / (float(rms.max()) + 1e-6)) + 0.55 * (diff / (float(diff.max()) + 1e-6))
        order = np.argsort(score)[::-1]
        peaks: list[float] = []
        for idx in order:
            t = round(float(idx) * 0.25, 2)
            if t < 0.25 or t > max(0.5, duration - 0.8):
                continue
            if all(abs(t - p) >= 1.6 for p in peaks):
                peaks.append(t)
            if len(peaks) >= max_peaks:
                break
        return sorted(peaks)
    except Exception:
        return []


_CLEAN_DEFAULT_EFFECTS = {"zoom_in", "zoom_out", "bloom"}
_HYPE_DEFAULT_EFFECTS = {"zoom_in", "zoom_out", "punch_in", "bloom"}


def _fallback_edl(
    duration: float,
    vibe: VibeType,
    ig_caption: str,
    enabled_effects: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Build a clean, distortion-free Edit Decision List when Gemini is unavailable."""
    effective_vibe = "ai_girl" if vibe == "auto" else vibe
    grade_by_vibe = {
        "ai_girl": "warm_golden",
        "cinematic": "teal_orange",
        "hype": "vibrant_pop",
        "retro": "moody_film",
        "minimal": "none",
    }

    first_line = (ig_caption or "").strip().splitlines()[0] if ig_caption else ""
    hook_text = (first_line[:40] if first_line else "Watch till the end").strip()

    d = max(duration, 3.0)
    segments: list[dict[str, Any]] = []

    if effective_vibe == "retro":
        segments.extend([
            {"start": 0.0, "end": min(1.8, d), "effect": "rgb_split", "intensity": 0.65},
            {"start": 0.0, "end": min(2.5, d), "effect": "zoom_in", "intensity": 0.45},
            {"start": min(2.2, d * 0.3), "end": min(4.5, d * 0.65), "effect": "dither", "intensity": 0.6},
            {"start": min(3.0, d * 0.4), "end": min(6.5, d * 0.85), "effect": "scribble_outline", "intensity": 0.75, "color": "#FFFFFF"},
        ])
    elif effective_vibe == "hype":
        segments.extend([
            {"start": 0.0, "end": min(1.5, d), "effect": "punch_in", "intensity": 0.75},
            {"start": 0.0, "end": min(d * 0.45, d), "effect": "zoom_in", "intensity": 0.45},
            {"start": 0.0, "end": d, "effect": "bloom", "intensity": 0.25},
            {"start": min(d * 0.55, d), "end": d, "effect": "zoom_out", "intensity": 0.42},
        ])
    elif effective_vibe == "minimal":
        segments.extend([
            {"start": 0.0, "end": min(d * 0.45, 4.0), "effect": "zoom_in", "intensity": 0.25},
            {"start": min(d * 0.58, max(1.5, d - 3.2)), "end": d, "effect": "zoom_out", "intensity": 0.25},
        ])
    elif effective_vibe == "cinematic":
        segments.extend([
            {"start": 0.0, "end": min(d * 0.45, 4.2), "effect": "zoom_in", "intensity": 0.40},
            {"start": 0.0, "end": d, "effect": "bloom", "intensity": 0.25},
            {"start": min(d * 0.56, max(1.8, d - 3.5)), "end": d, "effect": "zoom_out", "intensity": 0.36},
        ])
    else:  # ai_girl / auto: crystal-clear, face-safe Ken Burns + soft warm bloom
        segments.extend([
            {"start": 0.0, "end": min(d * 0.45, 4.0), "effect": "zoom_in", "intensity": 0.32},
            {"start": 0.0, "end": d, "effect": "bloom", "intensity": 0.24},
            {"start": min(d * 0.58, max(1.8, d - 3.2)), "end": d, "effect": "zoom_out", "intensity": 0.30},
        ])

    if enabled_effects is not None:
        allowed = set(enabled_effects)
        segments = [s for s in segments if s["effect"] in allowed]

    return {
        "vibe": effective_vibe,
        "color_grade": grade_by_vibe.get(effective_vibe, "warm_golden"),
        "hook_text": hook_text,
        "thumbnail_timestamp": round(min(d * 0.35, max(0.5, d - 0.5)), 2),
        "duration": d,
        "segments": segments,
    }


def _sanitize_edl(raw: dict[str, Any], duration: float, fallback: dict[str, Any]) -> dict[str, Any]:
    vibe = str(raw.get("vibe", fallback["vibe"])).lower()
    if vibe not in {"ai_girl", "cinematic", "hype", "retro", "minimal"}:
        vibe = fallback["vibe"]

    grade = str(raw.get("color_grade", fallback["color_grade"])).lower()
    if grade not in _VALID_GRADES:
        grade = fallback["color_grade"]

    hook_text = humanize_text(str(raw.get("hook_text", fallback["hook_text"])).strip())[:60] or fallback["hook_text"]

    try:
        thumb_ts = float(raw.get("thumbnail_timestamp", fallback["thumbnail_timestamp"]))
        thumb_ts = max(0.2, min(thumb_ts, max(0.3, duration - 0.2)))
    except (TypeError, ValueError):
        thumb_ts = fallback["thumbnail_timestamp"]

    clean_segments: list[dict[str, Any]] = []
    for seg in raw.get("segments", []) or []:
        if not isinstance(seg, dict):
            continue
        effect = str(seg.get("effect", "")).lower().strip()
        if effect not in _VALID_EFFECTS:
            continue
        try:
            start = max(0.0, float(seg.get("start", 0.0)))
            end = min(duration, float(seg.get("end", duration)))
        except (TypeError, ValueError):
            continue
        if end <= start + 0.15:
            continue

        entry: dict[str, Any] = {
            "start": round(start, 2),
            "end": round(end, 2),
            "effect": effect,
            "intensity": max(0.2, min(1.0, float(seg.get("intensity", 0.75)))),
        }
        if seg.get("color"):
            entry["color"] = str(seg["color"])
        if effect == "doodle":
            d_type = str(seg.get("doodle_type", "sparkles")).lower()
            entry["doodle_type"] = d_type if d_type in _VALID_DOODLES else "sparkles"
            entry["x"] = max(0.12, min(0.88, float(seg.get("x", 0.78))))
            entry["y"] = max(0.12, min(0.85, float(seg.get("y", 0.28))))
            entry.setdefault("color", "#FF2E93")
        clean_segments.append(entry)

    return {
        "vibe": vibe,
        "color_grade": grade,
        "hook_text": hook_text,
        "thumbnail_timestamp": round(thumb_ts, 2),
        "duration": duration,
        "segments": clean_segments or fallback["segments"],
    }


def _critic_refine_edl(
    edl: dict[str, Any],
    duration: float,
    peaks: list[float],
    allowed_effects: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Critic pass: guarantee smooth opening framing, clean peak pacing for hype, and clean hook text."""
    effective_vibe = str(edl.get("vibe") or "ai_girl").lower()
    default_pool = _HYPE_DEFAULT_EFFECTS if effective_vibe == "hype" else _CLEAN_DEFAULT_EFFECTS
    allowed = set(allowed_effects) if allowed_effects is not None else default_pool
    segs: list[dict[str, Any]] = list(edl.get("segments") or [])

    # 1. Ensure subtle, clean camera opening in the first 2.0 seconds (never force distortion FX)
    has_opening = any(float(s.get("start", 99)) <= 1.2 for s in segs)
    if not has_opening:
        opening_candidates = ("punch_in", "zoom_in") if effective_vibe == "hype" else ("zoom_in", "bloom")
        for cand in opening_candidates:
            if cand in allowed:
                segs.insert(0, {
                    "start": 0.0,
                    "end": round(min(2.6, max(1.0, duration * 0.35)), 2),
                    "effect": cand,
                    "intensity": 0.65 if cand == "punch_in" else 0.35,
                })
                break

    # 2. Only add beat punch-ins when vibe is explicitly 'hype' and punch_in is allowed
    if peaks and effective_vibe == "hype" and "punch_in" in allowed:
        main_peak = peaks[0]
        peak_end = round(min(duration, main_peak + 1.2), 2)
        if peak_end > main_peak + 0.3:
            has_peak_fx = any(
                abs(float(s.get("start", -9)) - main_peak) <= 0.6
                for s in segs
            )
            if not has_peak_fx:
                segs.append({
                    "start": round(max(0.0, main_peak - 0.12), 2),
                    "end": peak_end,
                    "effect": "punch_in",
                    "intensity": 0.55,
                })

    # 3. Clean generic/episode hook text
    hook = str(edl.get("hook_text") or "").strip()
    if not hook or re.match(r"^(?:part|ep|episode)\s*\d+$", hook, re.IGNORECASE):
        edl["hook_text"] = "Wait till the end"

    segs.sort(key=lambda s: float(s.get("start", 0.0)))
    edl["segments"] = segs
    return edl


async def generate_edit_plan(
    video_path: str,
    ig_caption: str = "",
    vibe: VibeType = "auto",
    api_key: Optional[str] = None,
    enabled_effects: Optional[list[str]] = None,
    learning_context: str = "",
) -> dict[str, Any]:
    """Use Gemini multimodal + audio-beat peaks + critic pass to direct a clean Edit Decision List."""
    duration = _probe_duration(video_path)
    peaks = await asyncio.to_thread(_detect_audio_peaks, video_path, duration)

    if enabled_effects is not None:
        allowed_list = sorted(set(enabled_effects) & _VALID_EFFECTS)
    elif vibe == "hype":
        allowed_list = sorted(_HYPE_DEFAULT_EFFECTS)
    elif vibe == "retro":
        allowed_list = ["crt", "dither", "rgb_split", "zoom_in", "zoom_out"]
    else:
        allowed_list = sorted(_CLEAN_DEFAULT_EFFECTS)

    fallback = _critic_refine_edl(
        _fallback_edl(duration, vibe, ig_caption, allowed_list),
        duration,
        peaks,
        allowed_list,
    )

    if not get_gemini_keys(api_key):
        logger.info("Gemini API disabled or no keys configured; using clean fallback EDL")
        return fallback

    if not allowed_list:
        return fallback

    vibe_hint = (
        "Choose a clean, aesthetic vibe ('ai_girl', 'cinematic', or 'minimal') matching the clip mood."
        if vibe == "auto"
        else f"Target vibe: '{vibe}'."
    )

    hook_guide = format_hook_prompt_guide()
    memory_block = f"\n{learning_context}\n" if learning_context.strip() else ""
    beat_hint = (
        f"Detected audio rhythm timestamps (optional subtle emphasis points): {peaks}\n"
        if peaks
        else ""
    )

    prompt = (
        "You are an expert vertical video editor for clean, crystal-clear YouTube Shorts & Instagram Reels. "
        f"Watch this video (duration: {duration:.2f}s) and design a tasteful, distortion-free Edit Decision List (EDL).\n\n"
        f"{hook_guide}\n"
        f"{memory_block}\n"
        f"{vibe_hint}\n"
        f"{beat_hint}"
        f"Instagram caption context: {ig_caption or '(none)'}\n"
        f"Allowed effects (use ONLY effects from this list): {', '.join(allowed_list)}\n\n"
        "Quality rules (CRITICAL):\n"
        "- Preserve natural beauty, cute subjects, faces, skin tones, and crisp clarity.\n"
        "- Prefer gentle camera motion (zoom_in / zoom_out at intensity 0.25-0.45) and soft bloom (intensity 0.2-0.35).\n"
        "- NEVER use heavy, glitchy, or cutout effects unless explicitly listed in Allowed effects AND justified.\n\n"
        "Return ONLY valid JSON with:\n"
        '- "vibe": one of ["ai_girl", "cinematic", "hype", "retro", "minimal"]\n'
        '- "color_grade": one of ["warm_golden", "teal_orange", "moody_film", "vibrant_pop", "none"]\n'
        '- "hook_text": engaging 3-6 word hook (under 36 chars) for metadata/thumbnail — NEVER copy "Part 1/2/3/4"\n'
        f'- "thumbnail_timestamp": float in seconds (0.3 to {max(0.5, duration - 0.3):.2f}) for the sharpest expressive frame\n'
        '- "segments": array of 2 to 5 smooth timed effects:\n'
        '  each segment: {"start": float, "end": float, "effect": string, "intensity": 0.25..0.8}\n'
    )

    def _call_gemini_with_key(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        vp = Path(video_path)
        contents: Any = prompt
        if vp.is_file() and vp.stat().st_size <= 20 * 1024 * 1024:
            contents = [
                types.Part.from_bytes(data=vp.read_bytes(), mime_type="video/mp4"),
                prompt,
            ]

        last_exc: Optional[Exception] = None
        for model_name in _GEMINI_MODELS:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
                raw_text = (resp.text or "").strip()
                if raw_text.startswith("```"):
                    raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
                    raw_text = re.sub(r"\s*```$", "", raw_text)
                parsed = json.loads(raw_text)
                edl = _sanitize_edl(parsed, duration, fallback)
                allowed = set(allowed_list)
                edl["segments"] = [s for s in edl["segments"] if s["effect"] in allowed]
                return _critic_refine_edl(edl, duration, peaks, allowed_list)
            except Exception as exc:
                last_exc = exc
                logger.warning("AI Director %s failed: %s", model_name, exc)

        raise RuntimeError(f"AI Director failed: {last_exc}")

    try:
        return await asyncio.to_thread(run_with_gemini_keys, _call_gemini_with_key, api_key)
    except Exception as exc:
        logger.warning("Falling back to clean EDL: %s", exc)
        return fallback

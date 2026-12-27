import asyncio
import json
import logging
from pathlib import Path
import re

from app.services.beat_sync import plan_accents, song_beats
from typing import Any, Literal, Optional

import cv2
from google import genai
from google.genai import types

from app.services.gemini_pool import get_gemini_keys, run_with_gemini_keys
from app.services.hook_formulas import format_hook_prompt_guide, humanize_text

logger = logging.getLogger(__name__)

VibeType = Literal["auto", "ai_girl", "cinematic", "hype", "retro", "minimal"]

_GEMINI_MODELS = ("gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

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
    "text_behind",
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
    first_line = re.sub(r"#\S+", "", first_line).strip()
    if not first_line or re.search(r"[\u0900-\u0D7F]", first_line):
        first_line = ""
    hook_text = (first_line[:40] if first_line else "Watch till the end").strip()

    d = max(duration, 3.0)
    segments: list[dict[str, Any]] = []

    if effective_vibe == "retro":
        segments.extend([
            {"start": 0.0, "end": min(1.8, d), "effect": "rgb_split", "intensity": 0.65},
            {"start": 0.0, "end": min(2.5, d), "effect": "zoom_in", "intensity": 0.45},
            {"start": min(2.2, d * 0.3), "end": min(4.5, d * 0.65), "effect": "dither", "intensity": 0.6},
            {"start": min(3.0, d * 0.4), "end": min(5.5, d * 0.80), "effect": "bloom", "intensity": 0.35},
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


def _sanitize_edl(raw: Any, duration: float, fallback: dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, list):
        raw = raw[0] if (raw and isinstance(raw[0], dict) and "segments" in raw[0]) else {
            "segments": [x for x in raw if isinstance(x, dict)]
        }
    if not isinstance(raw, dict):
        raw = {}
    vibe = str(raw.get("vibe", fallback["vibe"])).lower()
    if vibe not in {"ai_girl", "cinematic", "hype", "retro", "minimal"}:
        vibe = fallback["vibe"]

    grade = str(raw.get("color_grade", fallback["color_grade"])).lower()
    if grade not in _VALID_GRADES:
        grade = fallback["color_grade"]

    hook_text = humanize_text(str(raw.get("hook_text", fallback["hook_text"])).strip())[:60] or fallback["hook_text"]
    if re.search(r"[\u0900-\u0D7F]", hook_text):
        hook_text = fallback["hook_text"]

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
        if effect == "scribble_outline":
            # Keep outline minimal (0.55s accent pop instead of running across the whole video)
            end = min(end, start + 0.55)
        if end <= start + 0.08:
            continue

        inten = max(0.2, min(1.0, float(seg.get("intensity", 0.75))))
        if effect == "scribble_outline":
            inten = min(0.50, inten)

        entry: dict[str, Any] = {
            "start": round(start, 2),
            "end": round(end, 2),
            "effect": effect,
            "intensity": inten,
        }
        if seg.get("color"):
            entry["color"] = str(seg["color"])
        if effect == "text_behind":
            raw_txt = re.sub(r"[^A-Za-z0-9\s]", "", str(seg.get("text") or "")).strip().upper()
            words = [w for w in raw_txt.split() if w]
            entry["text"] = " ".join(words[:2])[:14] or "VIBE"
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

    # 3. Clean generic/episode hook text (never force giant text_behind or scribble_outline clutter)
    hook = str(edl.get("hook_text") or "").strip()
    if not hook or re.match(r"^(?:part|ep|episode)\s*\d+$", hook, re.IGNORECASE):
        edl["hook_text"] = "Effortless grace"

    segs.sort(key=lambda s: float(s.get("start", 0.0)))
    edl["segments"] = segs
    return edl


def _apply_ig_signature_plan(
    edl: dict[str, Any],
    ig_analysis: Optional[dict[str, Any]],
    ig_edit_style: Optional[str],
    ig_caption: str,
    gemini_choice: Optional[str] = None,
    gemini_badge_text: Optional[str] = None,
    video_path: str = "",
    gemini_depth_words: Optional[list[dict[str, Any]]] = None,
    gemini_video_style: Optional[str] = None,
    gemini_reason: Optional[str] = None,
    ignore_history: bool = False,
) -> dict[str, Any]:
    """Attach video-and-vibe matched IG signature technique and keep layers clean."""
    if not ig_edit_style or not ig_analysis:
        return edl
    from app.services.ig_techniques import select_ig_technique

    plan = select_ig_technique(
        analysis=ig_analysis,
        preferred_style=ig_edit_style,
        hook_text=str(edl.get("hook_text") or ""),
        ig_caption=ig_caption,
        gemini_choice=gemini_choice,
        gemini_badge_text=gemini_badge_text,
        video_path=video_path,
        gemini_depth_words=gemini_depth_words,
        gemini_video_style=gemini_video_style,
        gemini_reason=gemini_reason,
        ignore_history=ignore_history,
    )
    edl["ig_technique"] = plan["technique"]
    edl["ig_technique_reason"] = plan["reason"]
    edl["ig_palette"] = plan.get("palette")
    edl["ig_badge_text"] = plan.get("badge_text", "")
    edl["freeze_inserts"] = plan.get("freeze_inserts") or []
    edl["depth_lyrics"] = plan.get("depth_lyrics")
    edl["suppress_hook_banner"] = bool(plan.get("suppress_hook_banner", False))
    edl["adds_duration_sec"] = float(plan.get("adds_duration_sec") or 0.0)
    edl["ig_analysis"] = {
        "primary_framing": ig_analysis.get("primary_framing"),
        "has_clean_solo": ig_analysis.get("has_clean_solo"),
        "fits_depth_tunnel": ig_analysis.get("fits_depth_tunnel"),
        "is_split_screen": ig_analysis.get("is_split_screen"),
        "shot_count": ig_analysis.get("shot_count"),
        "motion_pace": ig_analysis.get("motion_pace"),
        "best_freeze": ig_analysis.get("best_freeze"),
        "depth_profile": ig_analysis.get("depth_profile"),
    }
    # Always strip legacy giant text_behind / scribble_outline clutter from IG auto-edits
    edl["segments"] = [
        s for s in (edl.get("segments") or [])
        if s.get("effect") not in {"scribble_outline", "text_behind"}
    ]
    return edl


async def generate_edit_plan(
    video_path: str,
    ig_caption: str = "",
    vibe: VibeType = "auto",
    api_key: Optional[str] = None,
    enabled_effects: Optional[list[str]] = None,
    learning_context: str = "",
    ig_edit_style: Optional[str] = None,
    is_preview: bool = False,
) -> dict[str, Any]:
    """Use Gemini multimodal + CV video analysis + audio-beat peaks + critic pass to direct a clean EDL."""
    from app.services.ig_techniques.motion_plan import PREVIEW_STYLES, analyze_motion, design_plan

    if ig_edit_style in PREVIEW_STYLES:
        analysis = await asyncio.to_thread(analyze_motion, video_path)
        if ig_edit_style == "auto_director":
            from app.services.ig_techniques.creative_director import direct
            from app.services.ig_techniques.scene_review import review
            await asyncio.to_thread(review, video_path, analysis, is_preview=is_preview)
            return await asyncio.to_thread(direct, analysis)
        return design_plan(analysis, ig_edit_style)

    duration = _probe_duration(video_path)
    beats = await asyncio.to_thread(song_beats, video_path)
    peaks = [t for t, _ in beats if t < duration]
    if not ig_edit_style:
        peaks = sorted(t for t, _ in sorted(beats, key=lambda pair: -pair[1])[:5])

    ig_analysis: Optional[dict[str, Any]] = None
    if ig_edit_style:
        try:
            from app.services.ig_techniques import analyze_ig_video, get_recent_ig_techniques

            recent = get_recent_ig_techniques(limit=6)
            recent_palettes = [str(r.get("palette")) for r in recent if r.get("palette")]
            ig_analysis = await asyncio.to_thread(analyze_ig_video, video_path, peaks, recent_palettes)
        except Exception as exc:
            logger.warning("IG CV video analysis failed (falling back cleanly): %s", exc)
            ig_analysis = None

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
    fallback = _apply_ig_signature_plan(
        fallback,
        ig_analysis,
        ig_edit_style,
        ig_caption,
        video_path=video_path,
        ignore_history=is_preview,
    )

    if ig_edit_style:
        fallback["minimal_edit"] = ig_edit_style == "clean_minimal"
        fallback["suppress_hook_banner"] = True  # Do not burn raw Instagram captions into a fallback.
        plan_accents(fallback, ig_analysis or {}, duration, beats)

    if not get_gemini_keys(api_key):
        logger.info("Gemini API disabled or no keys configured; using clean fallback EDL")
        return fallback

    if ig_edit_style and Path(video_path).stat().st_size > 20 * 1024 * 1024:
        return fallback  # Never invent visual moments from caption-only input.

    if not allowed_list:
        return fallback

    vibe_hint = (
        "Choose a clean, aesthetic vibe ('ai_girl', 'cinematic', or 'minimal') matching the clip mood."
        if vibe == "auto"
        else f"Target vibe: '{vibe}'."
    )

    # For aesthetic IG Reels, avoid forcing business/talking-head clickbait formulas ("If you X, watch this")
    hook_guide = (
        "Keep hook_text natural, short (3-5 words), and aesthetic — directly describing the scene/mood "
        "(e.g. 'Golden hour stroll', 'Royal saree elegance', 'Sunset ocean run'). "
        "NEVER use generic clickbait like 'If you lack motivation, watch this' or 'Nobody tells you'."
        if ig_edit_style
        else format_hook_prompt_guide()
    )
    memory_block = f"\n{learning_context}\n" if learning_context.strip() else ""
    beat_hint = (
        f"Detected audio rhythm timestamps (optional subtle emphasis points): {peaks[:100]}\n"
        if peaks
        else ""
    )
    ig_tech_hint = ""
    if ig_edit_style and ig_analysis:
        bf = ig_analysis.get("best_freeze")
        dp = ig_analysis.get("depth_profile") or {}
        ig_tech_hint = (
            f"CV Video Analysis: framing={ig_analysis.get('primary_framing')}, "
            f"has_clean_solo={ig_analysis.get('has_clean_solo')}, "
            f"fits_depth_tunnel={ig_analysis.get('fits_depth_tunnel')} "
            f"(open_sky={dp.get('upper_open', 0):.0%}, clutter={dp.get('upper_edge', 0):.3f}), "
            f"shots={ig_analysis.get('shot_count')}, motion={ig_analysis.get('motion_pace')}"
            + (f", sharpest_solo_pose={bf['ts']}s" if bf else "")
            + "\n"
            "FIRST classify this video's true visual & audio style, then choose the ONE editing style that genuinely matches THIS video's vibe:\n"
            '- "video_style": one of ["fashion_pose", "scenic_moody", "portrait_closeup", "high_energy_action", "candid_lifestyle"]\n'
            '- "ig_technique": pick strictly based on THIS video and its vibe:\n'
            '    * "scrapbook_freeze" -> ONLY for stylish fashion/outfit showcases, saree/dress twirls, or deliberate solo lookbook poses (requires has_clean_solo=True). Do NOT pick for scenic travel, emotional horizon clips, workouts, or closeups.\n'
            '    * "depth_lyrics_tunnel" -> ONLY for calm, moody, poetic, scenic, beach, road, sunset, or open-horizon clips where floating 3D glowing words enhance the emotion (requires fits_depth_tunnel=True). Do NOT pick for upbeat fashion lookbooks, cluttered rooms, or workouts.\n'
            '    * "clean_cinematic" -> for closeups, portraits, gym/high-energy action, candid/group moments, cluttered rooms, or any clip that looks best clean without heavy graphic overlays.\n'
            '- "technique_reason": 1 short plain-English sentence explaining WHY this video\'s scene & vibe fits that edit.\n'
            '- "badge_text": short 2-word uppercase English aesthetic label (only used if scrapbook_freeze, e.g. "GOLDEN HOUR", "SAREE VIBE", under 18 chars).\n'
        )
        if ig_analysis.get("fits_depth_tunnel"):
            ig_tech_hint += (
                '- Because this clip has clean open sky/horizon space, also include "depth_words": '
                'an array of 6 to 10 objects {"word": "<single lowercase word>", "at": <float seconds>} '
                'extracted from the ACTUAL sung/spoken lyrics in the audio (English or clean Romanized Hindi/Telugu) '
                'with timestamps matching when each word is heard — OR, if the audio is purely instrumental with no clear lyrics, '
                'a calm 7-word lowercase poetic English phrase matching the scene spaced evenly across the video.\n'
            )

    timing_request = (
        '- "moments": up to 6 clear visual events in source time, e.g. '
        '[{"at":1.24,"action":"step"}]. Actions: step, turn, smile, glance, pose, rep, sit, stand. '
        'Use the instant of foot contact, eye contact, expression change or completed motion. '
        'If unsure, return []. The renderer times visual accents to the original music.\n'
        if ig_edit_style else
        '- "segments": array of 2 to 5 smooth timed effects:\n'
        '  each segment: {"start": float, "end": float, "effect": string, "intensity": 0.25..0.8}\n'
    )
    prompt = (
        "You are an expert vertical video editor for clean, crystal-clear YouTube Shorts & Instagram Reels. "
        f"Watch this video (duration: {duration:.2f}s) and design a tasteful, distortion-free Edit Decision List (EDL).\n\n"
        f"{hook_guide}\n"
        f"{memory_block}\n"
        f"{vibe_hint}\n"
        f"{beat_hint}"
        f"{ig_tech_hint}"
        f"Instagram caption context: {ig_caption or '(none)'}\n"
        f"Allowed effects (use ONLY effects from this list): {', '.join(allowed_list)}\n\n"
        "Quality rules (CRITICAL):\n"
        "- Preserve natural beauty, cute subjects, faces, skin tones, and crisp clarity.\n"
        "- Prefer gentle camera motion (zoom_in / zoom_out at intensity 0.25-0.45) and soft bloom (intensity 0.2-0.35).\n"
        "- NEVER use heavy, glitchy, or cutout effects unless explicitly listed in Allowed effects AND justified.\n\n"
        "Return ONLY valid JSON with:\n"
        '- "vibe": one of ["ai_girl", "cinematic", "hype", "retro", "minimal"]\n'
        '- "color_grade": one of ["warm_golden", "teal_orange", "moody_film", "vibrant_pop", "none"]\n'
        '- "hook_text": engaging 3-6 word hook STRICTLY in English (under 36 chars, NO Telugu/Hindi script, NEVER copy "Part 1/2/3/4")\n'
        '- "badge_text": short 2-word uppercase English aesthetic label for the video scene/outfit (e.g. "SAREE VIBE", "GOLDEN HOUR")\n'
        f'- "thumbnail_timestamp": float in seconds (0.3 to {max(0.5, duration - 0.3):.2f}) for the sharpest expressive frame\n'
        f"{timing_request}"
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
                edl = _critic_refine_edl(edl, duration, peaks, allowed_list)
                gemini_badge = parsed.get("badge_text") if isinstance(parsed, dict) else None
                gemini_tech = parsed.get("ig_technique") if isinstance(parsed, dict) else None
                gemini_dw = parsed.get("depth_words") if isinstance(parsed, dict) else None
                gemini_vstyle = parsed.get("video_style") if isinstance(parsed, dict) else None
                gemini_treason = parsed.get("technique_reason") if isinstance(parsed, dict) else None
                edl = _apply_ig_signature_plan(
                    edl,
                    ig_analysis,
                    ig_edit_style,
                    ig_caption,
                    gemini_choice=str(gemini_tech) if gemini_tech else None,
                    gemini_badge_text=str(gemini_badge) if gemini_badge else None,
                    video_path=video_path,
                    gemini_depth_words=gemini_dw if isinstance(gemini_dw, list) else None,
                    gemini_video_style=str(gemini_vstyle) if gemini_vstyle else None,
                    gemini_reason=str(gemini_treason) if gemini_treason else None,
                    ignore_history=is_preview,
                )
                if ig_edit_style:
                    edl["minimal_edit"] = ig_edit_style == "clean_minimal"
                    edl["video_style"] = str(gemini_vstyle or "")
                    moments = parsed.get("moments") if isinstance(parsed, dict) and isinstance(contents, list) else None
                    plan_accents(edl, ig_analysis or {}, duration, beats,
                                 moments if isinstance(moments, list) else None)
                return edl
            except Exception as exc:
                last_exc = exc
                logger.warning("AI Director %s failed: %s", model_name, exc)

        raise RuntimeError(f"AI Director failed: {last_exc}")

    try:
        return await asyncio.to_thread(run_with_gemini_keys, _call_gemini_with_key, api_key)
    except Exception as exc:
        logger.warning("Falling back to clean EDL: %s", exc)
        return fallback

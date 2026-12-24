"""Modular IG Technique Registry, Video-Adaptive Selector, and Anti-Repetition Memory.

Each editing technique added from reference Reels registers a `TechniqueSpec` here.
The selector matches techniques to the CV video profile (framing, cuts, motion, duration)
and rotates across eligible techniques using recent history so consecutive uploads vary.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Optional

from app.config import settings


@dataclass(frozen=True)
class TechniqueSpec:
    id: str
    name: str
    source_ref: str
    description: str
    fits: tuple[str, ...]
    avoids: tuple[str, ...]
    min_duration: float
    adds_duration_sec: float


# Add new reference-reel techniques here one by one as we study & build them!
TECHNIQUE_REGISTRY: dict[str, TechniqueSpec] = {
    "scrapbook_freeze": TechniqueSpec(
        id="scrapbook_freeze",
        name="Scrapbook Freeze Cutout",
        source_ref="IG @templateaeo Part 76 (Dg62TNfpCeG)",
        description=(
            "Pauses on the sharpest solo pose, cuts out the subject with a crisp white "
            "paper-sticker border, swaps the backdrop to an outfit-matched textured scrapbook "
            "collage with floating cutout stars, eases the cutout scale up/down, adds a tilted "
            "editorial title sticker in open negative space, and fades back into the live shot on its original timeline."
        ),
        fits=("solo_full_body", "solo_mid"),
        avoids=("group", "occluded", "closeup", "empty"),
        min_duration=3.5,
        adds_duration_sec=0.0,
    ),
    "depth_lyrics_tunnel": TechniqueSpec(
        id="depth_lyrics_tunnel",
        name="3D Depth-Tunnel Spatial Lyrics",
        source_ref="Reference Video-68635.mp4",
        description=(
            "Projects thin luminous white words from foreground edges backward in 3D perspective "
            "toward a horizon vanishing point behind the subject (occluded by person mask), "
            "only on open-sky, road, beach, or clean minimalist scenic shots."
        ),
        fits=("solo_full_body", "solo_mid", "empty", "group"),
        avoids=("closeup", "occluded"),
        min_duration=5.0,
        adds_duration_sec=0.0,
    ),
    "clean_cinematic": TechniqueSpec(
        id="clean_cinematic",
        name="Clean Cinematic Motion",
        source_ref="Built-in face-safe editorial baseline",
        description=(
            "Clean, text-free gentle camera motion + subtle color grade & soft highlight bloom "
            "for close-ups, busy indoor scenes, split-screen clips, or style rotation between edits."
        ),
        fits=("solo_full_body", "solo_mid", "closeup", "group", "occluded", "empty"),
        avoids=(),
        min_duration=1.5,
        adds_duration_sec=0.0,
    ),
}


def list_ig_techniques() -> list[dict[str, Any]]:
    return [
        {
            "id": spec.id,
            "name": spec.name,
            "source_ref": spec.source_ref,
            "description": spec.description,
            "fits": list(spec.fits),
            "avoids": list(spec.avoids),
            "adds_duration_sec": spec.adds_duration_sec,
        }
        for spec in TECHNIQUE_REGISTRY.values()
    ]


def _history_file() -> Path:
    p = Path(settings.VIDEOS_DIR).parent
    p.mkdir(parents=True, exist_ok=True)
    return p / "ig_technique_history.json"


def _load_history() -> list[dict[str, Any]]:
    hf = _history_file()
    if not hf.is_file():
        return []
    try:
        data = json.loads(hf.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def get_recent_ig_techniques(limit: int = 8) -> list[dict[str, Any]]:
    """Return most recent IG techniques applied (newest first) for anti-repetition rotation."""
    hist = _load_history()
    return list(reversed(hist[-limit:]))


def record_ig_technique(
    technique_id: str,
    palette_id: Optional[str] = None,
    job_id: Optional[str] = None,
    title_badge: Optional[str] = None,
) -> None:
    """Persist applied IG technique & palette so consecutive videos rotate smoothly."""
    if not technique_id:
        return
    hist = _load_history()
    hist.append({
        "technique": technique_id,
        "palette": palette_id,
        "job_id": job_id,
        "title_badge": title_badge,
        "at": datetime.now(timezone.utc).isoformat(),
    })
    hist = hist[-50:]
    _history_file().write_text(json.dumps(hist, indent=2), encoding="utf-8")


def _derive_badge_title(hook_text: str, ig_caption: str) -> str:
    """Derive a punchy 2-3 word editorial sticker title (e.g. 'GOLDEN HOUR', 'SAREE VIBE')."""
    candidates = [hook_text or "", (ig_caption or "").splitlines()[0] if ig_caption else ""]
    stop_words = {
        "the", "and", "for", "with", "that", "this", "watch", "till", "until", "wait",
        "end", "part", "episode", "my", "your", "you", "are", "was", "were", "just",
        "caught", "completely", "off", "guard", "little", "few", "more", "some", "very",
    }
    for raw in candidates:
        cleaned = re.sub(r"#\S+|@\S+", "", raw)
        cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", cleaned)
        words = [w.upper() for w in cleaned.split() if len(w) >= 3 and w.lower() not in stop_words]
        if len(words) >= 2:
            return f"{words[0]} {words[1]}"[:18]
        if len(words) == 1:
            return f"{words[0]} VIBE"[:18]
    return "DAILY DIARY"


def select_ig_technique(
    analysis: dict[str, Any],
    preferred_style: str = "auto",
    hook_text: str = "",
    ig_caption: str = "",
    gemini_choice: Optional[str] = None,
    gemini_badge_text: Optional[str] = None,
    video_path: str = "",
    gemini_depth_words: Optional[list[dict[str, Any]]] = None,
    gemini_video_style: Optional[str] = None,
    gemini_reason: Optional[str] = None,
    ignore_history: bool = False,
) -> dict[str, Any]:
    """Choose the best-fitting IG editing technique strictly from video CV + multimodal vibe analysis.

    Video content & vibe come FIRST (never mechanical one-by-one round-robin):
    - Gemini watches the video & audio to classify the true video style/vibe and pick whether
      `scrapbook_freeze`, `depth_lyrics_tunnel`, or `clean_cinematic` best elevates THIS clip.
    - CV suitability gates verify that the chosen visual edit actually fits the footage cleanly
      (e.g. rejects split-screens, tight closeups, or cluttered backgrounds).
    - History is NEVER used to override Preview (`ignore_history=True`) and in Auto-Pilot only
      breaks extreme 3-in-a-row streaks or true ties.
    """
    duration = float(analysis.get("duration") or 10.0)
    has_clean_solo = bool(analysis.get("has_clean_solo"))
    best_freeze = analysis.get("best_freeze")
    fits_depth_tunnel = bool(analysis.get("fits_depth_tunnel"))
    depth_profile = dict(analysis.get("depth_profile") or {})
    is_split_screen = bool(analysis.get("is_split_screen"))
    primary_framing = str(analysis.get("primary_framing") or "empty")
    palette = dict(analysis.get("palette") or {})

    def _clean_result(reason_text: str) -> dict[str, Any]:
        return {
            "technique": "clean_cinematic",
            "reason": reason_text,
            "freeze_inserts": [],
            "depth_lyrics": None,
            "suppress_hook_banner": False,
            "palette": palette,
            "badge_text": "",
            "adds_duration_sec": 0.0,
        }

    style_key = (preferred_style or "auto").strip().lower()
    if style_key in {"clean_minimal", "clean_cinematic", "none", "off"}:
        return _clean_result("Clean minimal mode selected by user.")

    if is_split_screen:
        return _clean_result(
            "Detected split-screen layout — skipped cutouts/3D overlays and kept clean cinematic motion."
        )

    # Check CV suitability for each registered signature technique on THIS specific video
    eligible_map: dict[str, TechniqueSpec] = {}
    for spec in TECHNIQUE_REGISTRY.values():
        if spec.id == "clean_cinematic" or duration < spec.min_duration:
            continue
        if spec.id == "scrapbook_freeze":
            if has_clean_solo and best_freeze is not None:
                eligible_map[spec.id] = spec
        elif spec.id == "depth_lyrics_tunnel":
            if fits_depth_tunnel:
                eligible_map[spec.id] = spec
        else:
            if primary_framing in spec.fits and primary_framing not in spec.avoids:
                eligible_map[spec.id] = spec

    chosen_spec: Optional[TechniqueSpec] = None
    reason = ""
    norm_gemini = (gemini_choice or "").strip().lower()
    style_tag = f" ({gemini_video_style})" if gemini_video_style else ""

    # 1. Explicit user style override (still checks CV visual safety on this clip)
    if style_key != "auto" and style_key in TECHNIQUE_REGISTRY:
        requested = TECHNIQUE_REGISTRY[style_key]
        if requested.id in eligible_map:
            chosen_spec = requested
            reason = f"Explicitly selected '{requested.name}' and video passed CV suitability check ({primary_framing})."
        else:
            return _clean_result(
                f"Skipped '{requested.name}' because this video does not meet its visual criteria "
                f"(framing={primary_framing}, solo={has_clean_solo}, open_depth={fits_depth_tunnel}); "
                f"used clean cinematic motion instead."
            )

    # 2. Auto (Video & Vibe Driven): trust Gemini's multimodal watch + CV suitability verification
    elif norm_gemini in {"clean_cinematic", "clean_minimal", "none"}:
        return _clean_result(
            gemini_reason
            or f"Video vibe{style_tag} looks best clean — kept natural cinematic motion without heavy overlays."
        )

    elif norm_gemini in eligible_map:
        recent = [] if ignore_history else [r.get("technique") for r in get_recent_ig_techniques(limit=6)]
        # Only step aside if the exact same signature effect already ran 3 times straight in Auto-Pilot
        if len(recent) >= 3 and all(r == norm_gemini for r in recent[:3]):
            alt = [s for sid, s in eligible_map.items() if sid != norm_gemini]
            if alt:
                chosen_spec = alt[0]
                reason = (
                    f"Video fits '{chosen_spec.name}'{style_tag} (and avoids 4th straight '{norm_gemini}' in Auto-Pilot)."
                )
            else:
                return _clean_result(
                    f"Kept clean cinematic motion{style_tag} to avoid 4 consecutive '{norm_gemini}' uploads."
                )
        else:
            chosen_spec = eligible_map[norm_gemini]
            reason = gemini_reason or (
                f"Video & vibe{style_tag} matched '{chosen_spec.name}' "
                f"(framing={primary_framing}, open_sky={depth_profile.get('upper_open', 0):.0%})."
            )

    elif eligible_map:
        # Offline / fallback CV-driven match (or Gemini picked a style that failed CV safety gate):
        # Match purely by which visual signature fits this clip's framing & scene geometry strongest!
        recent = [] if ignore_history else [r.get("technique") for r in get_recent_ig_techniques(limit=6)]
        scored: list[tuple[float, TechniqueSpec]] = []
        for sid, spec in eligible_map.items():
            if sid == "depth_lyrics_tunnel":
                # Strongest on wide open scenic / horizon clips with lots of sky & breathing room
                up_o = float(depth_profile.get("upper_open") or 0.0)
                avg_fg = float(depth_profile.get("avg_fg") or 0.5)
                fit_score = float(depth_profile.get("score") or 0.70)
                if up_o >= 0.78 and avg_fg <= 0.36:
                    fit_score += 0.14
            elif sid == "scrapbook_freeze" and best_freeze is not None:
                # Strongest on crisp full/mid-body fashion poses where subject fills 35-55% cleanly
                fit_score = float(best_freeze.get("solo_score") or 0.72)
                avg_fg = float(depth_profile.get("avg_fg") or 0.45)
                if 0.34 <= avg_fg <= 0.55 and best_freeze.get("framing") == "solo_full_body":
                    fit_score += 0.08
            else:
                fit_score = 0.65

            # Extreme streak protection only (3+ identical in a row in Auto-Pilot), plus tiny tie-breaker
            if len(recent) >= 3 and all(r == sid for r in recent[:3]):
                fit_score -= 0.60
            elif recent and recent[0] == sid and len(eligible_map) > 1:
                fit_score -= 0.06  # only breaks near-ties, never overrides a clear visual winner

            scored.append((fit_score, spec))

        scored.sort(key=lambda p: p[0], reverse=True)
        top_score, top_spec = scored[0]
        if top_score < 0.40:
            return _clean_result(
                f"Kept clean cinematic motion to avoid repeating '{top_spec.name}' 4 times straight."
            )
        chosen_spec = top_spec
        if chosen_spec.id == "depth_lyrics_tunnel":
            reason = (
                f"CV matched '{chosen_spec.name}' for wide open-horizon clip "
                f"(open_sky={depth_profile.get('upper_open', 0):.0%}, clutter={depth_profile.get('upper_edge', 0):.3f})."
            )
        elif chosen_spec.id == "scrapbook_freeze" and best_freeze is not None:
            reason = (
                f"CV matched '{chosen_spec.name}' for {best_freeze['framing']} pose clip "
                f"(peak @ {best_freeze['ts']}s, palette: {palette.get('name', 'auto')})."
            )
        else:
            reason = f"CV matched '{chosen_spec.name}' for {primary_framing} clip."
    else:
        return _clean_result(
            f"Video framing is '{primary_framing}' (solo_fit={has_clean_solo}, open_depth={fits_depth_tunnel}); "
            f"applied clean face-safe cinematic motion instead."
        )

    # Build concrete plan for Technique #1 (`scrapbook_freeze`)
    if chosen_spec.id == "scrapbook_freeze" and best_freeze is not None:
        at = float(best_freeze["ts"])
        shot_end = next((cut for cut in analysis.get("scene_cuts", []) if cut > at), duration)
        freeze_dur = min(0.84, shot_end - at - 0.05)
        if freeze_dur < 0.55 or (style_key == "auto" and analysis.get("motion_pace") == "fast"):
            return _clean_result("Kept the subject moving through the beat.")
        clean_badge = ""
        if gemini_badge_text:
            raw_b = re.sub(r"[^A-Za-z0-9\s]", " ", gemini_badge_text).strip().upper()
            words_b = [w for w in raw_b.split() if w]
            clean_badge = " ".join(words_b[:3])[:20]
        if not clean_badge:
            clean_badge = _derive_badge_title(hook_text, ig_caption)

        freeze_insert = {
            "technique": "scrapbook_freeze",
            "at_sec": float(best_freeze["ts"]),
            "duration_sec": freeze_dur,
            "badge_text": clean_badge,
            "badge_side": best_freeze["badge_side"],
            "badge_x_norm": float(best_freeze["badge_x_norm"]),
            "badge_y_norm": float(best_freeze["badge_y_norm"]),
            "palette": palette,
            "bbox_norm": best_freeze["bbox_norm"],
        }
        return {
            "technique": "scrapbook_freeze",
            "reason": reason,
            "freeze_inserts": [freeze_insert],
            "depth_lyrics": None,
            "suppress_hook_banner": True,
            "palette": palette,
            "badge_text": clean_badge,
            "adds_duration_sec": 0.0,
        }

    # Build concrete plan for Technique #2 (`depth_lyrics_tunnel`)
    if chosen_spec.id == "depth_lyrics_tunnel":
        from app.services.ig_techniques.depth_lyrics_tunnel import (
            build_depth_word_cues,
            extract_whisper_lyric_cues,
        )

        whisper_words: list[dict[str, Any]] = []
        if (not gemini_depth_words or len(gemini_depth_words) < 4) and video_path and Path(video_path).is_file():
            whisper_words = extract_whisper_lyric_cues(video_path, duration)

        cues = build_depth_word_cues(
            duration=duration,
            gemini_words=gemini_depth_words,
            whisper_words=whisper_words,
            ig_caption=ig_caption,
            seed_key=Path(video_path).stem if video_path else hook_text,
        )
        return {
            "technique": "depth_lyrics_tunnel",
            "reason": reason,
            "freeze_inserts": [],
            "depth_lyrics": {
                "cues": cues,
                "vanishing_x": float(depth_profile.get("vanishing_x", 0.50)),
                "vanishing_y": float(depth_profile.get("vanishing_y", 0.50)),
            },
            "suppress_hook_banner": True,
            "palette": palette,
            "badge_text": "",
            "adds_duration_sec": 0.0,
        }

    return _clean_result("Default clean cinematic motion.")

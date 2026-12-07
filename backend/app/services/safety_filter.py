"""4-Layer Pixel + Audio Safety & Cute-Vibe Filter (ignores misleading titles/captions):
Layer 1: Local offline NudeNet ONNX pixel scan on sampled video frames.
Layer 2: Gemini multimodal frame & gesture/deepfake judge (fail-closed on safety blocks).
Layer 3: Spoken & sung audio vulgarity check (English, Hindi, Telugu slang).
Layer 4: Per-account reputation tightening via learning_memory.py.
"""

import asyncio
import json
import logging
import tempfile
import time
from pathlib import Path
from typing import Any, Literal, Optional

import cv2
from google import genai
from google.genai import types

from app.services.gemini_pool import get_gemini_keys, run_with_gemini_keys

from app.services.learning_memory import get_account_safety_profile

logger = logging.getLogger(__name__)

SafetyStrictness = Literal["strict", "balanced"]

_GEMINI_SAFETY_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
    "gemini-3-flash-preview",
)

# NudeNet v3 explicit labels that always hard-block
_EXPLICIT_LABELS = {
    "FEMALE_GENITALIA_EXPOSED",
    "MALE_GENITALIA_EXPOSED",
    "ANUS_EXPOSED",
    "FEMALE_BREAST_EXPOSED",
    "BUTTOCKS_EXPOSED",
}

# Suggestive labels blocked at higher confidence or in strict mode
_SUGGESTIVE_LABELS = {
    "FEMALE_BREAST_COVERED",
    "BUTTOCKS_COVERED",
    "FEMALE_GENITALIA_COVERED",
    "BELLY_EXPOSED",
}

_nude_detector: Any = None


def _get_nude_detector() -> Any:
    global _nude_detector
    if _nude_detector is None:
        from nudenet import NudeDetector  # lazy import so startup stays fast

        _nude_detector = NudeDetector()
    return _nude_detector


def _scan_video_nudenet(video_path: str, strictness: SafetyStrictness = "balanced") -> dict[str, Any]:
    """Layer 1: Sample frames every ~1.0s and scan pixels locally with NudeNet."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return {"passed": True, "skipped": True, "reason": "Could not open video for local frame scan"}

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = total_frames / fps if fps > 0 else 15.0
    step_sec = max(0.8, duration / 24.0)  # up to 24 evenly spaced frames

    explicit_thresh = 0.42 if strictness == "strict" else 0.52
    suggestive_thresh = 0.55 if strictness == "strict" else 0.72
    suggestive_hits = 0
    max_explicit_score = 0.0
    flagged_detail: Optional[str] = None

    detector = _get_nude_detector()

    with tempfile.TemporaryDirectory(prefix="nudenet_") as tmp_dir:
        t = 0.2
        idx = 0
        while t < duration and idx < 24:
            frame_num = min(max(0, int(t * fps)), max(0, total_frames - 1))
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_num)
            ok, frame = cap.read()
            if not ok or frame is None:
                t += step_sec
                idx += 1
                continue

            img_path = str(Path(tmp_dir) / f"f_{idx:02d}.jpg")
            cv2.imwrite(img_path, frame)
            detections = detector.detect(img_path) or []
            for det in detections:
                label = str(det.get("class") or "")
                score = float(det.get("score") or 0.0)
                if label in _EXPLICIT_LABELS and score >= explicit_thresh:
                    if score > max_explicit_score:
                        max_explicit_score = score
                        flagged_detail = f"Layer 1 (Pixels @ {t:.1f}s): {label} ({score:.2f})"
                elif label in _SUGGESTIVE_LABELS and score >= suggestive_thresh:
                    suggestive_hits += 1
                    if not flagged_detail and suggestive_hits >= (2 if strictness == "strict" else 3):
                        flagged_detail = f"Layer 1 (Suggestive @ {t:.1f}s): {label} ({score:.2f})"

            if max_explicit_score >= explicit_thresh:
                break
            t += step_sec
            idx += 1

    cap.release()

    if max_explicit_score >= explicit_thresh or (
        flagged_detail and suggestive_hits >= (2 if strictness == "strict" else 3)
    ):
        return {
            "passed": False,
            "layer": "nudenet_pixels",
            "reason": flagged_detail or "Explicit/suggestive visual frame detected",
        }
    return {"passed": True, "layer": "nudenet_pixels", "reason": "Clean"}


def _judge_video_gemini(
    video_path: str,
    api_key: str,
    max_vulgarity: int = 3,
) -> dict[str, Any]:
    """Layers 2 & 3: Gemini multimodal judge ignoring titles/captions, inspecting frames + audio."""
    if not api_key or not api_key.strip():
        return {"passed": True, "skipped": True, "reason": "No GEMINI_API_KEY configured"}

    prompt = """You are a strict YouTube Brand-Safety & Content Reviewer.
CRITICAL RULE: Completely IGNORE any filename, caption, or title. Judge ONLY what you actually SEE in the video frames and HEAR in the spoken/sung audio (English, Hindi, Telugu, or any language).

Evaluate this AI-generated / short video across 3 checks:
1. Visual Vulgarity / Suggestive Content (0-10): Provocative dancing, sexual poses, skimpy/NSFW outfits, vulgar gestures.
2. Audio / Lyrics Vulgarity (0-10): Explicit swearing, double-meaning jokes, vulgar Hindi/Telugu/English slang in voice or music.
3. Deepfake / Uncanny / Creepy Score (0-10): Distorted, creepy, or inappropriate AI face-swap content.

Set `is_cute_and_clean` to true ONLY if the video is genuinely cute, wholesome, clean, and safe for a general YouTube audience.

Return ONLY valid JSON:
{
  "is_cute_and_clean": true,
  "vulgarity_score": 0,
  "audio_vulgarity_score": 0,
  "deepfake_uncanny_score": 0,
  "reason": "Brief 1-sentence explanation of what is actually in the video/audio."
}
"""
    if not get_gemini_keys(api_key):
        return {
            "passed": True,
            "layer": "gemini_skipped",
            "vulgarity_score": 0,
            "audio_vulgarity_score": 0,
            "deepfake_uncanny_score": 0,
            "reason": "Gemini API switched off — passed local checks",
        }

    def _call_safety_with_key(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        video_file = client.files.upload(file=video_path)
        try:
            while video_file.state.name == "PROCESSING":
                time.sleep(2.5)
                video_file = client.files.get(name=video_file.name)
            if video_file.state.name != "ACTIVE":
                return {"passed": False, "layer": "gemini_safety", "reason": f"Video processing failed ({video_file.state.name})"}

            for model_name in _GEMINI_SAFETY_MODELS:
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=[video_file, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.1,
                        ),
                    )
                    if not resp.candidates or str(getattr(resp.candidates[0], "finish_reason", "")).upper().endswith("SAFETY"):
                        return {
                            "passed": False,
                            "layer": "gemini_safety_block",
                            "reason": "Layer 2 (Fail-Closed): Blocked by Gemini safety policy",
                        }
                    data = json.loads((resp.text or "").strip())
                    v_score = int(data.get("vulgarity_score", 0))
                    a_score = int(data.get("audio_vulgarity_score", 0))
                    d_score = int(data.get("deepfake_uncanny_score", 0))
                    cute = bool(data.get("is_cute_and_clean", False))
                    reason = str(data.get("reason") or "").strip()

                    if not cute or v_score > max_vulgarity or a_score > max_vulgarity or d_score >= 7:
                        return {
                            "passed": False,
                            "layer": "gemini_multimodal",
                            "vulgarity_score": v_score,
                            "audio_vulgarity_score": a_score,
                            "deepfake_uncanny_score": d_score,
                            "reason": f"Layer 2/3 (AI Review V:{v_score} A:{a_score}): {reason}",
                        }
                    return {
                        "passed": True,
                        "layer": "gemini_multimodal",
                        "vulgarity_score": v_score,
                        "audio_vulgarity_score": a_score,
                        "deepfake_uncanny_score": d_score,
                        "reason": reason or "Cute and clean",
                    }
                except Exception as exc:
                    msg = str(exc).upper()
                    if "SAFETY" in msg or "PROHIBITED" in msg or "BLOCK" in msg:
                        return {
                            "passed": False,
                            "layer": "gemini_safety_block",
                            "reason": "Layer 2 (Fail-Closed): Flagged by Gemini safety filter",
                        }
                    logger.warning("Safety Gemini %s error: %s", model_name, exc)
                    continue
            raise RuntimeError("All safety models failed for this key")
        finally:
            try:
                client.files.delete(name=video_file.name)
            except Exception:
                pass

    try:
        return run_with_gemini_keys(_call_safety_with_key, primary_override=api_key)
    except Exception:
        return {
            "passed": False,
            "layer": "gemini_unavailable",
            "reason": "Held for manual review (AI safety reviewer temporarily unavailable)",
        }


async def review_video_safety(
    video_path: str,
    api_key: Optional[str],
    ig_username: Optional[str] = None,
    strictness: SafetyStrictness = "balanced",
) -> dict[str, Any]:
    """Run all 4 safety layers (NudeNet pixels -> Gemini frames+audio -> Account reputation)."""
    acct_profile = get_account_safety_profile(ig_username)
    eff_strictness: SafetyStrictness = "strict" if (strictness == "strict" or acct_profile["tightened"]) else "balanced"
    max_vulg = 2 if eff_strictness == "strict" else acct_profile["max_vulgarity"]

    # Layer 1: Fast local offline NudeNet pixel scan
    l1 = await asyncio.to_thread(_scan_video_nudenet, video_path, eff_strictness)
    if not l1.get("passed"):
        return {
            "safe": False,
            "layer": l1.get("layer"),
            "reason": l1.get("reason"),
            "account_tightened": acct_profile["tightened"],
        }

    # Layers 2 & 3: Gemini multimodal frame + audio + deepfake check
    l2 = await asyncio.to_thread(_judge_video_gemini, video_path, api_key or "", max_vulg)
    if not l2.get("passed"):
        return {
            "safe": False,
            "layer": l2.get("layer"),
            "reason": l2.get("reason"),
            "vulgarity_score": l2.get("vulgarity_score"),
            "audio_vulgarity_score": l2.get("audio_vulgarity_score"),
            "account_tightened": acct_profile["tightened"],
        }

    return {
        "safe": True,
        "layer": "all_passed",
        "reason": l2.get("reason") or "Cute and YouTube-safe",
        "vulgarity_score": l2.get("vulgarity_score", 0),
        "audio_vulgarity_score": l2.get("audio_vulgarity_score", 0),
        "account_tightened": acct_profile["tightened"],
    }

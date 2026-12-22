"""Step 3: Gemini multimodal beat-by-beat quality judge (runs only after free checks pass)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from google import genai
from google.genai import types

from app.config import settings
from app.services.gemini_pool import get_key_slot_label, record_gemini_usage, run_with_gemini_keys
from app.services.narrator import _GEMINI_SCRIPT_MODELS, no_window_kwargs

logger = logging.getLogger(__name__)

JUDGE_PROMPT_VERSION = "judge_v1"


def _extract_beat_frames(
    video_path: Path,
    lines: list[dict[str, Any]],
    tmp_dir: Path,
    max_beats: int = 12,
) -> list[tuple[dict[str, Any], list[Path]]]:
    """Extract 2 representative frames per beat (at 35% and 70% into the scene)."""
    extracted: list[tuple[dict[str, Any], list[Path]]] = []
    for idx, ln in enumerate(lines[:max_beats]):
        s_start = float(ln.get("scene_start") or ln.get("voice_start") or 0.0)
        s_end = float(ln.get("scene_end") or ln.get("voice_end") or (s_start + 3.0))
        dur = max(0.5, s_end - s_start)
        timestamps = [round(s_start + dur * 0.35, 2), round(s_start + dur * 0.70, 2)]
        frame_paths: list[Path] = []
        for f_i, ts in enumerate(timestamps):
            out_jpg = tmp_dir / f"b{idx:02d}_{f_i}.jpg"
            cmd = [
                "ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(video_path),
                "-frames:v", "1", "-vf", "scale=384:-1", "-q:v", "4", str(out_jpg),
            ]
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and out_jpg.is_file():
                frame_paths.append(out_jpg)
        extracted.append((ln, frame_paths))
    return extracted


def _parse_judge_json(raw_text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw_text or "").strip(), flags=re.I)
    m = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not m:
        raise ValueError("Judge did not return valid JSON.")
    return json.loads(m.group(0))


async def judge_render_beats(
    video_path: str | Path,
    timeline: dict[str, Any],
    api_key: Optional[str] = None,
    language: str = "telugu",
    max_beats: int = 12,
) -> dict[str, Any]:
    """Send 2 frames per beat + spoken line to Gemini at low temperature for structured review."""
    vp = Path(video_path)
    if not vp.is_file():
        raise FileNotFoundError(f"Rendered video not found: {vp}")
    lines = list(timeline.get("lines") or [])
    if not lines:
        return {
            "prompt_version": JUDGE_PROMPT_VERSION,
            "beats": [],
            "avg_matches_screen": 0.0,
            "avg_natural_telugu": 0.0,
            "summary": "No timeline lines to judge.",
        }

    with tempfile.TemporaryDirectory(prefix="lab_judge_") as tmp_str:
        tmp_dir = Path(tmp_str)
        beat_frames = await asyncio.to_thread(_extract_beat_frames, vp, lines, tmp_dir, max_beats)

        lines_desc = "\n".join(
            f"- Beat {ln.get('beat')} ({ln.get('scene_start')}s–{ln.get('scene_end')}s): \"{ln.get('text')}\""
            for ln, _ in beat_frames
        )
        prompt = (
            f"You are a strict YouTube Shorts dubbing & {language.upper()} script reviewer.\n"
            f"Review each beat below against its 2 attached video frames.\n"
            f"For EVERY beat, score:\n"
            f"- matches_screen (1 to 5): does the line describe/react to what is visibly happening in those frames?\n"
            f"- natural_telugu (1 to 5): how natural, cute, and conversational is the phrasing in {language.upper()}?\n"
            f"- problem: short plain reason if score <= 3, else \"\"\n"
            f"- suggestion: short concrete fix if score <= 3, else \"\"\n\n"
            f"Beats:\n{lines_desc}\n\n"
            f"Return ONLY valid JSON:\n"
            f"{{\"beats\": [{{\"beat\": 1, \"matches_screen\": 5, \"natural_telugu\": 5, \"problem\": \"\", \"suggestion\": \"\"}}], \"summary\": \"1-sentence overall verdict\"}}"
        )

        def _call_judge(active_key: str) -> tuple[dict[str, Any], str, str]:
            client = genai.Client(api_key=active_key)
            parts: list[Any] = [prompt]
            for ln, fps in beat_frames:
                parts.append(f"Frames for Beat {ln.get('beat')}:")
                for fp in fps:
                    parts.append(types.Part.from_bytes(data=fp.read_bytes(), mime_type="image/jpeg"))

            last_err: Optional[Exception] = None
            for model_name in _GEMINI_SCRIPT_MODELS:
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=parts,
                        config=types.GenerateContentConfig(
                            temperature=0.15,
                            response_mime_type="application/json",
                        ),
                    )
                    parsed = _parse_judge_json(resp.text or "")
                    record_gemini_usage(active_key, model_name, kind="script")
                    return parsed, model_name, get_key_slot_label(active_key)
                except Exception as exc:
                    last_err = exc
                    logger.warning("Judge model %s failed: %s", model_name, exc)
            raise RuntimeError(f"All Gemini models failed for judge: {last_err}")

        parsed, model_used, key_label = await asyncio.to_thread(
            run_with_gemini_keys, _call_judge, api_key or settings.GEMINI_API_KEY
        )

    beat_scores = list(parsed.get("beats") or [])
    m_vals = [float(b.get("matches_screen") or 0) for b in beat_scores if b.get("matches_screen")]
    n_vals = [float(b.get("natural_telugu") or 0) for b in beat_scores if b.get("natural_telugu")]
    return {
        "prompt_version": JUDGE_PROMPT_VERSION,
        "model": model_used,
        "api_key_label": key_label,
        "beats": beat_scores,
        "avg_matches_screen": round(sum(m_vals) / len(m_vals), 2) if m_vals else 0.0,
        "avg_natural_telugu": round(sum(n_vals) / len(n_vals), 2) if n_vals else 0.0,
        "summary": str(parsed.get("summary") or "").strip(),
    }

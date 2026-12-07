import asyncio
import json
import logging
from pathlib import Path
import re
from typing import Any, Literal, Optional

from google import genai
from google.genai import types

from app.services.gemini_pool import get_gemini_keys, run_with_gemini_keys

logger = logging.getLogger(__name__)

CaptionMode = Literal["romanized", "english", "native"]
CaptionStyle = Literal["auto", "editorial", "hormozi", "iman", "ali", "neon_pop", "viral_box", "cyber_glow"]
_GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-3-flash-preview", "gemini-3.1-flash-lite")
_VALID_STYLES = {"editorial", "hormozi", "iman", "ali", "neon_pop", "viral_box", "cyber_glow"}


def _split_into_kinetic_chunks(
    segments: list[dict[str, Any]],
    duration: float,
    words_per_chunk: int = 3,
) -> list[dict[str, Any]]:
    """Split timestamped caption lines into punchy 2-4 word Shorts chunks."""
    chunks: list[dict[str, Any]] = []
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        try:
            start = max(0.0, float(seg.get("start", 0.0)))
            end = min(duration, float(seg.get("end", duration)))
        except (TypeError, ValueError):
            continue
        if end <= start + 0.1:
            continue

        words = text.split()
        if len(words) <= words_per_chunk:
            chunks.append({"start": round(start, 2), "end": round(end, 2), "text": text})
            continue

        groups = [
            " ".join(words[i : i + words_per_chunk])
            for i in range(0, len(words), words_per_chunk)
        ]
        total_span = end - start
        step = total_span / len(groups)
        for idx, grp in enumerate(groups):
            c_start = start + idx * step
            c_end = start + (idx + 1) * step
            chunks.append(
                {"start": round(c_start, 2), "end": round(c_end, 2), "text": grp}
            )
    return chunks


async def generate_video_captions(
    video_path: str,
    duration: float,
    api_key: Optional[str],
    mode: CaptionMode = "romanized",
    style: CaptionStyle = "auto",
    learning_context: str = "",
) -> dict[str, Any]:
    """Transcribe Hindi/Telugu/English/songs and let AI pick the best viral caption style."""
    chosen_style = "viral_box" if style == "auto" else style
    if not get_gemini_keys(api_key):
        logger.warning("Gemini API disabled or no keys configured; skipping AI captions")
        return {"style": chosen_style, "captions": []}

    vp = Path(video_path)
    if not vp.is_file() or vp.stat().st_size > 20 * 1024 * 1024:
        logger.warning("Video missing or >20MB for multimodal captions: %s", video_path)
        return {"style": chosen_style, "captions": []}

    if mode == "english":
        style_instruction = (
            "Transcribe ONLY spoken human voice/dialogue (whether in Hindi, Telugu, "
            "or English) and TRANSLATE it into crisp, natural English captions."
        )
    elif mode == "native":
        style_instruction = (
            "Transcribe ONLY spoken human voice/dialogue accurately in its NATIVE script "
            "(Hindi in Devanagari, Telugu in Telugu script, English in Latin)."
        )
    else:
        style_instruction = (
            "Transcribe ONLY spoken human voice/dialogue in clean ROMANIZED script "
            "(Hinglish for Hindi, Tenglish for Telugu, English in English) so anyone on mobile "
            "can read it easily (e.g. 'Ek baar suno', 'Ee video chudandi')."
        )

    style_picker = (
        "Also pick the best high-contrast caption visual style for THIS video:\n"
        "- 'viral_box': bold uppercase with bouncy orange-coral glowing pop badge on the spoken word (best for viral Reels & Shorts)\n"
        "- 'cyber_glow': sleek dark glass pill with cyan neon outer aura on the spoken word (best for trendy/aesthetic/music Reels)\n"
        "- 'editorial': dual-font pairing (bold sans + italic serif accent in cream/white — best for aesthetic, lifestyle, storytelling)\n"
        "- 'hormozi': frosted dark backdrop + bold white words with bright yellow pop (best for high-energy talking-head/tips/comedy)\n"
        "- 'ali': crisp white text with a yellow highlight pill on the spoken word (great for educational)\n"
        "- 'neon_pop': bold white words with a vibrant purple/pink glowing pill on the spoken word (great for energetic clips)\n"
        if style == "auto"
        else f"Use caption visual style '{style}'."
    )
    mem = f"\n{learning_context}\n" if learning_context.strip() else ""

    prompt = (
        f"Listen carefully to the audio track of this video (duration: {duration:.2f}s).\n"
        f"{style_instruction}\n\n"
        f"{style_picker}\n"
        f"{mem}\n"
        "STRICT VOICE-ONLY RULES:\n"
        "- ONLY transcribe actual SPOKEN dialogue or voiceover (someone talking).\n"
        "- COMPLETELY IGNORE background music, singing, and song lyrics.\n"
        "- If the video only has background music/singing and NO spoken voice, return {\"recommended_style\": \"hormozi\", \"language\": \"none\", \"segments\": []}.\n"
        "- Keep each segment concise (3 to 7 words max) with accurate start and end times in seconds.\n\n"
        "Return ONLY valid JSON: "
        '{"recommended_style": "viral_box|cyber_glow|editorial|hormozi|ali|neon_pop", "language": "hi|te|en|mixed|none", '
        '"segments": [{"start": float, "end": float, "text": string}]}'
    )

    def _call_gemini_with_key(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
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
                raw = (resp.text or "").strip()
                if raw.startswith("```"):
                    raw = re.sub(r"^```(?:json)?\s*", "", raw)
                    raw = re.sub(r"\s*```$", "", raw)
                parsed = json.loads(raw)
                rec = str(parsed.get("recommended_style", chosen_style)).lower().strip()
                final_style = rec if (style == "auto" and rec in _VALID_STYLES) else chosen_style
                segs = parsed.get("segments") or []
                return {
                    "style": final_style,
                    "captions": _split_into_kinetic_chunks(segs, duration, words_per_chunk=3),
                }
            except Exception as exc:
                last_exc = exc
                logger.warning("Caption model %s failed: %s", model_name, exc)
        raise RuntimeError(f"Caption generation failed: {last_exc}")

    if not get_gemini_keys(api_key):
        return {"style": chosen_style, "captions": []}
    return await asyncio.to_thread(run_with_gemini_keys, _call_gemini_with_key, api_key)

    try:
        return await asyncio.to_thread(_call_gemini)
    except Exception as exc:
        logger.warning("Skipping captions due to error: %s", exc)
        return {"style": chosen_style, "captions": []}

"""AI Lab Studio:
1. Sandboxed Reference Video Learner (download any URL -> analyze editing/FX/captions/voice/music -> stage rules in Lab).
2. Lab-first rule staging & test rendering (auto_apply_to_autopilot defaults to False until user tests & promotes).
3. Ghibli Drama / Mini-Movie Studio: multi-character dialogue scripts, multi-voice Gemini TTS + BGM + dedicated export/queue path.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from app.services.win_subprocess import no_window_kwargs
from typing import Any, Optional
import uuid

from google import genai
from google.genai import types

from app.config import settings
from app.services.ai_director import generate_edit_plan
from app.services.caption_gen import generate_video_captions
from app.services.download.ytdlp import ytdlp_download
from app.services.fx_renderer import render_ai_effects
from app.services.gemini_pool import run_with_gemini_keys
from app.services.learning_memory import _ALL_CAP_STYLES, _ALL_FX, build_learning_context
from app.services.narrator import (
    EDGE_FALLBACK_VOICES,
    GEMINI_TTS_VOICES,
    NarratorLanguage,
    VoiceProfile,
    _build_ass_subtitles,
    _build_weighted_word_timings,
    _ensure_soft_bgm_track,
    _get_audio_duration,
    _write_pcm_wav,
    probe_video_info,
)

logger = logging.getLogger(__name__)

_LAB_MODELS = (
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
)


def _data_dir() -> Path:
    p = Path(settings.VIDEOS_DIR).parent
    p.mkdir(parents=True, exist_ok=True)
    return p


def _lab_state_file() -> Path:
    return _data_dir() / "lab_state.json"


def _lab_previews_dir() -> Path:
    p = _data_dir() / "lab_previews"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _default_drama_dir() -> Path:
    p = _data_dir() / "drama_studio"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _default_lab_state() -> dict[str, Any]:
    return {
        "auto_apply_to_autopilot": False,
        "staged_rules": {
            "drop_effects": [],
            "boost_effects": ["zoom_in", "bloom"],
            "preferred_vibe": "auto",
            "preferred_caption_style": "auto",
            "notes": [],
            "tested_count": 0,
            "promoted_at": None,
        },
        "reference_learnings": [],
        "test_renders": [],
        "drama_output_dir": str(_default_drama_dir()),
        "drama_renders": [],
    }


def _load_lab_state() -> dict[str, Any]:
    path = _lab_state_file()
    default = _default_lab_state()
    if not path.is_file():
        return default
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        for k, v in default.items():
            if k not in raw:
                raw[k] = v
        staged = raw.setdefault("staged_rules", {})
        for sk, sv in default["staged_rules"].items():
            staged.setdefault(sk, sv)
        return raw
    except Exception:
        return default


def _save_lab_state(state: dict[str, Any]) -> None:
    path = _lab_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _parse_json_safe(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                pass
    return {}


def get_lab_state() -> dict[str, Any]:
    """Return full Lab state alongside Daily Learning playbook summary for the Lab UI."""
    state = _load_lab_state()
    playbook_path = _data_dir() / "learned_playbook.json"
    playbook: dict[str, Any] = {}
    if playbook_path.is_file():
        try:
            playbook = json.loads(playbook_path.read_text(encoding="utf-8"))
        except Exception:
            playbook = {}
    return {
        **state,
        "available_effects": _ALL_FX,
        "available_caption_styles": _ALL_CAP_STYLES,
        "daily_playbook": playbook,
    }


def get_active_autopilot_lab_rules() -> Optional[dict[str, Any]]:
    """Return staged Lab rules ONLY if the user has promoted/enabled Auto-Apply to Auto-Pilot."""
    state = _load_lab_state()
    if not state.get("auto_apply_to_autopilot", False):
        return None
    return dict(state.get("staged_rules") or {})


def update_lab_rules(
    *,
    auto_apply_to_autopilot: Optional[bool] = None,
    drop_effects: Optional[list[str]] = None,
    boost_effects: Optional[list[str]] = None,
    preferred_vibe: Optional[str] = None,
    preferred_caption_style: Optional[str] = None,
    drama_output_dir: Optional[str] = None,
    notes: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Update Lab Sandbox rules or promote/unpromote Lab rules to live Auto-Pilot."""
    state = _load_lab_state()
    staged = state["staged_rules"]
    valid_fx = set(_ALL_FX)

    if drop_effects is not None:
        staged["drop_effects"] = [e for e in drop_effects if e in valid_fx]
    if boost_effects is not None:
        staged["boost_effects"] = [e for e in boost_effects if e in valid_fx and e not in staged["drop_effects"]]
    if preferred_vibe is not None:
        staged["preferred_vibe"] = preferred_vibe.strip() or "auto"
    if preferred_caption_style is not None:
        staged["preferred_caption_style"] = preferred_caption_style.strip() or "auto"
    if notes is not None:
        staged["notes"] = [str(n).strip()[:160] for n in notes if str(n).strip()][:8]
    if drama_output_dir is not None and drama_output_dir.strip():
        out_p = Path(drama_output_dir.strip())
        out_p.mkdir(parents=True, exist_ok=True)
        state["drama_output_dir"] = str(out_p)
    if auto_apply_to_autopilot is not None:
        state["auto_apply_to_autopilot"] = bool(auto_apply_to_autopilot)
        if auto_apply_to_autopilot:
            staged["promoted_at"] = datetime.now(timezone.utc).isoformat()

    _save_lab_state(state)
    return get_lab_state()


def sync_daily_playbook_into_lab() -> dict[str, Any]:
    """Pull Daily Learning insights into Lab Sandbox rules WITHOUT auto-applying to Auto-Pilot."""
    state = _load_lab_state()
    staged = state["staged_rules"]
    playbook_path = _data_dir() / "learned_playbook.json"
    if playbook_path.is_file():
        try:
            pb = json.loads(playbook_path.read_text(encoding="utf-8"))
            avoid_blob = " ".join(str(x).lower() for x in (pb.get("avoid_patterns") or []))
            win_blob = " ".join(str(x).lower() for x in (pb.get("winning_patterns") or []) + (pb.get("next_experiments") or []))
            drops = list(staged.get("drop_effects") or [])
            boosts = list(staged.get("boost_effects") or [])
            for fx in _ALL_FX:
                if fx in avoid_blob and fx not in drops:
                    drops.append(fx)
                if fx in win_blob and fx not in boosts and fx not in drops:
                    boosts.append(fx)
            staged["drop_effects"] = drops[:6]
            staged["boost_effects"] = boosts[:6]
            staged["notes"] = [str(x)[:160] for x in (pb.get("next_experiments") or [])[:4]]
        except Exception as exc:
            logger.warning("Could not sync daily playbook into Lab: %s", exc)
    _save_lab_state(state)
    return get_lab_state()


def _build_analysis_proxy(src_path: Path, duration_sec: float) -> tuple[Path, bool]:
    """Create a fast, lightweight full-length 2fps/1fps proxy (keeps 100% of video + audio) for rapid Gemini analysis."""
    from app.services.media_tools import ensure_ffmpeg_on_path

    ensure_ffmpeg_on_path()
    # Small videos (< 3.5 MB) don't need re-encoding
    if src_path.stat().st_size <= int(3.5 * 1024 * 1024) or shutil.which("ffmpeg") is None:
        return src_path, False

    sample_fps = 2 if duration_sec <= 180.0 else 1
    tmp_proxy = src_path.parent / f"gemini_proxy_{uuid.uuid4().hex[:6]}.mp4"
    cmd = [
        "ffmpeg", "-y", "-i", str(src_path),
        "-vf", f"scale='min(360,iw)':-2,fps={sample_fps}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "32",
        "-c:a", "aac", "-b:a", "48k", "-ac", "1",
        str(tmp_proxy),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, **no_window_kwargs())
    if proc.returncode == 0 and tmp_proxy.is_file() and tmp_proxy.stat().st_size < src_path.stat().st_size:
        return tmp_proxy, True
    tmp_proxy.unlink(missing_ok=True)
    return src_path, False


def _trim_clip_for_gemini(src_path: Path, max_bytes: int = 18 * 1024 * 1024) -> tuple[Path, bool]:
    """Backwards-compatible alias delegating to the full-length lightweight analysis proxy."""
    return _build_analysis_proxy(src_path, 90.0)


async def analyze_reference_url(url: str, apply_to_lab_rules: bool = True) -> dict[str, Any]:
    """Download any internet video URL temporarily, study its editing/captions/FX/voice/music, and save to Lab."""
    clean_url = (url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("Please provide a valid http/https video URL.")

    tmp_dir = Path(tempfile.mkdtemp(prefix="lab_ref_"))
    try:
        dl = await ytdlp_download(clean_url, tmp_dir)
        video_path = Path(dl["video_path"])
        title = str(dl.get("title") or clean_url)[:120]
        sample_path, _ = await asyncio.to_thread(_trim_clip_for_gemini, video_path)

        prompt = (
            "You are a senior short-form & cinema video editor analyzing a reference video.\n"
            f"Video title/context: {title}\n"
            f"Available FX in our editor: {', '.join(_ALL_FX)}\n"
            f"Available Caption styles in our editor: {', '.join(_ALL_CAP_STYLES)}\n\n"
            "Watch and listen carefully. Reverse-engineer why this edit works and return ONLY valid JSON:\n"
            "{\n"
            '  "hook_technique": "exact first-2-second visual + audio hook pattern",\n'
            '  "editing_pacing": "cut rhythm, camera movement, and transition style",\n'
            '  "effects_detected": ["1-4 closest matching effects from Available FX"],\n'
            '  "caption_style": "closest style from Available Caption styles",\n'
            '  "color_grade": "warm_golden | teal_orange | moody_film | vibrant_pop | none",\n'
            '  "voice_style": "single_narrator | multi_voice_drama | raw_dialogue | music_only",\n'
            '  "music_mood": "romantic_warm | cozy_lofi | emotional_piano | playful_quirky | dramatic_twist",\n'
            '  "takeaway": "1 concrete editing rule to test in our Lab",\n'
            '  "code_upgrade_idea": "optional new visual/audio feature we could build in code if not in Available FX"\n'
            "}\n"
        )

        def _analyze_with_key(active_key: str) -> dict[str, Any]:
            client = genai.Client(api_key=active_key.strip())
            video_bytes = sample_path.read_bytes()
            last_exc: Optional[Exception] = None
            for m in _LAB_MODELS:
                try:
                    resp = client.models.generate_content(
                        model=m,
                        contents=[
                            types.Part.from_bytes(data=video_bytes, mime_type="video/mp4"),
                            prompt,
                        ],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.35,
                        ),
                    )
                    parsed = _parse_json_safe(resp.text or "")
                    if parsed:
                        parsed["model"] = m
                        return parsed
                except Exception as exc:
                    last_exc = exc
            raise RuntimeError(f"Reference video analysis failed: {last_exc}")

        parsed = await asyncio.to_thread(run_with_gemini_keys, _analyze_with_key)

        entry = {
            "id": uuid.uuid4().hex[:10],
            "url": clean_url,
            "title": title,
            "analyzed_at": datetime.now(timezone.utc).isoformat(),
            "hook_technique": str(parsed.get("hook_technique") or ""),
            "editing_pacing": str(parsed.get("editing_pacing") or ""),
            "effects_detected": [e for e in (parsed.get("effects_detected") or []) if e in _ALL_FX],
            "caption_style": str(parsed.get("caption_style") or "hormozi")
            if str(parsed.get("caption_style") or "") in _ALL_CAP_STYLES
            else "hormozi",
            "color_grade": str(parsed.get("color_grade") or "none"),
            "voice_style": str(parsed.get("voice_style") or ""),
            "music_mood": str(parsed.get("music_mood") or ""),
            "takeaway": str(parsed.get("takeaway") or ""),
            "code_upgrade_idea": str(parsed.get("code_upgrade_idea") or ""),
        }

        state = _load_lab_state()
        refs: list[dict[str, Any]] = state.setdefault("reference_learnings", [])
        refs.insert(0, entry)
        state["reference_learnings"] = refs[:20]

        if apply_to_lab_rules:
            staged = state["staged_rules"]
            drops = set(staged.get("drop_effects") or [])
            boosts = list(staged.get("boost_effects") or [])
            for fx in entry["effects_detected"]:
                if fx not in drops and fx not in boosts:
                    boosts.insert(0, fx)
            staged["boost_effects"] = boosts[:6]
            if entry["caption_style"] in _ALL_CAP_STYLES:
                staged["preferred_caption_style"] = entry["caption_style"]
            if entry["takeaway"]:
                notes = list(staged.get("notes") or [])
                notes.insert(0, entry["takeaway"][:160])
                staged["notes"] = notes[:8]

        _save_lab_state(state)
        return {"entry": entry, "state": get_lab_state()}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _find_sample_library_video() -> Optional[Path]:
    """Pick an available local video in the library or videos dir for Lab sandbox test rendering."""
    candidates: list[Path] = []
    lib_root = _data_dir() / "local_library"
    for root in (lib_root, Path(settings.VIDEOS_DIR)):
        if root.is_dir():
            for p in root.rglob("*.mp4"):
                if "preview" not in p.name.lower() and p.stat().st_size > 100_000:
                    candidates.append(p)
                    if len(candidates) >= 15:
                        break
    return candidates[0] if candidates else None


async def run_lab_test_render(session: Any, video_path: Optional[str] = None) -> dict[str, Any]:
    """Render a sandboxed Lab preview video using staged Lab rules without touching Auto-Pilot."""
    src = Path(video_path) if video_path else _find_sample_library_video()
    if not src or not src.is_file():
        raise FileNotFoundError("No local .mp4 video found to test-render in Lab. Provide a video_path or add clips to the library.")

    state = _load_lab_state()
    staged = state["staged_rules"]
    drops = set(staged.get("drop_effects") or [])
    boosts = [e for e in (staged.get("boost_effects") or []) if e in _ALL_FX and e not in drops]
    enabled = boosts if boosts else [e for e in ("zoom_in", "zoom_out", "bloom", "punch_in") if e not in drops]

    learning_ctx = build_learning_context(session)
    if staged.get("notes"):
        learning_ctx += "\nLAB SANDBOX RULES:\n" + "\n".join(f"- {n}" for n in staged["notes"][:4])

    duration = float(probe_video_info(str(src)).get("duration") or 15.0)
    edl = await generate_edit_plan(
        video_path=str(src),
        ig_caption="Lab sandbox test edit",
        vibe=staged.get("preferred_vibe") or "auto",
        api_key=settings.GEMINI_API_KEY,
        enabled_effects=enabled,
        learning_context=learning_ctx,
    )
    cap_style = staged.get("preferred_caption_style") or "auto"
    cap_res = await generate_video_captions(
        video_path=str(src),
        duration=duration,
        api_key=settings.GEMINI_API_KEY,
        mode="romanized",
        style=cap_style,
        learning_context=learning_ctx,
    )
    if cap_res.get("captions"):
        edl["captions"] = cap_res["captions"]
        edl["caption_style"] = cap_res.get("style", "hormozi")
    edl["subscribe_cta"] = True
    edl["render_hook_banner"] = False

    out_name = f"lab_test_{uuid.uuid4().hex[:8]}.mp4"
    out_path = _lab_previews_dir() / out_name
    await render_ai_effects(input_path=str(src), output_path=str(out_path), edl=edl)

    staged["tested_count"] = int(staged.get("tested_count", 0)) + 1
    renders = state.setdefault("test_renders", [])
    renders.insert(0, {
        "id": uuid.uuid4().hex[:8],
        "filename": out_name,
        "media_url": f"/api/lab/media/preview/{out_name}",
        "source_name": src.name,
        "effects_used": [s.get("effect") for s in (edl.get("segments") or []) if s.get("effect")],
        "caption_style": edl.get("caption_style", "hormozi"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    state["test_renders"] = renders[:10]
    _save_lab_state(state)
    return {"render": renders[0], "state": get_lab_state()}


# ---------------------------------------------------------------------------
# Ghibli Drama / Multi-Voice Movie Studio
# ---------------------------------------------------------------------------

async def generate_drama_script(
    topic: str,
    language: NarratorLanguage = "telugu",
    duration_sec: int = 35,
) -> dict[str, Any]:
    """Generate a multi-character Ghibli/cinema dialogue script (drama with voices, not plain narration)."""
    lang_label = {"telugu": "Telugu (spoken conversational)", "hindi": "Hindi", "english": "English"}.get(language, "Telugu")
    target_lines = max(4, min(10, round(duration_sec / 5)))
    prompt = (
        "You are a Studio Ghibli / indie anime drama screenwriter.\n"
        f"Write an emotional, movie-like mini-drama scene in {lang_label} with 2-3 distinct speaking roles "
        "(e.g., Character A, Character B, and optional Inner Thought) — NOT a generic narrator summarizing.\n"
        f"Story/scene idea: {topic}\n"
        f"Target length: ~{duration_sec}s ({target_lines} dialogue turns).\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "title": "short poetic YouTube Shorts title",\n'
        '  "music_mood": "romantic_warm | cozy_lofi | emotional_piano | playful_quirky | dramatic_twist",\n'
        '  "lines": [\n'
        '    {\n'
        '      "speaker": "Aarav | Meera | Inner Voice",\n'
        '      "voice_profile": "cute_female | warm_female | male",\n'
        '      "emotion": "softly smiling | hesitant | excited | emotional",\n'
        '      "text": "dialogue line in target language (native or clean conversational)",\n'
        '      "caption_text": "romanized or crisp subtitle text (5-12 words)",\n'
        '      "pause_after_sec": 0.35\n'
        "    }\n"
        "  ]\n"
        "}\n"
    )

    def _call_with_key(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        last_exc: Optional[Exception] = None
        for m in _LAB_MODELS:
            try:
                resp = client.models.generate_content(
                    model=m,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.75,
                    ),
                )
                parsed = _parse_json_safe(resp.text or "")
                if parsed.get("lines"):
                    return parsed
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"Drama script generation failed: {last_exc}")

    parsed = await asyncio.to_thread(run_with_gemini_keys, _call_with_key)
    valid_profiles = {"cute_female", "warm_female", "male"}
    clean_lines = []
    for ln in parsed.get("lines") or []:
        prof = str(ln.get("voice_profile") or "cute_female")
        if prof not in valid_profiles:
            prof = "cute_female"
        text = str(ln.get("text") or "").strip()
        if not text:
            continue
        clean_lines.append({
            "speaker": str(ln.get("speaker") or "Character")[:24],
            "voice_profile": prof,
            "emotion": str(ln.get("emotion") or "warm")[:30],
            "text": text,
            "caption_text": str(ln.get("caption_text") or text)[:90],
            "pause_after_sec": max(0.15, min(1.2, float(ln.get("pause_after_sec") or 0.35))),
        })
    return {
        "title": str(parsed.get("title") or topic)[:90],
        "music_mood": str(parsed.get("music_mood") or "emotional_piano"),
        "language": language,
        "lines": clean_lines,
    }


async def _synthesize_drama_line(
    text: str,
    emotion: str,
    voice_profile: VoiceProfile,
    language: NarratorLanguage,
    out_wav: Path,
) -> str:
    """Synthesize a single character dialogue line via Gemini TTS with Edge-TTS fallback."""
    gemini_voice = GEMINI_TTS_VOICES.get(voice_profile, "Aoede")
    tts_prompt = f"Act this movie dialogue line in a {emotion} tone:\n{text}"
    try:
        def _call_tts(active_key: str) -> bytes:
            client = genai.Client(api_key=active_key.strip())
            resp = client.models.generate_content(
                model="gemini-2.5-flash-preview-tts",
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
            for cand in resp.candidates or []:
                for part in (cand.content.parts if cand.content else []):
                    if getattr(part, "inline_data", None) and part.inline_data.data:
                        return bytes(part.inline_data.data)
            raise RuntimeError("Empty TTS audio")

        pcm_bytes = await asyncio.to_thread(run_with_gemini_keys, _call_tts)
        await asyncio.to_thread(_write_pcm_wav, pcm_bytes, out_wav, 24000)
        return f"{gemini_voice} (Gemini)"
    except Exception as exc:
        logger.warning("Gemini Drama TTS fallback to Edge-TTS: %s", exc)
        import edge_tts
        edge_voice, edge_rate, edge_pitch = EDGE_FALLBACK_VOICES[language][voice_profile]
        tmp_mp3 = out_wav.with_suffix(".mp3")
        comm = edge_tts.Communicate(text, voice=edge_voice, rate=edge_rate, pitch=edge_pitch)
        await comm.save(str(tmp_mp3))
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(tmp_mp3), "-ar", "24000", "-ac", "1", str(out_wav)],
            capture_output=True,
            timeout=30,
            **no_window_kwargs(),
        )
        return f"{edge_voice} (Edge)"


async def render_drama_movie(
    *,
    title: str,
    lines: list[dict[str, Any]],
    language: NarratorLanguage = "telugu",
    music_mood: str = "emotional_piano",
    source_video_path: Optional[str] = None,
    output_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Render a multi-voice Ghibli Drama video with BGM + subtitles into the dedicated Drama path."""
    if not lines:
        raise ValueError("Drama script must contain at least one dialogue line.")

    state = _load_lab_state()
    dest_dir = Path(output_dir.strip()) if (output_dir and output_dir.strip()) else Path(state.get("drama_output_dir") or _default_drama_dir())
    dest_dir.mkdir(parents=True, exist_ok=True)
    if output_dir and output_dir.strip():
        state["drama_output_dir"] = str(dest_dir)

    tmp_dir = Path(tempfile.mkdtemp(prefix="drama_render_"))
    try:
        concat_inputs: list[Path] = []
        word_timings: list[dict[str, Any]] = []
        voices_used: set[str] = set()
        cursor_sec = 0.25

        # Leading 0.25s breath silence
        lead_wav = tmp_dir / "lead_silence.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "0.25", str(lead_wav)],
            capture_output=True,
            timeout=15,
            **no_window_kwargs(),
        )
        concat_inputs.append(lead_wav)

        for idx, ln in enumerate(lines):
            prof: VoiceProfile = ln.get("voice_profile") if ln.get("voice_profile") in {"cute_female", "warm_female", "male"} else "cute_female"
            line_wav = tmp_dir / f"line_{idx:02d}.wav"
            used = await _synthesize_drama_line(
                str(ln.get("text") or ""),
                str(ln.get("emotion") or "warm"),
                prof,
                language,
                line_wav,
            )
            voices_used.add(f"{ln.get('speaker', 'Char')}: {used}")
            dur = await asyncio.to_thread(_get_audio_duration, line_wav)
            concat_inputs.append(line_wav)

            cap_txt = f"{ln.get('speaker', '')}: {ln.get('caption_text') or ln.get('text', '')}".strip()
            word_timings.extend(_build_weighted_word_timings(cap_txt.split(), cursor_sec, max(0.8, dur)))
            cursor_sec += dur

            pause_sec = max(0.15, min(1.2, float(ln.get("pause_after_sec") or 0.35)))
            pause_wav = tmp_dir / f"pause_{idx:02d}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", f"{pause_sec:.2f}", str(pause_wav)],
                capture_output=True,
                timeout=15,
                **no_window_kwargs(),
            )
            concat_inputs.append(pause_wav)
            cursor_sec += pause_sec

        # Merge dialogue track
        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in concat_inputs), encoding="utf-8")
        dialogue_wav = tmp_dir / "dialogue_full.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(dialogue_wav)],
            capture_output=True,
            timeout=60,
            **no_window_kwargs(),
        )
        total_dur = max(6.0, cursor_sec + 0.5)

        # Pick visual base: provided video, library sample, or dreamy Ghibli gradient canvas
        base_video = Path(source_video_path) if (source_video_path and Path(source_video_path).is_file()) else _find_sample_library_video()
        visual_src = tmp_dir / "visual_base.mp4"
        if base_video and base_video.is_file():
            subprocess.run(
                [
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(base_video),
                    "-t", f"{total_dur:.2f}", "-an",
                    "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,eq=saturation=1.12:brightness=0.02",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    str(visual_src),
                ],
                capture_output=True,
                timeout=120,
                **no_window_kwargs(),
            )
        else:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi",
                    "-i", f"color=c=#2a1829:s=1080x1920:d={total_dur:.2f}:r=30",
                    "-vf", "geq=r='48+28*sin(Y/280+T*0.4)':g='28+22*cos(X/320+T*0.3)':b='58+35*sin((X+Y)/400+T*0.5)'",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                    str(visual_src),
                ],
                capture_output=True,
                timeout=120,
                **no_window_kwargs(),
            )

        ass_path = tmp_dir / "drama_subs.ass"
        _build_ass_subtitles(word_timings, ass_path, width=1080, height=1920, max_words_per_line=5)
        bgm_path = await asyncio.to_thread(_ensure_soft_bgm_track)

        safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", title).strip("_")[:36] or "ghibli_drama"
        out_name = f"{safe_slug}_{uuid.uuid4().hex[:6]}.mp4"
        out_path = dest_dir / out_name

        ass_escaped = ass_path.as_posix().replace(":", "\\:")
        cmd = ["ffmpeg", "-y", "-i", str(visual_src), "-i", str(dialogue_wav)]
        if bgm_path and bgm_path.is_file():
            cmd.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
            filter_complex = (
                f"[0:v]subtitles='{ass_escaped}'[vout];"
                f"[1:a]aresample=44100,volume=1.15[voice];"
                f"[2:a]aresample=44100,atrim=0:{total_dur:.2f},volume=0.18[bgm];"
                f"[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )
        else:
            filter_complex = f"[0:v]subtitles='{ass_escaped}'[vout];[1:a]aresample=44100,volume=1.15[aout]"

        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-t", f"{total_dur:.2f}",
            str(out_path),
        ])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, **no_window_kwargs())
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(f"Drama FFmpeg render failed: {proc.stderr[-300:]}")

        entry = {
            "id": uuid.uuid4().hex[:8],
            "title": title,
            "filename": out_name,
            "output_path": str(out_path),
            "media_url": f"/api/lab/media/drama/{out_name}",
            "language": language,
            "music_mood": music_mood,
            "duration_sec": round(total_dur, 1),
            "voices_used": sorted(voices_used),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "queued_to_yt": False,
        }
        renders = state.setdefault("drama_renders", [])
        renders.insert(0, entry)
        state["drama_renders"] = renders[:20]
        _save_lab_state(state)
        return {"drama": entry, "state": get_lab_state()}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def queue_drama_to_youtube(drama_id: str) -> dict[str, Any]:
    """Copy a rendered Drama Studio video into the YouTube 2D Auto-Pilot folder and sync the queue."""
    from app.services.local_library import library_dir
    from app.services.scheduler import sync_autopilot_library

    state = _load_lab_state()
    renders = state.get("drama_renders") or []
    target = next((r for r in renders if r.get("id") == drama_id), None)
    if not target:
        raise FileNotFoundError(f"Drama render '{drama_id}' not found.")
    src = Path(str(target.get("output_path") or ""))
    if not src.is_file():
        raise FileNotFoundError(f"Drama video file missing on disk: {src}")

    yt_dir = library_dir() / "youtube_2d"
    yt_dir.mkdir(parents=True, exist_ok=True)
    dest = yt_dir / src.name
    if not dest.exists():
        shutil.copy2(src, dest)

    added = sync_autopilot_library()
    target["queued_to_yt"] = True
    target["yt_library_path"] = str(dest)
    _save_lab_state(state)
    return {"queued": True, "added_to_queue": added, "drama": target, "state": get_lab_state()}


LAB_VOICE_PRESETS: dict[str, list[dict[str, str]]] = {
    "english": [
        {"id": "gemini:Leda", "label": "Leda (Gemini Cute Female)"},
        {"id": "gemini:Aoede", "label": "Aoede (Gemini Warm Female)"},
        {"id": "gemini:Puck", "label": "Puck (Gemini Expressive Male)"},
        {"id": "en-US-AndrewNeural", "label": "Andrew (Edge US Male)"},
        {"id": "en-US-AriaNeural", "label": "Aria (Edge US Female)"},
    ],
    "hindi": [
        {"id": "gemini:Leda", "label": "Leda (Gemini Cute Female)"},
        {"id": "gemini:Aoede", "label": "Aoede (Gemini Warm Female)"},
        {"id": "gemini:Puck", "label": "Puck (Gemini Expressive Male)"},
        {"id": "hi-IN-SwaraNeural", "label": "Swara (Edge Hindi Female)"},
        {"id": "hi-IN-MadhurNeural", "label": "Madhur (Edge Hindi Male)"},
    ],
    "telugu": [
        {"id": "gemini:Leda", "label": "Leda (Gemini Cute Female)"},
        {"id": "gemini:Aoede", "label": "Aoede (Gemini Warm Female)"},
        {"id": "gemini:Puck", "label": "Puck (Gemini Expressive Male)"},
        {"id": "te-IN-ShrutiNeural", "label": "Shruti (Edge Telugu Female)"},
        {"id": "te-IN-MohanNeural", "label": "Mohan (Edge Telugu Male)"},
    ],
}


async def generate_or_edit_youtube_script(
    topic: str = "",
    language: str = "english",
    duration_sec: int = 35,
    current_script: str = "",
    edit_instruction: str = "",
    beats: Optional[list[dict[str, Any]]] = None,
    tone: str = "storytelling",
) -> dict[str, Any]:
    """Generate a new YouTube Shorts script or refine/edit an existing one while preserving scene beats."""
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )
    from app.services.hook_formulas import format_hook_prompt_guide, humanize_text
    from app.services.narrator import (
        LANGUAGE_PROMPTS,
        TONE_HINTS,
        WORDS_PER_SEC_BY_LANG,
        _strip_emojis,
        _strip_wrong_script,
        _trim_beat_to_word_budget,
    )

    if not get_gemini_keys():
        raise RuntimeError("No Gemini API key configured in Settings / backend/.env.")
    lang_key = language if language in LANGUAGE_PROMPTS else "english"
    lang_cfg = LANGUAGE_PROMPTS[lang_key]  # type: ignore[index]
    tone_hint = TONE_HINTS.get(tone, TONE_HINTS["storytelling"])  # type: ignore[arg-type]
    lang_label = {"english": "English", "hindi": "Hindi (natural Devanagari)", "telugu": "Telugu (natural spoken Telugu)"}.get(lang_key, lang_key)
    wps = WORDS_PER_SEC_BY_LANG.get(lang_key, 2.0)  # type: ignore[arg-type]
    approx_words = max(20, round(duration_sec * wps))
    hook_guide = format_hook_prompt_guide()

    has_beats = bool(beats and len(beats) >= 2)
    if current_script.strip() and edit_instruction.strip() and has_beats:
        scene_lines = []
        for b in beats or []:
            s_t = float(b.get("start_sec") or 0.0)
            e_t = float(b.get("end_sec") or (s_t + 6.0))
            s_dur = max(2.0, e_t - s_t)
            w_est = max(4, round(s_dur * wps))
            w_max = max(w_est + 2, round(s_dur * (wps * 1.15)))
            scene_lines.append(
                f"- Beat {b.get('beat')} ({s_t:.1f}s -> {e_t:.1f}s, {s_dur:.1f}s): ~{w_est}w (MAX {w_max}w) | "
                f"visual: {b.get('visual_summary') or ''} | emotion: {b.get('emotion') or 'warm_cozy'}"
            )
        prompt = (
            f"You are an expert viral YouTube storyteller & script editor.\n"
            f"Edit the scene-synced script below according to the user's instruction while KEEPING every beat synced to its exact scene timestamps and word budget.\n\n"
            f"USER EDIT INSTRUCTION: {edit_instruction.strip()}\n"
            f"LANGUAGE & PERSONA: {lang_label}. {lang_cfg['persona']}\n"
            f"TONE: {tone_hint}\n\n"
            f"SCENE TIMELINE ({len(beats or [])} beats):\n" + "\n".join(scene_lines) + "\n\n"
            f"CURRENT BEATS JSON:\n{json.dumps({'beats': beats}, ensure_ascii=False)}\n\n"
            "RULES:\n"
            f"- Output EXACTLY {len(beats or [])} beats with the exact same `beat`, `start_sec`, `end_sec`.\n"
            "- Keep each beat's `narration` purely spoken words in target language (ZERO emojis, ZERO foreign script, ZERO stage directions).\n"
            "- Respect each beat's word budget so voice stays locked to video length.\n"
            "- Update `emotion` (`cute_excited`, `playful_funny`, `surprised_gasp`, `warm_cozy`, `sweet_emotional`, `curious_suspense`, `gentle_calm`) if the edit changes the feeling.\n"
            "Return ONLY valid JSON: {\"hook\": \"...\", \"beats\": [...]}"
        )
    elif current_script.strip() and edit_instruction.strip():
        prompt = (
            f"You are a viral YouTube Shorts storyteller & script editor.\n"
            f"Here is the user's current script:\n\"\"\"\n{current_script.strip()}\n\"\"\"\n\n"
            f"Apply this edit instruction: {edit_instruction.strip()}\n"
            f"Language & Persona: {lang_label}. {lang_cfg['persona']}\n"
            f"Tone: {tone_hint}\n"
            f"Target length: ~{approx_words} words ({duration_sec}s at ~{wps:.2f} words/sec).\n"
            f"Write pure spoken words ONLY (ZERO emojis, ZERO stage directions).\n"
            f"Return ONLY JSON: {{\"script\": \"...\", \"hook\": \"first 1-sentence hook\"}}"
        )
    else:
        prompt = (
            f"You are a viral YouTube Shorts storyteller & scriptwriter.\n"
            f"Write an addictive, spoken-word YouTube Shorts voiceover script about:\n{topic.strip() or 'An intriguing everyday story'}\n"
            f"Language & Persona: {lang_label}. {lang_cfg['persona']}\n"
            f"Tone: {tone_hint}\n"
            f"Target length: ~{approx_words} words ({duration_sec}s at ~{wps:.2f} words/sec).\n"
            f"{hook_guide}\n\n"
            f"Start with a scroll-stopping hook in sentence 1, keep sentences crisp and expressive, and land a memorable emotional/witty payoff.\n"
            f"Write pure spoken words ONLY (ZERO emojis, ZERO stage directions).\n"
            f"Return ONLY JSON: {{\"script\": \"...\", \"hook\": \"first 1-sentence hook\"}}"
        )

    def _run_script(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        last_err: Exception | None = None
        for model_name in _LAB_MODELS:
            if is_model_exhausted_today(active_key, model_name):
                continue
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[prompt],
                    config=_make_json_config(model_name),
                )
                parsed = _parse_json_safe(getattr(resp, "text", "") or "")
                if has_beats and isinstance(parsed, dict) and parsed.get("beats"):
                    raw_b = list(parsed.get("beats") or [])
                    rebuilt: list[dict[str, Any]] = []
                    for idx, orig_b in enumerate(beats or []):
                        nb = raw_b[idx] if idx < len(raw_b) and isinstance(raw_b[idx], dict) else {}
                        s_t = float(orig_b.get("start_sec") or 0.0)
                        e_t = float(orig_b.get("end_sec") or (s_t + 6.0))
                        s_dur = max(2.0, e_t - s_t)
                        strict_max = max(6, round(s_dur * (wps * 1.18)))
                        narr = _strip_wrong_script(_strip_emojis(str(nb.get("narration") or orig_b.get("narration") or "")), lang_key)  # type: ignore[arg-type]
                        if lang_key == "english":
                            narr = humanize_text(narr)
                        if len(narr.split()) > strict_max + 2:
                            narr = _trim_beat_to_word_budget(narr, strict_max)
                        rebuilt.append({
                            **orig_b,
                            "beat": int(orig_b.get("beat") or (idx + 1)),
                            "start_sec": s_t,
                            "end_sec": e_t,
                            "characters": str(nb.get("characters") or orig_b.get("characters") or "").strip(),
                            "emotion": str(nb.get("emotion") or orig_b.get("emotion") or "warm_cozy").strip(),
                            "visual_summary": str(nb.get("visual_summary") or orig_b.get("visual_summary") or "").strip(),
                            "narration": narr,
                            "word_count": len(narr.split()),
                        })
                    full_text = "\n\n".join(b["narration"] for b in rebuilt if b["narration"]).strip()
                    if full_text:
                        record_gemini_usage(active_key, model_name, kind="script")
                        return {
                            "script": full_text,
                            "hook": _strip_emojis(str(parsed.get("hook") or rebuilt[0]["narration"])).strip(),
                            "beats": rebuilt,
                            "model_used": model_name,
                            "api_key_label": get_key_slot_label(active_key),
                        }
                script_out = _strip_wrong_script(_strip_emojis(str(parsed.get("script") or "")), lang_key)  # type: ignore[arg-type]
                if lang_key == "english":
                    script_out = humanize_text(script_out)
                if script_out:
                    record_gemini_usage(active_key, model_name, kind="script")
                    return {
                        "script": script_out,
                        "hook": _strip_emojis(str(parsed.get("hook") or "")).strip(),
                        "model_used": model_name,
                        "api_key_label": get_key_slot_label(active_key),
                    }
            except Exception as exc:
                last_err = exc
                if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc).upper():
                    record_gemini_usage(active_key, model_name, kind="script", exhausted=True)
                continue
        raise RuntimeError(f"Script generation failed: {last_err}")

    return await asyncio.to_thread(run_with_gemini_keys, _run_script)


_LAB_GEMINI_TTS_MODELS = (
    "gemini-2.5-flash-preview-tts",
    "gemini-3.1-flash-tts-preview",
)
_LAB_EDGE_FALLBACK_BY_LANG = {
    "english": "en-US-AriaNeural",
    "hindi": "hi-IN-SwaraNeural",
    "telugu": "te-IN-ShrutiNeural",
}


def _make_json_config(model_name: str, temperature: Optional[float] = None, thinking_budget: Optional[int] = None) -> types.GenerateContentConfig:
    """Build GenerateContentConfig safely (skip thinking_config on flash-lite models that reject it)."""
    kwargs: dict[str, Any] = {"response_mime_type": "application/json"}
    if temperature is not None:
        kwargs["temperature"] = temperature
    if thinking_budget is not None and "lite" not in model_name.lower():
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=thinking_budget)
    return types.GenerateContentConfig(**kwargs)


def _build_atempo_chain(tempo: float) -> list[str]:
    """Build valid FFmpeg atempo filter chain (each stage within [0.5, 2.0])."""
    t = max(0.5, min(2.0, float(tempo)))
    if abs(t - 1.0) < 0.005:
        return []
    return [f"atempo={t:.4f}"]


_WHISPER_MODEL_CACHE: Any = None


def _get_whisper_model() -> Any:
    """Lazy-load and cache faster-whisper 'tiny' (int8 CPU) for fast exact speech timestamping."""
    global _WHISPER_MODEL_CACHE
    if _WHISPER_MODEL_CACHE is None:
        from faster_whisper import WhisperModel

        _WHISPER_MODEL_CACHE = WhisperModel("tiny", device="cpu", compute_type="int8")
    return _WHISPER_MODEL_CACHE


def _whisper_chapter_splits(
    audio_path: Path,
    beats: list[dict[str, Any]],
    total_samples: int,
    sr: int,
) -> Optional[list[int]]:
    """Use faster-whisper + Silero VAD to find exact spoken segment boundaries for each chapter."""
    if len(beats) < 2:
        return None
    try:
        import wave
        import numpy as np

        # Decode WAV directly to 16kHz float32 numpy array (bypasses PyAV av.open metadata_errors bug)
        if audio_path.suffix.lower() == ".wav":
            with wave.open(str(audio_path), "rb") as wf:
                in_sr = wf.getframerate()
                pcm_raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                if wf.getnchannels() > 1:
                    pcm_raw = pcm_raw.reshape(-1, wf.getnchannels()).mean(axis=1)
        else:
            dec = subprocess.run(
                ["ffmpeg", "-y", "-i", str(audio_path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                stdin=subprocess.DEVNULL, capture_output=True, **no_window_kwargs(),
            )
            if dec.returncode != 0 or not dec.stdout:
                return None
            in_sr = 16000
            pcm_raw = np.frombuffer(dec.stdout, dtype=np.int16).astype(np.float32) / 32768.0

        if len(pcm_raw) == 0:
            return None
        if in_sr != 16000:
            new_len = max(1, int(round(len(pcm_raw) * 16000.0 / float(in_sr))))
            audio_16k = np.interp(
                np.linspace(0.0, len(pcm_raw) - 1, new_len, dtype=np.float32),
                np.arange(len(pcm_raw), dtype=np.float32),
                pcm_raw,
            ).astype(np.float32)
        else:
            audio_16k = pcm_raw.astype(np.float32)

        model = _get_whisper_model()
        segs_iter, _info = model.transcribe(
            audio_16k,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 180},
            word_timestamps=True,
        )
        words_ts: list[tuple[float, float, str]] = []
        for seg in segs_iter:
            if getattr(seg, "words", None):
                for w in seg.words:
                    words_ts.append((float(w.start), float(w.end), str(w.word or "")))
            else:
                words_ts.append((float(seg.start), float(seg.end), str(seg.text or "")))
        if len(words_ts) < len(beats):
            return None

        # Map each chapter's proportional character/word weight onto actual Whisper word timestamps
        char_counts = [max(1, len(str(b.get("narration") or "").strip())) for b in beats]
        tot_chars = sum(char_counts)
        whisper_chars = [max(1, len(w[2].strip())) for w in words_ts]
        tot_w_chars = sum(whisper_chars)

        splits: list[int] = [0]
        cum_target = 0
        w_idx = 0
        w_cum = 0
        for i in range(len(beats) - 1):
            cum_target += char_counts[i]
            target_frac = cum_target / float(tot_chars)
            while w_idx < len(words_ts) - 1 and (w_cum / float(tot_w_chars)) < target_frac:
                w_cum += whisper_chars[w_idx]
                w_idx += 1
            # Split cleanly at the midpoint between word[w_idx-1].end and word[w_idx].start
            prev_end = words_ts[max(0, w_idx - 1)][1]
            next_start = words_ts[min(len(words_ts) - 1, w_idx)][0]
            mid_sec = (prev_end + max(prev_end, next_start)) / 2.0
            sample_pt = max(splits[-1] + int(0.45 * sr), min(total_samples - int(0.45 * sr), int(mid_sec * sr)))
            splits.append(sample_pt)
        splits.append(total_samples)
        return splits
    except Exception as exc:
        logger.warning("Whisper chapter split fallback to RMS valleys: %s", exc)
        return None


def _extract_scene_keyframes(video_path: Path, scenes: list[dict[str, Any]]) -> list[tuple[dict[str, Any], bytes]]:
    """Extract a lightweight JPEG middle keyframe for each detected chapter."""
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    out: list[tuple[dict[str, Any], bytes]] = []
    try:
        for s in scenes:
            mid_sec = (float(s["start_sec"]) + float(s["end_sec"])) / 2.0
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(mid_sec * fps)))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            if w > 360:
                nh = max(2, int(h * (360.0 / w)))
                frame = cv2.resize(frame, (360, nh), interpolation=cv2.INTER_AREA)
            ok_jpg, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
            if ok_jpg:
                out.append((s, buf.tobytes()))
    finally:
        cap.release()
    return out


def _tighten_long_pauses(
    audio_path: Path,
    out_wav: Path,
    max_pause_sec: float = 0.36,
    keep_breath_sec: float = 0.18,
) -> tuple[bool, float]:
    """Compress any awkward long silent gaps (> max_pause_sec) down to a natural human breath with click-free crossfades."""
    import wave
    import numpy as np
    from app.services.media_tools import ensure_ffmpeg_on_path

    ensure_ffmpeg_on_path()
    if shutil.which("ffmpeg") is None:
        return False, 0.0

    sr = 24000
    dec = subprocess.run(
        ["ffmpeg", "-y", "-i", str(audio_path), "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        **no_window_kwargs(),
    )
    if dec.returncode != 0 or not dec.stdout:
        return False, 0.0

    pcm = np.frombuffer(dec.stdout, dtype=np.int16)
    total_samples = len(pcm)
    if total_samples < sr // 2:
        return False, 0.0

    hop = 480  # 20ms frames at 24kHz
    n_frames = total_samples // hop
    if n_frames < 10:
        return False, 0.0

    frames = pcm[: n_frames * hop].reshape(n_frames, hop).astype(np.float32)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    # Dynamic quiet threshold calibrated to speech level
    speech_p75 = float(np.percentile(rms, 75))
    quiet_thresh = max(130.0, min(420.0, speech_p75 * 0.09))
    is_quiet = rms < quiet_thresh

    # Trim leading & trailing dead silence first
    active_frames = np.where(~is_quiet)[0]
    if len(active_frames) == 0:
        return False, 0.0
    lead_f = max(0, int(active_frames[0]) - 3)      # 60ms lead-in
    tail_f = min(n_frames, int(active_frames[-1]) + 7)  # 140ms tail

    max_pause_frames = max(6, int(round(max_pause_sec / 0.02)))
    keep_frames = max(4, int(round(keep_breath_sec / 0.02)))
    half_keep_samples = (keep_frames * hop) // 2
    xfade = int(0.012 * sr)  # 12ms cosine crossfade

    chunks: list[np.ndarray] = []
    pos = lead_f
    fi = lead_f
    while fi < tail_f:
        if is_quiet[fi]:
            run_start = fi
            while fi < tail_f and is_quiet[fi]:
                fi += 1
            run_len = fi - run_start
            if run_len > max_pause_frames:
                # Emit audio up to start of pause + first half of kept breath
                cut_left = min(total_samples, run_start * hop + half_keep_samples)
                if cut_left > pos * hop:
                    chunks.append(pcm[pos * hop : cut_left].astype(np.float32))
                # Resume from end of pause minus second half of kept breath
                cut_right = max(cut_left, fi * hop - half_keep_samples)
                pos = cut_right // hop
                # Store exact start offset by emitting the bridge slice directly if needed
                if cut_right < fi * hop:
                    chunks.append(pcm[cut_right : fi * hop].astype(np.float32))
                    pos = fi
        else:
            fi += 1

    if pos * hop < tail_f * hop:
        chunks.append(pcm[pos * hop : tail_f * hop].astype(np.float32))

    if not chunks:
        return False, 0.0

    # Stitch chunks with 12ms cosine crossfade so cuts are 100% inaudible
    out_parts: list[np.ndarray] = [chunks[0]]
    for nxt in chunks[1:]:
        prev = out_parts[-1]
        if len(prev) > xfade * 2 and len(nxt) > xfade * 2:
            fade_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, xfade, dtype=np.float32)))
            fade_in = 1.0 - fade_out
            blended = prev[-xfade:] * fade_out + nxt[:xfade] * fade_in
            out_parts[-1] = prev[:-xfade]
            out_parts.append(blended)
            out_parts.append(nxt[xfade:])
        else:
            out_parts.append(nxt)

    stitched = np.clip(np.concatenate(out_parts), -32768.0, 32767.0).astype(np.int16)

    # Measure resulting max silence gap for verification/telemetry
    n_out_f = len(stitched) // hop
    max_gap_s = 0.0
    if n_out_f > 0:
        out_rms = np.sqrt(np.mean(stitched[: n_out_f * hop].reshape(n_out_f, hop).astype(np.float32) ** 2, axis=1))
        cur = 0
        best_run = 0
        for q in (out_rms < quiet_thresh):
            if q:
                cur += 1
                if cur > best_run:
                    best_run = cur
            else:
                cur = 0
        max_gap_s = round(best_run * 0.02, 2)

    with wave.open(str(out_wav), "wb") as wf_final:
        wf_final.setnchannels(1)
        wf_final.setsampwidth(2)
        wf_final.setframerate(sr)
        wf_final.writeframes(stitched.tobytes())
    return out_wav.is_file(), max_gap_s


def _build_leda_tts_prompt(
    clean_text: str,
    gemini_voice: str,
    language: str,
    cuteness: int,
    beats: Optional[list[dict[str, Any]]] = None,
) -> str:
    """Build an expressive vocal-acting director prompt for continuous, gap-free Gemini Native TTS (especially Leda)."""
    lang_style = {
        "telugu": "natural, sweet, conversational spoken Telugu with soft melodic Telugu cadence",
        "hindi": "natural, sweet, conversational spoken Hindi with playful expressive warmth",
        "english": "natural, expressive, bright conversational English storytelling",
    }.get(language, "natural expressive storytelling")

    if gemini_voice == "Leda":
        if cuteness >= 20:
            persona = (
                "You are Leda — an ultra-cute, bubbly, adorable, bright-smiling young female storyteller "
                "chatting excitedly with her best friend. Keep your voice sweet, light, warm, gently airy, "
                "with playful melodic lilt, a genuine cheerful smile in every phrase, bright curiosity on hooks, "
                "and soft affectionate tenderness on emotional lines — 100% natural human charm, NEVER robotic or cartoonish."
            )
        elif cuteness >= 5:
            persona = (
                "You are Leda — a sweet, cute, warm, expressive young female storyteller sharing a personal story "
                "with a genuine smile in your voice. Sound lively, natural, affectionate, and deeply human with smooth "
                "emotional ups and downs."
            )
        else:
            persona = (
                "You are Leda — a warm, gentle, natural young female storyteller with clear, calm human delivery."
            )
    elif gemini_voice == "Aoede":
        persona = "You are Aoede — a soothing, warm, heartfelt female storyteller with rich cinematic emotion."
    else:
        persona = "You are Puck — an upbeat, witty, energetic, expressive storyteller with crisp timing."

    emotion_arc = ""
    if beats and len(beats) >= 2:
        arc_parts = []
        for idx, b in enumerate(beats[:14]):
            emo = str(b.get("emotion") or "warm_cozy").replace("_", " ").strip()
            arc_parts.append(f"Part {idx + 1}:{emo}")
        emotion_arc = (
            f"\nEmotional flow through the story (blend emotions smoothly without stopping): {' -> '.join(arc_parts)}."
        )

    # Collapse blank double-newlines to single spaces so Gemini speaks ONE continuous, gap-free monologue
    continuous_script = re.sub(r"\s*\n+\s*", " ", clean_text).strip()

    return (
        f"VOICE ACTING DIRECTION: {persona}\n"
        f"Language delivery: {lang_style}.{emotion_arc}\n"
        f"CONTINUOUS FLOW RULE (CRITICAL): Deliver the ENTIRE script as ONE smooth, continuous, lively monologue at a steady natural pace. "
        f"NEVER pause awkwardly or wait between sentences or scenes — keep only quick natural human breaths (<0.25s) and NEVER rush suddenly.\n"
        f"STRICT RULE: Read ONLY the exact script text below out loud. Do NOT read any labels, numbers, or instructions.\n\n"
        f"{continuous_script}"
    )


async def generate_lab_voice(
    text: str,
    voice: str = "en-US-AndrewNeural",
    rate: int = 0,
    pitch: int = 0,
    volume_db: float = 0.0,
    cuteness: int = 0,
    allow_edge_fallback: bool = True,
    language: str = "telugu",
    target_duration_sec: float = 0.0,
    auto_fit_to_video: bool = False,
    beats: Optional[list[dict[str, Any]]] = None,
    use_whisper_sync: bool = True,
) -> dict[str, Any]:
    """Synthesize spoken voiceover audio with multi-key Gemini TTS rotation + studio cute vocal mastering + scene sync."""
    import edge_tts
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )
    from app.services.media_tools import ensure_ffmpeg_on_path
    from app.services.narrator import _strip_emojis

    ensure_ffmpeg_on_path()
    clean_text = _strip_emojis((text or "").strip())
    if not clean_text:
        raise ValueError("Script text is empty.")

    rate_str = f"{rate:+d}%"
    pitch_str = f"{pitch:+d}Hz"
    raw_name = f"voice_raw_{uuid.uuid4().hex[:10]}.mp3"
    raw_path = _lab_previews_dir() / raw_name
    out_name = f"voice_{uuid.uuid4().hex[:10]}.mp3"
    out_path = _lab_previews_dir() / out_name

    used_gemini = False
    tts_model_used = ""
    api_key_label = ""
    fallback_used = False
    fallback_reason: str | None = None

    if voice.startswith("gemini:"):
        gemini_voice = voice.split(":", 1)[1] or "Leda"
        tts_prompt = _build_leda_tts_prompt(clean_text, gemini_voice, language, cuteness, beats)

        if not get_gemini_keys():
            fallback_reason = "Gemini API is disabled or no Gemini API keys are configured"
        else:
            last_tts_err: Exception | None = None
            for tts_model in _LAB_GEMINI_TTS_MODELS:
                try:
                    def _call_lab_tts(active_key: str, _m: str = tts_model) -> tuple[bytes, str]:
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
                            for cand in resp.candidates or []:
                                for part in (cand.content.parts if cand.content else []):
                                    if getattr(part, "inline_data", None) and part.inline_data.data:
                                        record_gemini_usage(active_key, _m, kind="tts")
                                        return bytes(part.inline_data.data), get_key_slot_label(active_key)
                            raise RuntimeError("Empty Gemini TTS audio")
                        except Exception as inner_exc:
                            if "429" in str(inner_exc) or "RESOURCE_EXHAUSTED" in str(inner_exc).upper():
                                record_gemini_usage(active_key, _m, kind="tts", exhausted=True)
                            raise

                    pcm_bytes, api_key_label = await asyncio.to_thread(run_with_gemini_keys, _call_lab_tts)
                    wav_name = f"voice_{uuid.uuid4().hex[:10]}.wav"
                    wav_path = _lab_previews_dir() / wav_name
                    await asyncio.to_thread(_write_pcm_wav, pcm_bytes, wav_path, 24000)
                    raw_path = wav_path
                    out_name = wav_name
                    out_path = wav_path
                    used_gemini = True
                    tts_model_used = tts_model
                    fallback_used = tts_model != _LAB_GEMINI_TTS_MODELS[0]
                    if fallback_used:
                        fallback_reason = f"Primary TTS model exhausted; fell back to {tts_model} on {api_key_label}"
                    break
                except Exception as exc:
                    last_tts_err = exc
                    logger.warning("Lab Gemini TTS (%s / %s) failed across keys: %s", gemini_voice, tts_model, str(exc)[:180])
                    continue

            if not used_gemini:
                fallback_reason = f"All Gemini TTS keys/models failed ({str(last_tts_err)[:140]})"
                if not allow_edge_fallback:
                    raise RuntimeError(
                        f"All configured Gemini API keys & TTS models are exhausted or failed ({last_tts_err}). "
                        "Add another Gemini API key in Settings or enable Edge TTS fallback."
                    )

    if not used_gemini:
        tts_voice = voice.split("#", 1)[0]
        if tts_voice.startswith("gemini:"):
            tts_voice = _LAB_EDGE_FALLBACK_BY_LANG.get(language, "te-IN-ShrutiNeural")
            fallback_used = True
        comm = edge_tts.Communicate(clean_text, voice=tts_voice, rate=rate_str, pitch=pitch_str)
        await comm.save(str(raw_path))

    # Build studio vocal mastering chain so Speed, Pitch, Cuteness/Tone, and Vocal Boost ALL work cleanly
    filters: list[str] = []
    # 1. Clean low-end rumble for crisp mobile/Shorts vocal clarity
    if cuteness != 0 or volume_db != 0.0 or (used_gemini and (rate != 0 or pitch != 0)):
        filters.append("highpass=f=85")

    # 2. Natural pitch + sweet formant lift (avoid chipmunk distortion by capping pitch_mult smoothly)
    effective_pitch_shift = (pitch * 0.004 if used_gemini else 0.0) + (cuteness * 0.0020)
    pitch_mult = max(0.88, min(1.13, 1.0 + effective_pitch_shift))
    speed_mult = max(0.65, min(1.50, 1.0 + (rate / 100.0))) if used_gemini else 1.0

    if abs(pitch_mult - 1.0) >= 0.004:
        filters.append(f"asetrate=24000*{pitch_mult:.4f},aresample=24000")
        net_tempo = (1.0 / pitch_mult) * speed_mult
        filters.extend(_build_atempo_chain(net_tempo))
    elif abs(speed_mult - 1.0) >= 0.005:
        filters.extend(_build_atempo_chain(speed_mult))

    # 3. Silky cute vocal EQ: warm sweet body + gentle de-harshness + airy presence sparkle
    if cuteness > 0:
        warmth_db = min(2.2, 0.8 + cuteness * 0.035)
        air_db = min(4.8, 1.0 + cuteness * 0.095)
        filters.append(f"equalizer=f=230:t=q:w=1.2:g={warmth_db:.2f}")
        filters.append("equalizer=f=2900:t=q:w=1.8:g=-1.2")
        filters.append(f"treble=g={air_db:.2f}:f=6200")
    elif cuteness < 0:
        deep_db = min(3.5, abs(cuteness) * 0.15)
        filters.append(f"bass=g={deep_db:.2f}:f=180")
        filters.append(f"treble=g={-min(3.0, abs(cuteness) * 0.10):.2f}:f=5500")

    # 4. Vocal Boost + gentle studio peak limiter so loud boost never clips
    if volume_db != 0.0:
        filters.append(f"volume={volume_db:+.1f}dB")
    if filters:
        filters.append("alimiter=limit=0.95:attack=5:release=50")

    has_ffmpeg = shutil.which("ffmpeg") is not None
    if filters and has_ffmpeg:
        fx_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.wav"
        cmd = [
            "ffmpeg", "-y", "-i", str(raw_path),
            "-af", ",".join(filters),
            "-ar", "24000", "-ac", "1",
            str(fx_out),
        ]
        proc = await asyncio.to_thread(
            subprocess.run, cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, **no_window_kwargs()
        )
        if proc.returncode == 0 and fx_out.is_file():
            if raw_path != fx_out:
                raw_path.unlink(missing_ok=True)
            out_path = fx_out
            out_name = fx_out.name
        else:
            logger.warning("FFmpeg voice FX failed, falling back to raw/numpy: %s", proc.stderr[-250:])
    elif (volume_db != 0.0 or cuteness != 0 or rate != 0 or pitch != 0) and raw_path.suffix.lower() == ".wav":
        import wave
        import numpy as np

        with wave.open(str(raw_path), "rb") as wf:
            nch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            frames = wf.readframes(wf.getnframes())

        if sw == 2 and frames:
            samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
            if volume_db != 0.0:
                gain = float(10.0 ** (volume_db / 20.0))
                samples = np.clip(samples * gain, -32768.0, 32767.0)
            speed_factor = max(0.6, min(1.5, 1.0 + (rate / 100.0) + (cuteness * 0.0022) + (pitch * 0.003)))
            new_sr = max(8000, min(48000, int(sr * speed_factor)))
            fx_name = f"voice_{uuid.uuid4().hex[:10]}.wav"
            fx_path = _lab_previews_dir() / fx_name
            with wave.open(str(fx_path), "wb") as wf_out:
                wf_out.setnchannels(nch)
                wf_out.setsampwidth(sw)
                wf_out.setframerate(new_sr)
                wf_out.writeframes(samples.astype(np.int16).tobytes())
            raw_path.unlink(missing_ok=True)
            out_path = fx_path
            out_name = fx_name
    elif raw_path != out_path:
        shutil.move(str(raw_path), str(out_path))

    # Always tighten awkward silent gaps (> 0.42s -> natural 0.20s human breath) so narration flows continuously
    max_gap_sec = 0.0
    if has_ffmpeg:
        tight_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.wav"
        tight_ok, max_gap_sec = await asyncio.to_thread(
            _tighten_long_pauses, out_path, tight_out, 0.42, 0.20
        )
        if tight_ok and tight_out.is_file():
            out_path.unlink(missing_ok=True)
            out_path = tight_out
            out_name = tight_out.name

    audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)
    aligned_to_scenes = False
    sync_method = "none"

    # Chapter-locked sync with <= 0.50s max gap cap: prevents Introduction (Ch 1) from spilling into Ch 2
    # and keeps every chapter aligned to its video scene without >0.5s dead air.
    if auto_fit_to_video and beats and len(beats) >= 2 and has_ffmpeg:
        def _sync_chapters_with_cap() -> tuple[bool, float]:
            import wave
            import numpy as np

            sr = 24000
            dec = subprocess.run(
                ["ffmpeg", "-y", "-i", str(out_path), "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                stdin=subprocess.DEVNULL, capture_output=True, **no_window_kwargs(),
            )
            if dec.returncode != 0 or not dec.stdout:
                return False, max_gap_sec, "none"
            pcm = np.frombuffer(dec.stdout, dtype=np.int16)
            total_samples = len(pcm)
            if total_samples < sr:
                return False, max_gap_sec, "none"

            hop = 480
            n_frames = total_samples // hop
            frames = pcm[: n_frames * hop].reshape(n_frames, hop).astype(np.float32)
            rms = np.sqrt(np.mean(frames * frames, axis=1))
            q_thresh = max(130.0, float(np.percentile(rms, 18)) * 1.6)
            is_q = rms < q_thresh

            valleys: list[tuple[int, float]] = []
            rs: int | None = None
            for fi, q in enumerate(is_q):
                if q and rs is None:
                    rs = fi
                elif not q and rs is not None:
                    if fi - rs >= 4:
                        valleys.append((((rs + fi) // 2) * hop, float(fi - rs)))
                    rs = None

            w_counts = [max(1, len(str(b.get("narration") or "").split())) for b in beats]
            tot_w = sum(w_counts)
            whisper_splits = (
                _whisper_chapter_splits(out_path, beats, total_samples, sr)
                if use_whisper_sync
                else None
            )
            if whisper_splits and len(whisper_splits) == len(beats) + 1:
                splits = whisper_splits
                sync_method = "whisper"
            else:
                sync_method = "rms"
                splits = [0]
                cum = 0
                for i in range(len(beats) - 1):
                    cum += w_counts[i]
                    exp = int((cum / tot_w) * total_samples)
                    prev = splits[-1] + int(0.45 * sr)
                    lo = max(prev, exp - int(4.5 * sr))
                    hi = min(total_samples - int(0.45 * sr), exp + int(4.5 * sr))
                    cands = [v for v in valleys if lo <= v[0] <= hi]
                    if cands:
                        best_v = min(cands, key=lambda v: abs(v[0] - exp) - v[1] * 1400)
                        splits.append(best_v[0])
                    else:
                        splits.append(max(prev, min(total_samples - int(0.45 * sr), exp)))
                splits.append(total_samples)

            segments: list[np.ndarray] = []
            max_pause_samples = int(0.48 * sr)  # <= 0.50s max gap between chapters
            min_pause_samples = int(0.16 * sr)
            cursor_sec = 0.0

            for idx, b in enumerate(beats):
                seg = pcm[splits[idx] : splits[idx + 1]].copy()
                nz = np.where(np.abs(seg) > 150)[0]
                if len(nz) > 0:
                    pad = int(0.05 * sr)
                    seg = seg[max(0, int(nz[0]) - pad) : min(len(seg), int(nz[-1]) + pad)]
                if len(seg) == 0:
                    continue

                b_start = float(b.get("start_sec") or cursor_sec)
                b_end = float(b.get("end_sec") or (b_start + len(seg) / sr))
                slot = max(1.2, b_end - max(cursor_sec, b_start) - 0.12)
                seg_sec = len(seg) / float(sr)

                # If this chapter (e.g. Introduction) is longer than its scene slot, gently fit it so it doesn't spill
                if seg_sec > slot * 1.03:
                    ratio = min(1.22, seg_sec / slot)
                    t_in = out_path.parent / f"_ch_in_{uuid.uuid4().hex[:6]}.wav"
                    t_out = out_path.parent / f"_ch_out_{uuid.uuid4().hex[:6]}.wav"
                    try:
                        with wave.open(str(t_in), "wb") as wf:
                            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
                            wf.writeframes(seg.tobytes())
                        p = subprocess.run(
                            ["ffmpeg", "-y", "-i", str(t_in), "-af", f"atempo={ratio:.4f}", str(t_out)],
                            stdin=subprocess.DEVNULL, capture_output=True, **no_window_kwargs(),
                        )
                        if p.returncode == 0 and t_out.is_file():
                            with wave.open(str(t_out), "rb") as wfo:
                                seg = np.frombuffer(wfo.readframes(wfo.getnframes()), dtype=np.int16).copy()
                    finally:
                        t_in.unlink(missing_ok=True); t_out.unlink(missing_ok=True)

                if segments:
                    # Target scene start, but NEVER allow > 0.48s silent gap
                    desired_gap_s = max(0.0, b_start - cursor_sec)
                    gap_samples = max(min_pause_samples, min(max_pause_samples, int(desired_gap_s * sr)))
                    segments.append(np.zeros(gap_samples, dtype=np.int16))
                    cursor_sec += gap_samples / float(sr)

                segments.append(seg)
                cursor_sec += len(seg) / float(sr)

            if not segments:
                return False, max_gap_sec
            merged = np.concatenate(segments)
            synced_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.wav"
            with wave.open(str(synced_out), "wb") as wff:
                wff.setnchannels(1); wff.setsampwidth(2); wff.setframerate(sr)
                wff.writeframes(merged.tobytes())
            if synced_out.is_file():
                out_path_ref[0] = synced_out
                return True, round(min(max_gap_sec or 0.48, 0.48), 2), sync_method
            return False, max_gap_sec, "none"

        out_path_ref = [out_path]
        sync_ok, max_gap_sec, sync_method = await asyncio.to_thread(_sync_chapters_with_cap)
        if sync_ok and out_path_ref[0] != out_path:
            out_path.unlink(missing_ok=True)
            out_path = out_path_ref[0]
            out_name = out_path.name
            # Post-sync gap guard: guarantee NO combined boundary silence exceeds 0.45s
            post_tight = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.wav"
            pt_ok, max_gap_sec = await asyncio.to_thread(_tighten_long_pauses, out_path, post_tight, 0.45, 0.24)
            if pt_ok and post_tight.is_file():
                out_path.unlink(missing_ok=True)
                out_path = post_tight
                out_name = post_tight.name
            audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)

        # Gentle global tempo polish if total synced audio is still slightly short or slightly over
        if target_duration_sec > 2.0 and audio_dur > 1.0:
            ideal_dur = max(1.5, target_duration_sec - 0.35)
            raw_ratio = audio_dur / ideal_dur
            fit_ratio = 1.0
            if raw_ratio > 1.02:
                fit_ratio = min(1.16, raw_ratio)
            elif 0.82 <= raw_ratio < 0.975:
                fit_ratio = max(0.93, raw_ratio)
            if abs(fit_ratio - 1.0) >= 0.012:
                fit_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.wav"
                fit_proc = await asyncio.to_thread(
                    subprocess.run,
                    ["ffmpeg", "-y", "-i", str(out_path), "-af", f"atempo={fit_ratio:.4f}", str(fit_out)],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, **no_window_kwargs(),
                )
                if fit_proc.returncode == 0 and fit_out.is_file():
                    out_path.unlink(missing_ok=True)
                    out_path = fit_out
                    out_name = fit_out.name
                    audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)
        aligned_to_scenes = True
    elif auto_fit_to_video and target_duration_sec > 2.0 and has_ffmpeg:
        ideal_dur = max(1.5, target_duration_sec - 0.35)
        raw_ratio = audio_dur / ideal_dur
        fit_ratio = 1.0
        if raw_ratio > 1.015:
            fit_ratio = min(1.18, raw_ratio)
        elif 0.86 <= raw_ratio < 0.985:
            fit_ratio = max(0.94, raw_ratio)

        if abs(fit_ratio - 1.0) >= 0.012:
            fit_ext = out_path.suffix or ".wav"
            fit_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}{fit_ext}"
            fit_cmd = ["ffmpeg", "-y", "-i", str(out_path), "-af", f"atempo={fit_ratio:.4f}"]
            if fit_ext == ".mp3":
                fit_cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
            fit_cmd.append(str(fit_out))
            fit_proc = await asyncio.to_thread(
                subprocess.run, fit_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, **no_window_kwargs()
            )
            if fit_proc.returncode == 0 and fit_out.is_file():
                out_path.unlink(missing_ok=True)
                out_path = fit_out
                out_name = fit_out.name
                audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)
        aligned_to_scenes = True

    logger.info(
        "[LAB VOICE] target=%.2fs | final=%.2fs | max_gap=%.2fs | aligned=%s | rate=%+d%% | pitch=%+dHz | cuteness=%+d | engine=%s | model=%s",
        float(target_duration_sec or 0.0),
        float(audio_dur),
        float(max_gap_sec),
        bool(aligned_to_scenes),
        rate,
        pitch,
        cuteness,
        "Gemini TTS" if used_gemini else "Edge TTS",
        tts_model_used or "edge-tts",
    )
    return {
        "audio_url": f"/api/lab/media/preview/{out_name}",
        "audio_path": str(out_path),
        "audio_duration_sec": round(audio_dur, 2),
        "max_gap_sec": max_gap_sec,
        "aligned_to_scenes": aligned_to_scenes,
        "sync_method": sync_method,
        "voice": voice,
        "engine": "Gemini TTS" if used_gemini else "Edge TTS (Machine Fallback)" if fallback_used else "Edge TTS",
        "tts_model": tts_model_used or ("edge-tts" if not used_gemini else ""),
        "api_key_label": api_key_label,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason,
        "rate": rate,
        "pitch": pitch,
        "volume_db": volume_db,
        "cuteness": cuteness,
    }


async def download_youtube_lab_video(url: str) -> dict[str, Any]:
    """Download a video from URL (Instagram, YouTube, etc.) into lab previews."""
    clean_url = (url or "").strip()
    if not clean_url:
        raise ValueError("URL is required.")

    out_name = f"src_{uuid.uuid4().hex[:10]}.mp4"
    out_path = _lab_previews_dir() / out_name

    dl_res: dict[str, Any] | None = None
    yt_err: Exception | None = None
    try:
        dl_res = await ytdlp_download(clean_url, str(_lab_previews_dir()))
    except Exception as exc:
        yt_err = exc
        logger.warning("Lab ytdlp_download failed for %s: %s", clean_url, exc)

    if dl_res is None and "instagram.com" in clean_url.lower():
        from app.services.download.playwright_ig import playwright_download

        try:
            dl_res = await playwright_download(
                clean_url,
                str(_lab_previews_dir()),
                session_id=settings.INSTAGRAM_SESSION_ID or None,
            )
        except Exception as pw_exc:
            logger.exception("Lab playwright_download failed for %s", clean_url)
            raise RuntimeError(f"Download failed (yt-dlp: {yt_err}; playwright: {pw_exc})") from pw_exc

    if dl_res is None:
        # Fallback for YouTube / other sites: use Node.js runtime for YouTube JS extraction.
        # If ffmpeg is installed, merge best mp4 video + m4a audio; otherwise download best combined or video-only mp4.
        node_bin = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
        js_runtime = f"node:{node_bin}" if Path(node_bin).is_file() else "node"
        has_ffmpeg = shutil.which("ffmpeg") is not None
        fmt = (
            "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/bestvideo[ext=mp4]/best"
            if has_ffmpeg
            else "best[ext=mp4]/bestvideo[ext=mp4][height<=1080]/best"
        )
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--no-playlist",
            "--js-runtimes", js_runtime,
            "--remote-components", "ejs:github",
            "-f", fmt,
            "-o", str(out_path),
            clean_url,
        ]
        if has_ffmpeg:
            cmd.extend(["--merge-output-format", "mp4"])
        proc = await asyncio.to_thread(
            subprocess.run, cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True
        )
        if proc.returncode == 0 and out_path.is_file():
            dl_res = {"video_path": str(out_path)}
        else:
            err_msg = (proc.stderr or proc.stdout or str(yt_err))[-400:]
            logger.error("Lab fallback yt-dlp failed for %s: %s", clean_url, err_msg)
            raise RuntimeError(f"Video download failed: {err_msg}")

    downloaded = Path(str(dl_res.get("video_path") or ""))
    if downloaded.is_file() and downloaded != out_path:
        shutil.move(str(downloaded), str(out_path))

    if not out_path.is_file():
        raise RuntimeError("Video download failed: output file missing.")

    v_info = await asyncio.to_thread(probe_video_info, str(out_path))
    return {
        "video_path": str(out_path),
        "video_url": f"/api/lab/media/preview/{out_name}",
        "filename": out_name,
        "duration_sec": round(float(v_info.get("duration") or 0.0), 2),
    }


async def generate_script_from_video(
    video_path: str,
    language: str = "english",
    duration_sec: int = 35,
    instruction: str = "",
    tone: str = "storytelling",
    use_keyframes: bool = True,
) -> dict[str, Any]:
    """Watch the ENTIRE video frame-by-frame with Gemini, detect scenes + fades, understand characters/emotions/story arc, and write a tightly scene-locked hook script."""
    import time as _time
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )
    from app.services.hook_formulas import format_hook_prompt_guide, humanize_text
    from app.services.media_tools import ensure_ffmpeg_on_path
    from app.services.narrator import (
        LANGUAGE_PROMPTS,
        TONE_HINTS,
        WORDS_PER_SEC_BY_LANG,
        _has_wrong_script,
        _purify_mixed_text_sync,
        _strip_emojis,
        _strip_wrong_script,
        _trim_beat_to_word_budget,
        detect_video_scenes,
    )

    ensure_ffmpeg_on_path()
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    if not get_gemini_keys():
        raise RuntimeError("No Gemini API key configured in Settings / backend/.env.")

    v_info = await asyncio.to_thread(probe_video_info, str(src))
    actual_dur = float(v_info.get("duration") or duration_sec or 35.0)
    target_dur = actual_dur if actual_dur >= 3.0 else float(duration_sec or 35.0)

    # Build full-length lightweight 360px proxy ONCE so both PySceneDetect and Gemini run ~9x faster
    proxy_path, is_proxy_temp = await asyncio.to_thread(_build_analysis_proxy, src, target_dur)

    # Detect fine scenes on proxy, then protect Chapter 1 (Introduction: 4-8.5s) while grouping later montage cuts
    raw_scenes = await asyncio.to_thread(
        detect_video_scenes,
        str(proxy_path),
        target_dur,
        3.5,
        max(4, min(20, round(target_dur / 6.5))),
        14.0,
    )
    if len(raw_scenes) >= 2:
        intro = dict(raw_scenes[0])
        # Keep Intro (Chapter 1) crisp (max ~8.5s) so it never dominates or pushes Ch 2+ out of sync
        if float(intro["end_sec"]) > 9.0:
            intro["end_sec"] = 7.5
            raw_scenes[1] = {**raw_scenes[1], "start_sec": 7.5}
        min_rest = 6.5 if target_dur <= 65.0 else 10.5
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

    lang_key = language if language in LANGUAGE_PROMPTS else "english"
    lang_cfg = LANGUAGE_PROMPTS[lang_key]  # type: ignore[index]
    tone_hint = TONE_HINTS.get(tone, TONE_HINTS["storytelling"])  # type: ignore[arg-type]
    # Calibrated to Leda's actual measured speaking speed so total audio covers ~100% of video length
    _LAB_WPS_BY_LANG = {"english": 2.45, "hindi": 2.25, "telugu": 2.15}
    wps = _LAB_WPS_BY_LANG.get(lang_key, 2.2)
    total_target_words = max(20, round(target_dur * wps))

    scene_lines = []
    for s in scenes:
        s_dur = max(3.0, float(s["end_sec"]) - float(s["start_sec"]))
        w_est = max(8, round(s_dur * wps))
        w_min = max(6, round(w_est * 0.90))
        w_max = max(w_est + 4, round(s_dur * (wps * 1.15)))
        sent_min = max(1, round(w_est / 11.5))
        sent_max = max(sent_min + 1, round(w_est / 8.5))
        ctype = s.get("cut_type") or "cut"
        scene_lines.append(
            f"- Chapter {s['beat']} ({s['start_sec']:.1f}s -> {s['end_sec']:.1f}s, {s_dur:.1f}s, {ctype}): "
            f"MUST write {sent_min}–{sent_max} conversational sentences totaling ~{w_est} words (min {w_min}, MAX {w_max})"
        )
    scene_guide = "\n".join(scene_lines)

    lang_label = {
        "english": "English",
        "hindi": "Hindi (natural everyday Devanagari)",
        "telugu": "Telugu (natural cute spoken Telugu script)",
    }.get(lang_key, lang_key)
    extra = f"\nUSER CUSTOM DIRECTION (HIGH PRIORITY): {instruction.strip()}" if instruction.strip() else ""
    hook_guide = format_hook_prompt_guide()

    flow_example = (
        "STYLE GUIDE (describe ONLY what actually appears in THIS video — never invent scenes): "
        "When multiple quick activities appear back-to-back (e.g. cooking steps, chores, travel stops, getting-ready shots, or comedy moments), "
        "name each activity smoothly in chronological order using natural Telugu connectors ('అలానే', 'తర్వాత', 'ఇక', 'అదే ఊపులో'), "
        "wrap up the whole group with one charming concluding line, and bridge straight into the next scene — NEVER narrate tiny mechanical sub-steps separately or leave waiting gaps!"
        if lang_key == "telugu"
        else "STYLE GUIDE (describe ONLY what actually appears in THIS video — never invent scenes): when multiple quick activities appear back-to-back (cooking steps, travel stops, chores, etc.), smoothly name each activity in order with natural connectors, wrap up the group together, and bridge directly into the next scene!"
    )

    prompt = (
        f"You are an award-winning viral YouTube storyteller, dubbing director, and retention scriptwriter.\n"
        f"Watch this ENTIRE {target_dur:.1f}-second video from 0.0s to {target_dur:.1f}s (every scene, character expression, "
        f"action sequence, montage, twist, background detail, AND any original spoken dialogue or sound cues).\n\n"
        f"STEP 1 — ANALYZE THE ENTIRE VIDEO & LOOK-AHEAD MAP FIRST (BEFORE WRITING ANY NARRATION):\n"
        f"Fill `story_overview` with:\n"
        f"- `theme`, `story_arc`, `characters`, `overall_mood`, `hook_angle`, `original_audio_notes`\n"
        f"- `scene_sequence`: an ordered list of ALL visual activities/moments actually seen in THIS video from 0.0s to {target_dur:.1f}s (grouping any back-to-back montage actions together).\n"
        f"Use this look-ahead map so EVERY chapter knows BOTH what is on screen right now AND what scene is coming NEXT!\n\n"
        f"STEP 2 — WRITE ONE CONTINUOUS, GAP-FREE, ADDICTIVE VOICEOVER SCRIPT:\n"
        f"Language: {lang_label} | Speaking rate: ~{wps:.2f} words/sec | TOTAL target: ~{total_target_words} words (MUST hit {int(total_target_words * 0.94)}–{int(total_target_words * 1.06)} words so the voice covers the full {target_dur:.0f}s with ZERO dead gaps!).\n"
        f"Persona & Cultural Rules: {lang_cfg['persona']}\n"
        f"Storytelling Tone: {tone_hint}{extra}\n\n"
        f"CONTINUOUS STORYTELLING & BACK-TO-BACK MONTAGE RULES (CRITICAL — READ CAREFULLY):\n"
        f"- {flow_example}\n"
        f"- LOOK AHEAD BEFORE PHRASING: When multiple quick tasks/scenes happen back-to-back inside a chapter (like a chores/getting-ready/cooking/shopping montage), DO NOT describe every micro-motion separately or wait between cuts. Instead: name each activity smoothly in order as it happens, weave in cute relatable feelings, and wrap up the entire cluster with ONE charming concluding line that naturally leads into the NEXT chapter's scene!\n"
        f"- NEVER write choppy play-by-play robotic captions that finish early and leave silence waiting for the next shot.\n"
        f"- Chapters 2..{len(scenes)} MUST transition seamlessly from the previous chapter so the whole script reads aloud as ONE uninterrupted, flowing conversation with a best friend!\n\n"
        f"HOOK FORMULAS (choose the best-fitting hook for Chapter 1 grounded in what's actually on screen at 0.0s):\n{hook_guide}\n\n"
        f"STORY CHAPTER TIMELINE ({len(scenes)} chapters covering 0.0s to {target_dur:.1f}s):\n{scene_guide}\n\n"
        "CRITICAL SYNC, CHARACTER & RETENTION RULES (FOLLOW STRICTLY):\n"
        f"1. Output EXACTLY {len(scenes)} chapters in `beats` matching the timestamps above (`beat` 1 to {len(scenes)}).\n"
        "2. VISUAL FLOW SYNC + LOOK-AHEAD: Each chapter's `narration` covers the visual activities across its [start_sec -> end_sec] window in exact chronological order, naming back-to-back works cleanly, concluding the group, and bridging smoothly to what comes next (`next_scene_bridge`).\n"
        "3. ABSORB ORIGINAL AUDIO: Original video audio will be 100% muted. If characters talk on screen in another language, weave what they say "
        f"naturally into the {lang_key.upper()} narration during THAT chapter with ZERO foreign script words.\n"
        "4. CHARACTER & EMOTION PER CHAPTER: Fill `characters` (who is visible & their expression) and choose the exact `emotion` from: "
        "`cute_excited`, `playful_funny`, `surprised_gasp`, `warm_cozy`, `sweet_emotional`, `curious_suspense`, `gentle_calm`.\n"
        "5. FULL WORD BUDGET (NO GAPS, NO RUSHING): Hit EVERY chapter's [min .. STRICT MAX] word count closely so the continuous voice naturally fills the entire video from 0.0s to the end without speeding up or pausing.\n"
        f"6. HOOK & SUBSCRIBE ENDING (CRITICAL): Chapter 1 opens with an instant scroll-stopping hook. "
        f"For the FINAL chapter, reserve the last 5–7 words specifically as a natural, cute Subscribe CTA sentence "
        f"(e.g. in Telugu: 'ఇలాంటి మరిన్ని వీడియోస్ కోసం మన ఛానెల్‌ని సబ్‌స్క్రైబ్ చేసుకోండి!', in Hindi: 'ऐसे ही और वीडियो के लिए चैनल को सब्सक्राइब ज़रूर करें!', in English: 'Hit subscribe so you do not miss the next story!') "
        f"that fits smoothly inside the final chapter's word budget before {target_dur:.1f}s.\n"
        "7. PURE SPOKEN TEXT ONLY inside `narration`: ZERO emojis, ZERO timestamps, ZERO character labels, ZERO brackets/stage directions.\n\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        "  \"story_overview\": {\n"
        "    \"theme\": \"Short label of what the video is about\",\n"
        "    \"story_arc\": \"Beginning -> turning point -> ending payoff\",\n"
        "    \"scene_sequence\": [\"0s: opening visual/action\", \"15s: next activity or montage cluster\", \"...\"],\n"
        "    \"characters\": [\"Character 1 (role/vibe)\", \"Character 2 (role/vibe)\"],\n"
        "    \"overall_mood\": \"warm_cozy\",\n"
        "    \"hook_angle\": \"Why viewers will stay till the end\",\n"
        "    \"original_audio_notes\": \"Any dialogue/sounds from original video\"\n"
        "  },\n"
        "  \"hook\": \"Chapter 1 scroll-stopping opening sentence\",\n"
        "  \"beats\": [\n"
        "    {\n"
        "      \"beat\": 1,\n"
        "      \"start_sec\": 0.0,\n"
        "      \"end_sec\": 12.0,\n"
        "      \"characters\": \"Who is on screen and their expression\",\n"
        "      \"emotion\": \"curious_suspense\",\n"
        "      \"visual_summary\": \"Activities/scenes happening in this chapter -> leading into next scene\",\n"
        "      \"narration\": \"Smooth, continuous spoken narration naming back-to-back activities, wrapping up cleanly, and fitting this chapter's word budget\"\n"
        "    }\n"
        "  ]\n"
        "}"
    )

    use_inline = proxy_path.stat().st_size <= 16 * 1024 * 1024
    inline_bytes = await asyncio.to_thread(proxy_path.read_bytes) if use_inline else None
    keyframe_items = (
        await asyncio.to_thread(_extract_scene_keyframes, src, scenes)
        if use_keyframes
        else []
    )

    def _run_video_script(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        uploaded_file = None
        try:
            if inline_bytes is not None:
                media_part: Any = types.Part.from_bytes(data=inline_bytes, mime_type="video/mp4")
            else:
                uploaded_file = client.files.upload(file=str(proxy_path))
                while uploaded_file.state.name == "PROCESSING":
                    _time.sleep(2.0)
                    uploaded_file = client.files.get(name=uploaded_file.name)
                if uploaded_file.state.name != "ACTIVE":
                    raise RuntimeError(f"Gemini file processing failed: {uploaded_file.state.name}")
                media_part = uploaded_file

            contents_parts: list[Any] = [media_part]
            if keyframe_items:
                contents_parts.append("LABELED CHAPTER KEYFRAMES (exact visual anchor for each chapter):")
                for sc, jpg_bytes in keyframe_items:
                    contents_parts.append(
                        f"Chapter {sc['beat']} ({sc['start_sec']:.1f}s -> {sc['end_sec']:.1f}s):"
                    )
                    contents_parts.append(types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg"))
            contents_parts.append(prompt)

            last_err: Exception | None = None
            best_parsed: dict[str, Any] | None = None
            best_model = ""
            for model_name in _LAB_MODELS:
                if is_model_exhausted_today(active_key, model_name):
                    continue
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents_parts,
                        config=_make_json_config(model_name, temperature=0.78, thinking_budget=1024),
                    )
                    parsed = _parse_json_safe(getattr(resp, "text", "") or "")
                    if isinstance(parsed, dict) and parsed.get("beats"):
                        best_parsed = parsed
                        best_model = model_name
                        break
                except Exception as exc:
                    last_err = exc
                    if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc).upper():
                        record_gemini_usage(active_key, model_name, kind="script", exhausted=True)
                    continue

            if not best_parsed:
                raise RuntimeError(f"Video script generation failed: {last_err}")

            def _clean_narration(raw_text: str, max_w: int) -> str:
                txt = _strip_emojis(str(raw_text or "").strip())
                if _has_wrong_script(txt, lang_key):  # type: ignore[arg-type]
                    txt = _purify_mixed_text_sync(txt, lang_key, active_key)  # type: ignore[arg-type]
                txt = _strip_wrong_script(txt, lang_key)  # type: ignore[arg-type]
                if lang_key == "english":
                    txt = humanize_text(txt)
                if len(txt.split()) > max_w + 2:
                    txt = _trim_beat_to_word_budget(txt, max_w)
                return txt.strip()

            def _normalize_beats(raw_list: list[Any], fallback_list: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
                out_list: list[dict[str, Any]] = []
                for idx, scene in enumerate(scenes):
                    src_b = raw_list[idx] if idx < len(raw_list) and isinstance(raw_list[idx], dict) else {}
                    fb_b = fallback_list[idx] if fallback_list and idx < len(fallback_list) else {}
                    s_dur = max(2.0, float(scene["end_sec"]) - float(scene["start_sec"]))
                    w_est = max(4, round(s_dur * wps))
                    strict_max_w = max(w_est + 2, round(s_dur * (wps * 1.16)))
                    narr = _clean_narration(src_b.get("narration") or fb_b.get("narration") or "", strict_max_w)
                    out_list.append({
                        "beat": int(scene["beat"]),
                        "start_sec": float(scene["start_sec"]),
                        "end_sec": float(scene["end_sec"]),
                        "cut_type": str(scene.get("cut_type") or "cut"),
                        "characters": str(src_b.get("characters") or fb_b.get("characters") or "").strip(),
                        "emotion": str(src_b.get("emotion") or fb_b.get("emotion") or "warm_cozy").strip(),
                        "visual_summary": str(src_b.get("visual_summary") or fb_b.get("visual_summary") or "").strip(),
                        "narration": narr,
                        "target_words": w_est,
                        "word_count": len(narr.split()),
                    })
                return out_list

            normalized_beats = _normalize_beats(list(best_parsed.get("beats") or []))

            # Per-chapter & total fill rebalance pass (up to 2 rounds): ensure 90%+ word fill so voice never ends early
            for _reb_round in range(2):
                total_words = sum(b["word_count"] for b in normalized_beats)
                off_beats = [
                    b for b in normalized_beats
                    if b["word_count"] < max(5, int(b["target_words"] * 0.85))
                ]
                if not normalized_beats or (not off_beats and total_words >= int(total_target_words * 0.90)):
                    break
                off_desc = ", ".join(
                    f"Chapter {b['beat']} (has {b['word_count']}w, NEED ~{b['target_words']}w — add {max(1, round((b['target_words'] - b['word_count']) / 9.0))} more natural spoken sentences!)"
                    for b in off_beats
                ) or f"Total {total_words}/{total_target_words}w"
                rebalance_prompt = (
                    f"IMPORTANT: This {target_dur:.1f}s {lang_label} narration is TOO SHORT ({total_words} words, MUST reach ~{total_target_words} words) — the voice will end too early!\n"
                    f"Expand EVERY short chapter below by adding cute relatable thoughts, sensory details, character emotions, and smooth bridges to the next scene "
                    f"(and keep the final chapter ending with a natural Subscribe CTA sentence):\n"
                    f"{off_desc}\n\n"
                    f"Persona: {lang_cfg['persona']}\n"
                    f"Keep the EXACT same {len(scenes)} chapters, timestamps, `characters`, `emotion`, and `visual_summary`.\n"
                    f"Pure spoken words ONLY (ZERO emojis, ZERO foreign script).\n\n"
                    f"Target Timeline:\n{scene_guide}\n\n"
                    f"Draft JSON to EXPAND:\n{json.dumps({'beats': normalized_beats}, ensure_ascii=False)}"
                )
                rebalance_done = False
                reb_candidates = [best_model] + [m for m in _LAB_MODELS if m != best_model]
                for reb_model in reb_candidates:
                    if is_model_exhausted_today(active_key, reb_model):
                        continue
                    try:
                        exp_resp = client.models.generate_content(
                            model=reb_model,
                            contents=rebalance_prompt,
                            config=_make_json_config(reb_model, temperature=0.78, thinking_budget=0),
                        )
                        exp_parsed = _parse_json_safe(getattr(exp_resp, "text", "") or "")
                        exp_beats = list((exp_parsed or {}).get("beats") or [])
                        if len(exp_beats) == len(scenes):
                            rebuilt = _normalize_beats(exp_beats, fallback_list=normalized_beats)
                            if sum(b["word_count"] for b in rebuilt) > total_words:
                                normalized_beats = rebuilt
                                rebalance_done = True
                            break
                    except Exception as reb_exc:
                        logger.warning("Lab script rebalance round %d (%s) skipped: %s", _reb_round + 1, reb_model, str(reb_exc)[:140])
                        continue
                if not rebalance_done:
                    break

            record_gemini_usage(active_key, best_model, kind="script")
            full_script = "\n\n".join(b["narration"] for b in normalized_beats if b["narration"]).strip()
            wc = len(full_script.split())
            logger.info(
                "[LAB SCRIPT] video=%.2fs | words=%d/%d (%.0f%%) | est_voice=%.1fs | chapters=%d | lang=%s | model=%s",
                target_dur,
                wc,
                total_target_words,
                100.0 * wc / max(1, total_target_words),
                wc / max(0.5, wps),
                len(normalized_beats),
                lang_key,
                best_model,
            )
            raw_overview = best_parsed.get("story_overview")
            story_overview = raw_overview if isinstance(raw_overview, dict) else {}
            return {
                "script": full_script,
                "hook": _strip_emojis(str(best_parsed.get("hook") or (normalized_beats[0]["narration"] if normalized_beats else ""))).strip(),
                "story_overview": story_overview,
                "beats": normalized_beats,
                "model_used": best_model,
                "api_key_label": get_key_slot_label(active_key),
                "video_duration_sec": round(target_dur, 2),
                "target_words": total_target_words,
                "word_count": wc,
                "estimated_voice_sec": round(wc / max(0.5, wps), 1),
                "scenes_count": len(normalized_beats),
            }
        finally:
            if uploaded_file is not None:
                try:
                    client.files.delete(name=uploaded_file.name)
                except Exception:
                    pass

    try:
        return await asyncio.to_thread(run_with_gemini_keys, _run_video_script)
    finally:
        if is_proxy_temp:
            proxy_path.unlink(missing_ok=True)


async def generate_youtube_package(
    script_text: str,
    topic: str = "",
    language: str = "english",
    instruction: str = "",
    section: str = "all",
) -> dict[str, Any]:
    """Generate YouTube Metadata, Video Banner, and Subscribe CTA in a single AI call with multi-key failover."""
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )
    from app.services.hook_formulas import format_youtube_growth_rules, humanize_text
    from app.services.narrator import _strip_emojis

    if not get_gemini_keys():
        raise RuntimeError("No Gemini API key configured in Settings / backend/.env.")

    context_text = script_text.strip() or topic.strip() or "YouTube Shorts video"
    extra = f"\nUser instruction/style preference: {instruction.strip()}" if instruction.strip() else ""
    focus = f"Focus especially on regenerating the '{section}' section." if section != "all" else ""
    growth_rules = format_youtube_growth_rules()

    prompt = (
        f"You are a YouTube Shorts growth & CTR strategist.\n"
        f"{growth_rules}\n\n"
        f"Based on this script/topic ({language}):\n\"\"\"\n{context_text}\n\"\"\"{extra}\n{focus}\n\n"
        f"Generate a high-CTR YouTube Shorts launch package in ONE JSON object:\n"
        f"{{\n"
        f"  \"title\": \"<52 chars punchy mobile-safe YouTube Shorts title with #Shorts\",\n"
        f"  \"description\": \"2-3 short creator-voice lines with a value-exchange Subscribe CTA + relevant hashtags\",\n"
        f"  \"tags\": [\"tag1\", \"tag2\", \"tag3\", \"tag4\", \"tag5\", \"tag6\"],\n"
        f"  \"banner_text\": \"SHORT 2-5 WORD TOP VIDEO BANNER HOOK (ZERO EMOJIS)\",\n"
        f"  \"banner_style\": \"bold_yellow\" | \"clean_white\" | \"neon_red\",\n"
        f"  \"subscribe_enabled\": true,\n"
        f"  \"subscribe_text\": \"Subscribe for next story!\",\n"
        f"  \"subscribe_at_sec\": 2.5\n"
        f"}}\n"
        f"Return ONLY valid JSON."
    )

    def _run_pkg(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        last_err: Exception | None = None
        for model_name in _LAB_MODELS:
            if is_model_exhausted_today(active_key, model_name):
                continue
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[prompt],
                    config=_make_json_config(model_name),
                )
                parsed = _parse_json_safe(getattr(resp, "text", "") or "")
                if parsed:
                    record_gemini_usage(active_key, model_name, kind="metadata")
                    title_out = humanize_text(str(parsed.get("title") or "").strip())
                    desc_out = humanize_text(str(parsed.get("description") or "").strip())
                    banner_out = _strip_emojis(str(parsed.get("banner_text") or "").strip())
                    return {
                        "title": title_out,
                        "description": desc_out,
                        "tags": [str(t).strip() for t in (parsed.get("tags") or []) if str(t).strip()],
                        "banner_text": banner_out,
                        "banner_style": str(parsed.get("banner_style") or "bold_yellow").strip(),
                        "subscribe_enabled": bool(parsed.get("subscribe_enabled", True)),
                        "subscribe_text": _strip_emojis(str(parsed.get("subscribe_text") or "Subscribe")).strip(),
                        "subscribe_at_sec": float(parsed.get("subscribe_at_sec") or 2.5),
                        "model_used": model_name,
                        "api_key_label": get_key_slot_label(active_key),
                    }
            except Exception as exc:
                last_err = exc
                if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc).upper():
                    record_gemini_usage(active_key, model_name, kind="metadata", exhausted=True)
                continue
        raise RuntimeError(f"Package generation failed: {last_err}")

    return await asyncio.to_thread(run_with_gemini_keys, _run_pkg)


async def render_youtube_lab_preview(
    audio_path: Optional[str] = None,
    script_text: str = "",
    voice: str = "en-US-AndrewNeural",
    rate: int = 0,
    pitch: int = 0,
    volume_db: float = 0.0,
    cuteness: int = 0,
    banner_text: str = "",
    subscribe_enabled: bool = True,
    subscribe_text: str = "Subscribe",
    source_video_path: Optional[str] = None,
) -> dict[str, Any]:
    """Render a playable YouTube Shorts preview with synced voiceover, video banner, and subscribe CTA."""
    from app.services.media_tools import ensure_ffmpeg_on_path
    from app.services.narrator import _strip_emojis

    ensure_ffmpeg_on_path()
    resolved_audio = Path(audio_path) if audio_path and Path(audio_path).is_file() else None
    if not resolved_audio and script_text.strip():
        voice_res = await generate_lab_voice(
            script_text, voice=voice, rate=rate, pitch=pitch, volume_db=volume_db, cuteness=cuteness
        )
        resolved_audio = Path(voice_res["audio_path"])

    bg_video = Path(source_video_path) if source_video_path and Path(source_video_path).is_file() else _find_sample_library_video()
    if not bg_video:
        raise FileNotFoundError("No sample video found in library. Upload or download a video first to preview.")

    out_name = f"yt_lab_{uuid.uuid4().hex[:10]}.mp4"
    out_path = _lab_previews_dir() / out_name
    work_path = _lab_previews_dir() / f"tmp_{out_name}"

    bg_info = await asyncio.to_thread(probe_video_info, str(bg_video))
    bg_dur = float(bg_info.get("duration") or 0.0)

    if resolved_audio:
        aud_dur = await asyncio.to_thread(_get_audio_duration, resolved_audio)

        audio_filter = ""
        if bg_dur > 1.0 and aud_dur > bg_dur:
            ratio = min(1.25, aud_dur / max(1.0, bg_dur - 0.15))
            if ratio > 1.005:
                audio_filter = f"atempo={ratio:.4f}"

        cmd = ["ffmpeg", "-y"]
        if bg_dur > 1.0 and aud_dur <= bg_dur * 1.25:
            cmd.extend(["-i", str(bg_video), "-i", str(resolved_audio)])
        else:
            cmd.extend(["-stream_loop", "-1", "-i", str(bg_video), "-i", str(resolved_audio)])

        cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])
        af_parts: list[str] = []
        if audio_filter:
            af_parts.append(audio_filter)
        if bg_dur > 1.0 and aud_dur < bg_dur:
            # Pad audio tail with silence so video is NEVER truncated shorter than its original length
            af_parts.append("apad")
        if af_parts:
            cmd.extend(["-af", ",".join(af_parts)])
        cmd.extend(["-shortest"])
        cmd.extend([
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(work_path),
        ])
        proc = await asyncio.to_thread(
            subprocess.run, cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, **no_window_kwargs()
        )
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg mux failed: {proc.stderr[-400:]}")
    else:
        shutil.copy2(bg_video, work_path)

    clean_banner = _strip_emojis(banner_text.strip())
    clean_sub = _strip_emojis(subscribe_text.strip()) or "Subscribe for more"

    if clean_banner or subscribe_enabled:
        edl: dict[str, Any] = {
            "duration": bg_dur or 30.0,
            "color_grade": "none",
            "segments": [],
            "captions": [],
            "render_hook_banner": bool(clean_banner),
            "hook_text": clean_banner,
            "subscribe_cta": bool(subscribe_enabled),
            "subscribe_text": clean_sub,
        }
        try:
            await render_ai_effects(str(work_path), str(out_path), edl)
            work_path.unlink(missing_ok=True)
        except Exception as fx_exc:
            logger.warning("Lab preview overlay FX fallback to muxed video: %s", fx_exc)
            shutil.move(str(work_path), str(out_path))
    else:
        shutil.move(str(work_path), str(out_path))

    return {
        "video_url": f"/api/lab/media/preview/{out_name}",
        "video_path": str(out_path),
    }

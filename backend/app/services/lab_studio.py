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
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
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


def _trim_clip_for_gemini(src_path: Path, max_bytes: int = 18 * 1024 * 1024) -> tuple[Path, bool]:
    """Return a <=18MB mp4 clip path for Gemini inline video analysis."""
    if src_path.stat().st_size <= max_bytes:
        return src_path, False
    tmp_clip = src_path.parent / f"gemini_sample_{uuid.uuid4().hex[:6]}.mp4"
    cmd = [
        "ffmpeg", "-y", "-i", str(src_path),
        "-t", "40", "-vf", "scale='min(720,iw)':-2",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
        "-c:a", "aac", "-b:a", "96k",
        str(tmp_clip),
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=90, **no_window_kwargs())
    if tmp_clip.is_file() and tmp_clip.stat().st_size <= max_bytes:
        return tmp_clip, True
    return src_path, False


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
) -> dict[str, Any]:
    """Generate a new YouTube Shorts script or refine/edit an existing one using Gemini."""
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )

    from app.services.narrator import WORDS_PER_SEC_BY_LANG

    if not get_gemini_keys():
        raise RuntimeError("No Gemini API key configured in Settings / backend/.env.")
    lang_label = {"english": "English", "hindi": "Hindi (natural Hinglish/Devanagari)", "telugu": "Telugu (natural spoken Telugu)"}.get(language, language)
    wps = WORDS_PER_SEC_BY_LANG.get(language, 2.0)  # type: ignore[arg-type]
    approx_words = max(20, round(duration_sec * wps))

    if current_script.strip() and edit_instruction.strip():
        prompt = (
            f"You are a viral YouTube Shorts scriptwriter.\n"
            f"Here is the user's current script:\n\"\"\"\n{current_script.strip()}\n\"\"\"\n\n"
            f"Apply this edit instruction: {edit_instruction.strip()}\n"
            f"Language: {lang_label}. Target length: ~{approx_words} words ({duration_sec}s).\n"
            f"Return ONLY JSON: {{\"script\": \"...\", \"hook\": \"first 1-sentence hook\"}}"
        )
    else:
        prompt = (
            f"You are a viral YouTube Shorts scriptwriter.\n"
            f"Write a punchy, spoken-word YouTube Shorts voiceover script about:\n{topic.strip() or 'An intriguing everyday fact'}\n"
            f"Language: {lang_label}. Target length: ~{approx_words} words ({duration_sec}s).\n"
            f"Start with a strong 1-sentence scroll-stopping hook, keep sentences short and conversational, and end with a natural payoff.\n"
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
                )
                parsed = _parse_json_safe(getattr(resp, "text", "") or "")
                script_out = str(parsed.get("script") or "").strip()
                if script_out:
                    record_gemini_usage(active_key, model_name, kind="script")
                    return {
                        "script": script_out,
                        "hook": str(parsed.get("hook") or "").strip(),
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


def _align_audio_to_beats(
    audio_path: Path,
    beats: list[dict[str, Any]],
    out_wav: Path,
) -> bool:
    """Split a single continuous TTS audio pass at natural pauses and time-lock each segment to its scene."""
    import wave
    import numpy as np

    if len(beats) < 2 or shutil.which("ffmpeg") is None:
        return False

    sr = 24000
    dec = subprocess.run(
        ["ffmpeg", "-y", "-i", str(audio_path), "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    if dec.returncode != 0 or not dec.stdout:
        return False

    pcm = np.frombuffer(dec.stdout, dtype=np.int16)
    total_samples = len(pcm)
    if total_samples < sr:
        return False

    # 20ms frame RMS energy to locate natural breath/paragraph pauses
    hop = 480  # 20ms at 24kHz
    n_frames = total_samples // hop
    if n_frames < 20:
        return False
    frames = pcm[: n_frames * hop].reshape(n_frames, hop).astype(np.float32)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    quiet_thresh = max(140.0, float(np.percentile(rms, 18)) * 1.6)
    is_quiet = rms < quiet_thresh

    valleys: list[tuple[int, float]] = []
    run_start: int | None = None
    for fi, q in enumerate(is_quiet):
        if q and run_start is None:
            run_start = fi
        elif not q and run_start is not None:
            if fi - run_start >= 5:  # >= 100ms pause
                mid_sample = ((run_start + fi) // 2) * hop
                valleys.append((mid_sample, float(fi - run_start)))
            run_start = None

    word_counts = [max(1, len(str(b.get("narration") or "").split())) for b in beats]
    total_words = sum(word_counts)
    split_points: list[int] = [0]
    cum = 0
    for i in range(len(beats) - 1):
        cum += word_counts[i]
        expected = int((cum / total_words) * total_samples)
        prev = split_points[-1] + int(0.4 * sr)
        search_lo = max(prev, expected - int(3.5 * sr))
        search_hi = min(total_samples - int(0.4 * sr), expected + int(3.5 * sr))
        candidates = [v for v in valleys if search_lo <= v[0] <= search_hi]
        if candidates:
            # Prefer longest pause near expected proportional position
            best = min(candidates, key=lambda v: abs(v[0] - expected) - v[1] * 1200)
            split_points.append(best[0])
        else:
            split_points.append(max(prev, min(total_samples - int(0.4 * sr), expected)))
    split_points.append(total_samples)

    total_video_dur = max(float(beats[-1].get("end_sec") or 0.0), total_samples / sr)
    out_len = int((total_video_dur + 0.5) * sr)
    out_buf = np.zeros(out_len, dtype=np.int16)
    cursor = 0

    for idx, beat in enumerate(beats):
        seg = pcm[split_points[idx] : split_points[idx + 1]]
        if len(seg) == 0:
            continue
        # Trim leading/trailing silence
        nz = np.where(np.abs(seg) > 160)[0]
        if len(nz) > 0:
            pad = int(0.06 * sr)
            seg = seg[max(0, int(nz[0]) - pad) : min(len(seg), int(nz[-1]) + pad)]

        start_s = float(beat.get("start_sec") or 0.0)
        end_s = float(beat.get("end_sec") or (start_s + len(seg) / sr))
        slot_sec = max(0.8, end_s - start_s - 0.10)
        seg_sec = len(seg) / float(sr)

        if seg_sec > slot_sec * 1.02:
            ratio = min(1.24, seg_sec / slot_sec)
            tmp_in = out_wav.parent / f"_seg_in_{uuid.uuid4().hex[:6]}.wav"
            tmp_out = out_wav.parent / f"_seg_out_{uuid.uuid4().hex[:6]}.wav"
            try:
                with wave.open(str(tmp_in), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    wf.writeframes(seg.tobytes())
                p = subprocess.run(
                    ["ffmpeg", "-y", "-i", str(tmp_in), "-af", f"atempo={ratio:.4f}", str(tmp_out)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                )
                if p.returncode == 0 and tmp_out.is_file():
                    with wave.open(str(tmp_out), "rb") as wf_o:
                        seg = np.frombuffer(wf_o.readframes(wf_o.getnframes()), dtype=np.int16)
            finally:
                tmp_in.unlink(missing_ok=True)
                tmp_out.unlink(missing_ok=True)

        place_at = max(cursor, int(start_s * sr))
        needed = place_at + len(seg)
        if needed > len(out_buf):
            out_buf = np.pad(out_buf, (0, needed - len(out_buf)))
        out_buf[place_at : place_at + len(seg)] = seg
        cursor = place_at + len(seg) + int(0.05 * sr)

    # Trim trailing zeros to last spoken sample
    nz_all = np.where(np.abs(out_buf) > 10)[0]
    final_end = min(len(out_buf), int(nz_all[-1]) + int(0.15 * sr)) if len(nz_all) > 0 else len(out_buf)
    with wave.open(str(out_wav), "wb") as wf_final:
        wf_final.setnchannels(1)
        wf_final.setsampwidth(2)
        wf_final.setframerate(sr)
        wf_final.writeframes(out_buf[:final_end].tobytes())
    return out_wav.is_file()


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
) -> dict[str, Any]:
    """Synthesize spoken voiceover audio with multi-key Gemini TTS rotation + model fallback."""
    import edge_tts
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )

    clean_text = (text or "").strip()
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
        tone_hint = "cute, warm, expressive, natural human storyteller" if gemini_voice == "Leda" else "warm, expressive, natural human storyteller"
        tts_prompt = f"Speak the following script aloud in a {tone_hint} voice with natural emotion and pacing. Read ONLY the script:\n\n{clean_text}"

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

    filters: list[str] = []
    if cuteness != 0:
        # Shift formant/brightness while preserving tempo
        factor = max(0.85, min(1.25, 1.0 + (cuteness * 0.004)))
        inv_factor = 1.0 / factor
        filters.append(f"asetrate=24000*{factor:.4f},aresample=24000,atempo={inv_factor:.4f}")
        if cuteness > 0:
            filters.append(f"treble=g={min(6.0, cuteness * 0.12):.1f}")
    if volume_db != 0.0:
        filters.append(f"volume={volume_db:+.1f}dB")

    has_ffmpeg = shutil.which("ffmpeg") is not None
    if filters and has_ffmpeg:
        fx_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.mp3"
        cmd = [
            "ffmpeg", "-y", "-i", str(raw_path),
            "-af", ",".join(filters),
            "-c:a", "libmp3lame", "-q:a", "2",
            str(fx_out),
        ]
        proc = await asyncio.to_thread(
            subprocess.run, cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True
        )
        if proc.returncode == 0 and fx_out.is_file():
            if raw_path != fx_out:
                raw_path.unlink(missing_ok=True)
            out_path = fx_out
            out_name = fx_out.name
        else:
            logger.warning("FFmpeg voice FX failed, falling back to raw/numpy: %s", proc.stderr[-200:])
    elif (volume_db != 0.0 or cuteness != 0 or rate != 0 or pitch != 0) and raw_path.suffix.lower() == ".wav":
        # Pure-Python numpy WAV FX so sliders work even without ffmpeg installed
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
            # Combine rate + cuteness/pitch into playback sample rate shift
            speed_factor = max(0.6, min(1.5, 1.0 + (rate / 100.0) + (cuteness * 0.0025) + (pitch * 0.003)))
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

    audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)
    if auto_fit_to_video and beats and len(beats) >= 2 and has_ffmpeg:
        aligned_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}.wav"
        aligned_ok = await asyncio.to_thread(_align_audio_to_beats, out_path, beats, aligned_out)
        if aligned_ok and aligned_out.is_file():
            out_path.unlink(missing_ok=True)
            out_path = aligned_out
            out_name = aligned_out.name
            audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)
    elif auto_fit_to_video and target_duration_sec > 1.0 and audio_dur > target_duration_sec and has_ffmpeg:
        ratio = audio_dur / max(1.0, target_duration_sec - 0.3)
        if 1.01 < ratio <= 1.25:
            fit_ext = out_path.suffix or ".mp3"
            fit_out = _lab_previews_dir() / f"voice_{uuid.uuid4().hex[:10]}{fit_ext}"
            fit_cmd = [
                "ffmpeg", "-y", "-i", str(out_path),
                "-af", f"atempo={ratio:.4f}",
            ]
            if fit_ext == ".mp3":
                fit_cmd.extend(["-c:a", "libmp3lame", "-q:a", "2"])
            fit_cmd.append(str(fit_out))
            fit_proc = await asyncio.to_thread(
                subprocess.run, fit_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True
            )
            if fit_proc.returncode == 0 and fit_out.is_file():
                out_path.unlink(missing_ok=True)
                out_path = fit_out
                out_name = fit_out.name
                audio_dur = await asyncio.to_thread(_get_audio_duration, out_path)

    return {
        "audio_url": f"/api/lab/media/preview/{out_name}",
        "audio_path": str(out_path),
        "audio_duration_sec": round(audio_dur, 2),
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
) -> dict[str, Any]:
    """Watch the full video frame-by-frame with Gemini, detect scene cuts, and write a scene-locked hook script."""
    import time as _time
    from app.services.gemini_pool import (
        get_gemini_keys,
        get_key_slot_label,
        is_model_exhausted_today,
        record_gemini_usage,
        run_with_gemini_keys,
    )
    from app.services.narrator import WORDS_PER_SEC_BY_LANG, _trim_beat_to_word_budget, detect_video_scenes

    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    if not get_gemini_keys():
        raise RuntimeError("No Gemini API key configured in Settings / backend/.env.")

    v_info = await asyncio.to_thread(probe_video_info, str(src))
    actual_dur = float(v_info.get("duration") or duration_sec or 35.0)
    target_dur = actual_dur if actual_dur >= 3.0 else float(duration_sec or 35.0)

    scenes = await asyncio.to_thread(detect_video_scenes, str(src), target_dur)
    wps = WORDS_PER_SEC_BY_LANG.get(language, 2.0)  # type: ignore[arg-type]
    total_target_words = max(18, round(target_dur * wps))

    scene_lines = []
    for s in scenes:
        s_dur = max(2.0, float(s["end_sec"]) - float(s["start_sec"]))
        w_est = max(4, round(s_dur * wps))
        w_max = max(w_est + 2, round(s_dur * (wps * 1.15)))
        scene_lines.append(
            f"- Beat {s['beat']} ({s['start_sec']:.1f}s -> {s['end_sec']:.1f}s, {s_dur:.1f}s): "
            f"target ~{w_est} words (STRICT MAX {w_max} words)"
        )
    scene_guide = "\n".join(scene_lines)

    lang_label = {
        "english": "English",
        "hindi": "Hindi (natural Hinglish/Devanagari)",
        "telugu": "Telugu (natural spoken Telugu)",
    }.get(language, language)
    extra = f"\nUser instruction: {instruction.strip()}" if instruction.strip() else ""

    prompt = (
        f"Watch this FULL {target_dur:.1f}-second video carefully frame-by-frame and write a viral, spoken-word YouTube Shorts "
        f"voiceover script that stays 100% synced scene-to-scene with what happens on screen.\n"
        f"Language: {lang_label}. Speaking rate: ~{wps:.2f} words/sec.\n"
        f"TOTAL target length: ~{total_target_words} words.{extra}\n\n"
        f"EXACT VISUAL SCENE TIMELINE ({len(scenes)} beats covering 0.0s to {target_dur:.1f}s):\n{scene_guide}\n\n"
        "CRITICAL SYNC & HOOK RULES:\n"
        "1. Output EXACTLY the same number of beats ({len_s}) matching the timestamps above (`beat` 1 to {len_s}).\n"
        "2. For EACH beat, describe ONLY what is happening on screen during that exact [start_sec -> end_sec] window.\n"
        "3. Fast/short scenes MUST stay crisp within their word budget; slow/long scenes MUST have richer storytelling & engaging details to fill their full duration without rushing or leaving dead air.\n"
        "4. Beat 1 MUST open with a strong, curiosity-sparking scroll-stopping hook grounded in the opening visual.\n"
        "5. Final beat MUST end with a natural emotional payoff + brief subscribe nudge before {dur:.1f}s.\n"
        "6. Inside `narration`, write ONLY pure spoken words (no timestamps, no labels, no stage directions).\n"
        "Return ONLY valid JSON:\n"
        "{{\n"
        "  \"hook\": \"first 1-sentence hook\",\n"
        "  \"beats\": [\n"
        "    {{\"beat\": 1, \"start_sec\": 0.0, \"end_sec\": 8.0, \"visual_summary\": \"what happens on screen\", \"narration\": \"spoken lines\"}}\n"
        "  ]\n"
        "}}"
    ).replace("{len_s}", str(len(scenes))).replace("{dur:.1f}", f"{target_dur:.1f}")

    def _run_video_script(active_key: str) -> dict[str, Any]:
        client = genai.Client(api_key=active_key.strip())
        uploaded_file = None
        clip_path: Path | None = None
        is_temp = False
        try:
            try:
                uploaded_file = client.files.upload(file=str(src))
                while uploaded_file.state.name == "PROCESSING":
                    _time.sleep(2.0)
                    uploaded_file = client.files.get(name=uploaded_file.name)
                media_part: Any = uploaded_file
            except Exception:
                clip_path, is_temp = _trim_clip_for_gemini(src)
                media_part = types.Part.from_bytes(data=clip_path.read_bytes(), mime_type="video/mp4")

            last_err: Exception | None = None
            best_parsed: dict[str, Any] | None = None
            best_model = ""
            for model_name in _LAB_MODELS:
                if is_model_exhausted_today(active_key, model_name):
                    continue
                try:
                    # Prefer higher-FPS video sampling when supported so fast cuts in the first minute aren't missed
                    try:
                        fps_part = types.Part(
                            file_data=types.FileData(file_uri=uploaded_file.uri, mime_type="video/mp4"),
                            video_metadata=types.VideoMetadata(fps=2),
                        ) if uploaded_file is not None else media_part
                        contents_payload = [fps_part, prompt]
                    except Exception:
                        contents_payload = [media_part, prompt]

                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents_payload,
                        config=types.GenerateContentConfig(response_mime_type="application/json"),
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

            raw_beats = list(best_parsed.get("beats") or [])
            normalized_beats: list[dict[str, Any]] = []
            for idx, scene in enumerate(scenes):
                src_b = raw_beats[idx] if idx < len(raw_beats) and isinstance(raw_beats[idx], dict) else {}
                s_dur = max(2.0, float(scene["end_sec"]) - float(scene["start_sec"]))
                strict_max_w = max(6, round(s_dur * (wps * 1.18)))
                narration = str(src_b.get("narration") or "").strip()
                if len(narration.split()) > strict_max_w + 2:
                    narration = _trim_beat_to_word_budget(narration, strict_max_w)
                normalized_beats.append({
                    "beat": int(scene["beat"]),
                    "start_sec": float(scene["start_sec"]),
                    "end_sec": float(scene["end_sec"]),
                    "visual_summary": str(src_b.get("visual_summary") or "").strip(),
                    "narration": narration,
                })

            # If total words came back too short (<86% of target), run a fast text-only rebalance pass
            total_words = sum(len(b["narration"].split()) for b in normalized_beats)
            if total_words < int(total_target_words * 0.86) and normalized_beats:
                rebalance_prompt = (
                    f"Some scenes in this {target_dur:.1f}s narration are too short ({total_words}/{total_target_words} words), "
                    f"especially longer scenes. Expand ONLY the under-filled beats in {lang_label} using their `visual_summary` "
                    f"so every beat matches its scene duration (~{wps:.2f} words/sec). Keep exact same {len(scenes)} beats & timestamps.\n"
                    f"Timeline:\n{scene_guide}\n\n"
                    f"Draft JSON:\n{json.dumps({'beats': normalized_beats}, ensure_ascii=False)}"
                )
                try:
                    exp_resp = client.models.generate_content(
                        model=best_model,
                        contents=rebalance_prompt,
                        config=types.GenerateContentConfig(response_mime_type="application/json"),
                    )
                    exp_parsed = _parse_json_safe(getattr(exp_resp, "text", "") or "")
                    exp_beats = list((exp_parsed or {}).get("beats") or [])
                    if len(exp_beats) == len(scenes):
                        rebuilt: list[dict[str, Any]] = []
                        for idx, scene in enumerate(scenes):
                            eb = exp_beats[idx] if isinstance(exp_beats[idx], dict) else {}
                            s_dur = max(2.0, float(scene["end_sec"]) - float(scene["start_sec"]))
                            strict_max_w = max(6, round(s_dur * (wps * 1.18)))
                            narr = str(eb.get("narration") or normalized_beats[idx]["narration"]).strip()
                            if len(narr.split()) > strict_max_w + 2:
                                narr = _trim_beat_to_word_budget(narr, strict_max_w)
                            rebuilt.append({
                                "beat": int(scene["beat"]),
                                "start_sec": float(scene["start_sec"]),
                                "end_sec": float(scene["end_sec"]),
                                "visual_summary": str(eb.get("visual_summary") or normalized_beats[idx]["visual_summary"]).strip(),
                                "narration": narr,
                            })
                        if sum(len(b["narration"].split()) for b in rebuilt) > total_words:
                            normalized_beats = rebuilt
                except Exception:
                    pass

            record_gemini_usage(active_key, best_model, kind="script")
            full_script = "\n\n".join(b["narration"] for b in normalized_beats if b["narration"]).strip()
            wc = len(full_script.split())
            return {
                "script": full_script,
                "hook": str(best_parsed.get("hook") or (normalized_beats[0]["narration"] if normalized_beats else "")).strip(),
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
            if is_temp and clip_path is not None:
                clip_path.unlink(missing_ok=True)

    return await asyncio.to_thread(run_with_gemini_keys, _run_video_script)


async def generate_youtube_package(
    script_text: str,
    topic: str = "",
    language: str = "english",
    instruction: str = "",
    section: str = "all",
) -> dict[str, Any]:
    """Generate YouTube Metadata, Video Banner, and Subscribe CTA in a single AI call (or regenerate one section)."""
    from app.services.gemini_pool import get_gemini_keys

    keys = get_gemini_keys()
    if not keys:
        raise RuntimeError("No Gemini API key configured in Settings / backend/.env.")
    client = genai.Client(api_key=keys[0].strip())
    context_text = script_text.strip() or topic.strip() or "YouTube Shorts video"
    extra = f"\nUser instruction/style preference: {instruction.strip()}" if instruction.strip() else ""
    focus = f"Focus especially on regenerating the '{section}' section." if section != "all" else ""

    prompt = (
        f"You are a YouTube Shorts growth strategist.\n"
        f"Based on this script/topic ({language}):\n\"\"\"\n{context_text}\n\"\"\"{extra}\n{focus}\n\n"
        f"Generate a complete YouTube Shorts launch package in ONE JSON object:\n"
        f"{{\n"
        f"  \"title\": \"<52 chars punchy mobile-safe YouTube Shorts title with #Shorts\",\n"
        f"  \"description\": \"2-3 short lines + relevant hashtags\",\n"
        f"  \"tags\": [\"tag1\", \"tag2\", \"tag3\", \"tag4\", \"tag5\"],\n"
        f"  \"banner_text\": \"SHORT 2-5 WORD TOP VIDEO BANNER HOOK\",\n"
        f"  \"banner_style\": \"bold_yellow\" | \"clean_white\" | \"neon_red\",\n"
        f"  \"subscribe_enabled\": true,\n"
        f"  \"subscribe_text\": \"Subscribe for more!\",\n"
        f"  \"subscribe_at_sec\": 2.5\n"
        f"}}\n"
        f"Return ONLY valid JSON."
    )

    last_err: Exception | None = None
    for model_name in _LAB_MODELS:
        try:
            resp = await asyncio.to_thread(
                client.models.generate_content,
                model=model_name,
                contents=[prompt],
            )
            parsed = _parse_json_safe(getattr(resp, "text", "") or "")
            if parsed:
                return {
                    "title": str(parsed.get("title") or "").strip(),
                    "description": str(parsed.get("description") or "").strip(),
                    "tags": [str(t).strip() for t in (parsed.get("tags") or []) if str(t).strip()],
                    "banner_text": str(parsed.get("banner_text") or "").strip(),
                    "banner_style": str(parsed.get("banner_style") or "bold_yellow").strip(),
                    "subscribe_enabled": bool(parsed.get("subscribe_enabled", True)),
                    "subscribe_text": str(parsed.get("subscribe_text") or "Subscribe").strip(),
                    "subscribe_at_sec": float(parsed.get("subscribe_at_sec") or 2.5),
                    "model_used": model_name,
                }
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"Package generation failed: {last_err}")


async def render_youtube_lab_preview(
    audio_path: Optional[str] = None,
    script_text: str = "",
    voice: str = "en-US-AndrewNeural",
    rate: int = 0,
    pitch: int = 0,
    banner_text: str = "",
    subscribe_enabled: bool = True,
    subscribe_text: str = "Subscribe",
    source_video_path: Optional[str] = None,
) -> dict[str, Any]:
    """Render a playable 9:16 YouTube Shorts preview with voiceover, video banner, and subscribe CTA."""
    from app.services.fx_renderer import _draw_subscribe_cta, apply_text_overlay

    resolved_audio = Path(audio_path) if audio_path and Path(audio_path).is_file() else None
    if not resolved_audio and script_text.strip():
        voice_res = await generate_lab_voice(script_text, voice=voice, rate=rate, pitch=pitch)
        resolved_audio = Path(voice_res["audio_path"])

    bg_video = Path(source_video_path) if source_video_path and Path(source_video_path).is_file() else _find_sample_library_video()
    if not bg_video:
        raise FileNotFoundError("No sample video found in library. Upload or download a video first to preview.")

    out_name = f"yt_lab_{uuid.uuid4().hex[:10]}.mp4"
    out_path = _lab_previews_dir() / out_name
    work_path = _lab_previews_dir() / f"tmp_{out_name}"

    if resolved_audio:
        bg_info = await asyncio.to_thread(probe_video_info, str(bg_video))
        bg_dur = float(bg_info.get("duration") or 0.0)
        aud_dur = await asyncio.to_thread(_get_audio_duration, resolved_audio)

        # If audio is slightly longer than the video, gently speed-fit audio instead of looping the video out of sync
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
        if audio_filter:
            cmd.extend(["-af", audio_filter])
        cmd.extend([
            "-shortest",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "192k",
            str(work_path),
        ])
        proc = await asyncio.to_thread(
            subprocess.run, cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True
        )
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg mux failed: {proc.stderr[-400:]}")
    else:
        shutil.copy2(bg_video, work_path)

    current = work_path
    if banner_text.strip():
        banner_out = _lab_previews_dir() / f"ban_{out_name}"
        await asyncio.to_thread(apply_text_overlay, str(current), str(banner_out), banner_text.strip())
        current.unlink(missing_ok=True)
        current = banner_out

    if subscribe_enabled:
        sub_out = _lab_previews_dir() / f"sub_{out_name}"
        try:
            await asyncio.to_thread(_draw_subscribe_cta, str(current), str(sub_out), subscribe_text.strip() or "Subscribe")
            current.unlink(missing_ok=True)
            current = sub_out
        except Exception:
            pass

    if current != out_path:
        shutil.move(str(current), str(out_path))

    return {
        "video_url": f"/api/lab/media/preview/{out_name}",
        "video_path": str(out_path),
    }

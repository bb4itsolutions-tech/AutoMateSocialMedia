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
    "gemini-flash-latest",
    "gemini-3-flash-preview",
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

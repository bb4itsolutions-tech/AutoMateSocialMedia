import asyncio
from contextlib import suppress
import logging
from pathlib import Path
import shutil
import subprocess

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import selectinload
from sqlmodel import Session, select

from app.config import settings
from app.database import get_session
from app.models import Job, JobConfirm, JobCreate, JobRead, JobStatus, Metadata
from app.services.ai_director import VibeType, _probe_duration, generate_edit_plan
from app.services.ai_metadata import generate_metadata
from app.services.caption_gen import CaptionMode, CaptionStyle, generate_video_captions
from app.services.fx_renderer import render_ai_effects
from app.services.ig_techniques.edit_history import save_studio
from app.services.learning_memory import (
    build_learning_context,
    record_editing_choice,
    record_job_edit_recipe,
    record_narration_choice,
)
from app.services.narrator import (
    CaptionScriptMode,
    NarratorLanguage,
    NarratorTone,
    VoiceProfile,
    ScriptTooShortError,
    generate_narrator_script,
    probe_video_info,
    render_narrated_video,
)
from app.services.pipeline import instagram_job, run_pipeline, run_youtube_upload
from app.services.scheduler import get_scheduler_config
from app.services.thumbnail_gen import generate_ai_thumbnail
from app.services.video_editor import OverlayPosition, OverlayStyle, apply_text_overlay
from app.websocket import ws_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

# Keep strong references to running asyncio tasks to prevent GC and allow cancellation.
_active_tasks: dict[str, asyncio.Task[None]] = {}


def _register_task(job_id: str, task: asyncio.Task[None]) -> None:
    _active_tasks[job_id] = task

    def _cleanup(finished: asyncio.Task[None]) -> None:
        if _active_tasks.get(job_id) is finished:
            _active_tasks.pop(job_id, None)
        if not finished.cancelled():
            exc = finished.exception()
            if exc is not None:
                logger.error("Unhandled background task error for job %s: %s", job_id, exc)

    task.add_done_callback(_cleanup)


def _get_job_with_relations(session: Session, job_id: str) -> Job | None:
    statement = (
        select(Job)
        .where(Job.id == job_id)
        .options(selectinload(Job.job_metadata), selectinload(Job.youtube_result))
    )
    return session.exec(statement).first()


@router.post("", response_model=JobRead, status_code=status.HTTP_201_CREATED)
async def create_job(
    payload: JobCreate,
    session: Session = Depends(get_session),
) -> JobRead:
    """Create a new Instagram-to-YouTube job and start the pipeline in the background."""
    job = Job(
        instagram_url=payload.instagram_url,
        status=JobStatus.QUEUED,
    )
    session.add(job)
    session.commit()
    session.refresh(job)

    metadata = Metadata(job_id=job.id)
    session.add(metadata)
    session.commit()

    loaded_job = _get_job_with_relations(session, job.id)
    assert loaded_job is not None

    task = asyncio.create_task(
        run_pipeline(
            job_id=job.id,
            instagram_url=job.instagram_url,
            settings=settings,
            ws_manager=ws_manager,
        )
    )
    _register_task(job.id, task)

    return JobRead.from_job(loaded_job)


class VideoOverlayRequest(BaseModel):
    text: str = ""
    position: OverlayPosition = "top"
    style: OverlayStyle = "dark"
    font_size: int = 40
    reset: bool = False


@router.post("/{job_id}/overlay", response_model=JobRead)
async def apply_job_overlay(
    job_id: str,
    payload: VideoOverlayRequest,
    session: Session = Depends(get_session),
) -> JobRead:
    """Burn a styled top/bottom text banner onto the job's video (or reset to original)."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    if not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Downloaded video file is not available",
        )

    current_path = Path(job.video_path)
    original_backup = current_path.parent / f"original{current_path.suffix}"
    if not original_backup.is_file():
        shutil.copy2(current_path, original_backup)

    if payload.reset:
        for sb in current_path.parent.glob("speed_base*"):
            with suppress(OSError):
                sb.unlink()
        shutil.copy2(original_backup, current_path)
        job.video_path = str(original_backup)
        session.add(job)
        session.commit()
        loaded = _get_job_with_relations(session, job_id)
        assert loaded is not None
        return JobRead.from_job(loaded)

    if not payload.text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Overlay text cannot be empty",
        )

    edited_path = current_path.parent / f"edited_{int(asyncio.get_running_loop().time() * 1000)}{current_path.suffix}"
    # Remove older edited_*.mp4 files to keep disk clean
    for old in current_path.parent.glob("edited_*"):
        with suppress(OSError):
            old.unlink()

    try:
        await apply_text_overlay(
            input_path=str(original_backup),
            output_path=str(edited_path),
            text=payload.text.strip(),
            position=payload.position,
            style=payload.style,
            font_size=payload.font_size,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    job.video_path = str(edited_path)
    session.add(job)
    session.commit()

    record_editing_choice(hook_text=payload.text.strip())

    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return JobRead.from_job(loaded)


@router.post("/{job_id}/suggest-hook")
async def suggest_job_hook(
    job_id: str,
    session: Session = Depends(get_session),
) -> dict[str, str]:
    """Use Gemini AI (multimodal) to suggest a punchy on-screen hook for the video."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    meta = job.job_metadata
    is_yt_url = "youtube.com" in (job.instagram_url or "").lower() or "youtu.be" in (job.instagram_url or "").lower()
    result = await generate_metadata(
        ig_caption=(meta.ig_caption if meta else "") or "",
        ig_username=(meta.ig_username if meta else "") or "",
        api_key=settings.GEMINI_API_KEY,
        video_path=job.video_path,
        learning_context=build_learning_context(session),
        narration_language=None if is_yt_url else "english",
    )
    return {"hook_text": result.get("ai_hook_text", result.get("ai_title", ""))}


class AiEditRequest(BaseModel):
    vibe: VibeType = "auto"
    enabled_effects: list[str] | None = None
    generate_thumbnail: bool = True
    hook_text_override: str | None = None
    captions_enabled: bool = False
    caption_mode: CaptionMode = "romanized"
    subscribe_cta: bool = False
    subscribe_text: str = "Subscribe for more"
    mirror_horizontal: bool = False
    render_hook_banner: bool = False


class CaptionsRequest(BaseModel):
    caption_mode: CaptionMode = "romanized"
    caption_style: CaptionStyle = "auto"


class SubscribeCtaRequest(BaseModel):
    subscribe_text: str = "Subscribe for more"


@router.post("/{job_id}/captions", response_model=JobRead)
async def add_job_captions(
    job_id: str,
    payload: CaptionsRequest,
    session: Session = Depends(get_session),
) -> JobRead:
    """Transcribe Hindi/Telugu/English speech & lyrics and burn styled kinetic captions."""
    job = _get_job_with_relations(session, job_id)
    if job is None or not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(status_code=404, detail="Job or video file not found")

    current_path = Path(job.video_path)
    original_backup = current_path.parent / f"original{current_path.suffix}"
    if not original_backup.is_file():
        shutil.copy2(current_path, original_backup)

    duration = _probe_duration(str(current_path))
    cap_res = await generate_video_captions(
        video_path=str(original_backup),
        duration=duration,
        api_key=settings.GEMINI_API_KEY,
        mode=payload.caption_mode,
        style=payload.caption_style,
        learning_context=build_learning_context(session),
    )
    captions = cap_res.get("captions") or []
    chosen_style = cap_res.get("style", "hormozi")
    if not captions:
        raise HTTPException(
            status_code=400,
            detail="No spoken voice detected in this video (background music/songs are ignored).",
        )

    record_editing_choice(caption_style=chosen_style, caption_mode=payload.caption_mode)
    record_job_edit_recipe(job_id=job_id, caption_style=chosen_style, caption_mode=payload.caption_mode)

    ts = int(asyncio.get_running_loop().time() * 1000)
    edited_path = current_path.parent / f"edited_{ts}{current_path.suffix}"
    edl = {
        "vibe": "minimal",
        "color_grade": "none",
        "duration": duration,
        "segments": [],
        "captions": captions,
        "preserve_timeline": True,
        "caption_style": chosen_style,
        "subscribe_cta": False,
    }
    await render_ai_effects(input_path=str(current_path), output_path=str(edited_path), edl=edl)
    for old in current_path.parent.glob("edited_*"):
        if old != edited_path:
            with suppress(OSError):
                old.unlink()
    for sb in current_path.parent.glob("speed_base*"):
        with suppress(OSError):
            sb.unlink()

    if job.job_metadata is not None:
        narrated_lines = " ".join(str(b.get("narration") or "") for b in beats).strip()
        existing_cap = (job.job_metadata.ig_caption or "").strip()
        if existing_cap.startswith("[Narration Language:"):
            # Strip previous narration prefix so re-narrating updates cleanly
            existing_cap = existing_cap.split("\n\n", 1)[1] if "\n\n" in existing_cap else ""
        prefix = (
            f"[Narration Language: {payload.language}] "
            f"{f'Story Theme: {series_context}. ' if series_context else ''}"
            f"{f'Banner Hook: {hook_headline}. ' if hook_headline else ''}"
            f"{f'Story Voiceover: {narrated_lines[:1200]}.' if narrated_lines else ''}"
        ).strip()
        job.job_metadata.ig_caption = f"{prefix}\n\n{existing_cap}".strip() if existing_cap else prefix
        session.add(job.job_metadata)

    job.video_path = str(edited_path)
    session.add(job)
    session.commit()
    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return JobRead.from_job(loaded)


class NarrateBeat(BaseModel):
    beat: int
    start_sec: float = 0.0
    end_sec: float = 6.0
    speaker: str = "narrator"
    characters: str = ""
    emotion: str = "warm"
    visual: str = ""
    narration: str = ""
    caption_text: str = ""


class NarrateScriptRequest(BaseModel):
    language: NarratorLanguage = "english"
    caption_script: CaptionScriptMode = "native"
    tone: NarratorTone = "satire"


class NarrateRequest(BaseModel):
    language: NarratorLanguage = "english"
    caption_script: CaptionScriptMode = "native"
    tone: NarratorTone = "satire"
    voice_profile: VoiceProfile = "cute_female"
    voice_override: str | None = None
    include_captions: bool = True
    clean_2d_hook: bool = True
    show_progress_bar: bool = True
    include_subscribe_cta: bool = True
    subscribe_text: str = "Subscribe for more"
    hook_headline: str | None = None
    series_context: str | None = None
    music_mood: str | None = None
    music_bpm: int | None = None
    thumbnail_timestamp: float | None = None
    duck_original_audio: float = 0.25
    rate: int = 5
    pitch: int = 2
    volume_db: float = 3.0
    cuteness: int = 20
    allow_edge_fallback: bool = False
    use_whisper_sync: bool = True
    custom_beats: list[NarrateBeat] | None = None


@router.post("/{job_id}/narrate-script")
async def generate_job_narrator_script(
    job_id: str,
    payload: NarrateScriptRequest,
    session: Session = Depends(get_session),
) -> dict:
    """Step 1: Detect scenes, series theme, character gender/speech, and generate an editable scene-locked script."""
    job = _get_job_with_relations(session, job_id)
    if job is None or not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(status_code=404, detail="Job or video file not found")

    current_path = Path(job.video_path)
    original_backup = current_path.parent / f"original{current_path.suffix}"
    if not original_backup.is_file():
        shutil.copy2(current_path, original_backup)

    try:
        return await generate_narrator_script(
            video_path=str(original_backup),
            api_key=settings.GEMINI_API_KEY,
            language=payload.language,
            caption_script=payload.caption_script,
            tone=payload.tone,
            learning_context=build_learning_context(session),
            allow_short_draft=True,
        )
    except ScriptTooShortError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{job_id}/narrate")
async def narrate_job_video(
    job_id: str,
    payload: NarrateRequest,
    session: Session = Depends(get_session),
) -> dict:
    """Step 2 (or 1-shot): Synthesize scene-locked voiceover, pause for character speech, and burn synced captions."""
    job = _get_job_with_relations(session, job_id)
    if job is None or not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(status_code=404, detail="Job or video file not found")

    current_path = Path(job.video_path)
    original_backup = current_path.parent / f"original{current_path.suffix}"
    if not original_backup.is_file():
        shutil.copy2(current_path, original_backup)

    script_edited = bool(payload.custom_beats)
    if payload.custom_beats:
        beats = [b.model_dump() for b in payload.custom_beats]
        model_used = "custom_edited"
        hook_headline = (payload.hook_headline or "").strip()
        series_context = (payload.series_context or "").strip()
        voice_profile = payload.voice_profile
        music_mood = str(payload.music_mood or "cozy_lofi")
        music_bpm = int(payload.music_bpm or 84)
        thumb_ts = float(payload.thumbnail_timestamp or 1.5)
    else:
        try:
            script_res = await generate_narrator_script(
                video_path=str(original_backup),
                api_key=settings.GEMINI_API_KEY,
                language=payload.language,
                caption_script=payload.caption_script,
                tone=payload.tone,
                learning_context=build_learning_context(session),
            )
        except ScriptTooShortError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        beats = script_res["beats"]
        model_used = script_res["model"]
        hook_headline = (payload.hook_headline or script_res.get("hook_headline") or "").strip()
        series_context = (payload.series_context or script_res.get("series_context") or "").strip()
        voice_profile = payload.voice_profile or script_res.get("suggested_voice_profile", "cute_female")
        music_mood = str(script_res.get("music_mood") or "cozy_lofi")
        music_bpm = int(script_res.get("music_bpm") or 84)
        thumb_ts = float(script_res.get("thumbnail_timestamp") or 1.5)

    ts = int(asyncio.get_running_loop().time() * 1000)
    edited_path = current_path.parent / f"edited_{ts}{current_path.suffix}"
    thumb_path = current_path.parent / f"ai_thumb_{ts}.jpg"
    for old in current_path.parent.glob("ai_thumb_*"):
        with suppress(OSError):
            old.unlink()
    try:
        render_res = await render_narrated_video(
        input_path=str(original_backup),
        output_path=str(edited_path),
        beats=beats,
        api_key=settings.GEMINI_API_KEY,
        language=payload.language,
        caption_script=payload.caption_script,
        voice_profile=voice_profile,
        tone=payload.tone,
        voice_override=payload.voice_override,
        include_captions=payload.include_captions,
        duck_original_audio=payload.duck_original_audio,
        clean_2d_hook=payload.clean_2d_hook,
        hook_headline=hook_headline,
        show_progress_bar=payload.show_progress_bar,
        include_subscribe_cta=payload.include_subscribe_cta,
        subscribe_text=payload.subscribe_text,
        music_mood=music_mood,
        music_bpm=music_bpm,
        thumbnail_timestamp=thumb_ts,
        prepend_hook_cover=True,
        thumbnail_output_path=str(thumb_path),
        rate=payload.rate,
        pitch=payload.pitch,
        volume_db=payload.volume_db,
        cuteness=payload.cuteness,
        allow_edge_fallback=payload.allow_edge_fallback,
        use_whisper_sync=payload.use_whisper_sync,
        )
    except ScriptTooShortError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    for old in current_path.parent.glob("edited_*"):
        if old != edited_path:
            with suppress(OSError):
                old.unlink()
    for sb in current_path.parent.glob("speed_base*"):
        with suppress(OSError):
            sb.unlink()

    if job.job_metadata is not None:
        narrated_lines = " ".join(str(b.get("narration") or "") for b in beats).strip()
        existing_cap = (job.job_metadata.ig_caption or "").strip()
        if existing_cap.startswith("[Narration Language:"):
            # Strip previous narration prefix so re-narrating updates cleanly
            existing_cap = existing_cap.split("\n\n", 1)[1] if "\n\n" in existing_cap else ""
        prefix = (
            f"[Narration Language: {payload.language}] "
            f"{f'Story Theme: {series_context}. ' if series_context else ''}"
            f"{f'Banner Hook: {hook_headline}. ' if hook_headline else ''}"
            f"{f'Story Voiceover: {narrated_lines[:1200]}.' if narrated_lines else ''}"
        ).strip()
        job.job_metadata.ig_caption = f"{prefix}\n\n{existing_cap}".strip() if existing_cap else prefix
        session.add(job.job_metadata)

    hook_line = next((b["narration"] for b in beats if b.get("narration")), None)
    record_narration_choice(
        language=payload.language,
        caption_script=payload.caption_script,
        tone=payload.tone,
        hook_line=hook_line,
        voice_profile=voice_profile,
        series_context=series_context,
        script_edited=script_edited,
    )
    record_job_edit_recipe(
        job_id=job_id,
        hook_text=hook_headline,
        narrator_language=payload.language,
        narrator_tone=payload.tone,
        voice_profile=voice_profile,
        caption_mode=payload.caption_script,
    )

    job.video_path = str(edited_path)
    if thumb_path.is_file():
        job.thumbnail_path = str(thumb_path)
    session.add(job)
    session.commit()
    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return {
        "job": JobRead.from_job(loaded),
        "beats": beats,
        "hook_headline": hook_headline,
        "series_context": series_context,
        "model": model_used,
        **render_res,
    }


@router.post("/{job_id}/subscribe-cta", response_model=JobRead)
async def add_job_subscribe_cta(
    job_id: str,
    payload: SubscribeCtaRequest,
    session: Session = Depends(get_session),
) -> JobRead:
    """Add a smooth animated Subscribe CTA pill in the final 2.5 seconds of the current video."""
    job = _get_job_with_relations(session, job_id)
    if job is None or not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(status_code=404, detail="Job or video file not found")

    current_path = Path(job.video_path)
    original_backup = current_path.parent / f"original{current_path.suffix}"
    if not original_backup.is_file():
        shutil.copy2(current_path, original_backup)

    duration = _probe_duration(str(current_path))
    ts = int(asyncio.get_running_loop().time() * 1000)
    edited_path = current_path.parent / f"edited_{ts}{current_path.suffix}"
    edl = {
        "vibe": "minimal",
        "color_grade": "none",
        "duration": duration,
        "segments": [],
        "captions": [],
        "subscribe_cta": True,
        "preserve_timeline": True,
        "subscribe_text": (payload.subscribe_text or "Subscribe for more").strip()[:36],
    }
    await render_ai_effects(input_path=str(current_path), output_path=str(edited_path), edl=edl)
    for old in current_path.parent.glob("edited_*"):
        if old != edited_path:
            with suppress(OSError):
                old.unlink()
    for sb in current_path.parent.glob("speed_base*"):
        with suppress(OSError):
            sb.unlink()

    if job.job_metadata is not None:
        narrated_lines = " ".join(str(b.get("narration") or "") for b in beats).strip()
        existing_cap = (job.job_metadata.ig_caption or "").strip()
        if existing_cap.startswith("[Narration Language:"):
            # Strip previous narration prefix so re-narrating updates cleanly
            existing_cap = existing_cap.split("\n\n", 1)[1] if "\n\n" in existing_cap else ""
        prefix = (
            f"[Narration Language: {payload.language}] "
            f"{f'Story Theme: {series_context}. ' if series_context else ''}"
            f"{f'Banner Hook: {hook_headline}. ' if hook_headline else ''}"
            f"{f'Story Voiceover: {narrated_lines[:1200]}.' if narrated_lines else ''}"
        ).strip()
        job.job_metadata.ig_caption = f"{prefix}\n\n{existing_cap}".strip() if existing_cap else prefix
        session.add(job.job_metadata)

    job.video_path = str(edited_path)
    session.add(job)
    session.commit()
    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return JobRead.from_job(loaded)


@router.post("/{job_id}/ai-edit")
async def ai_edit_job(
    job_id: str,
    payload: AiEditRequest,
    session: Session = Depends(get_session),
) -> dict:
    """Run Gemini AI Director + OpenCV/MediaPipe FX Renderer + AI Thumbnail Generator."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    if not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Downloaded video file is not available",
        )

    current_path = Path(job.video_path)
    original_backup = current_path.parent / f"original{current_path.suffix}"
    if not original_backup.is_file():
        shutil.copy2(current_path, original_backup)

    meta = job.job_metadata
    cfg = get_scheduler_config()
    ig_cfg_style = str(cfg.get("ig_edit_style") or "edit_engine")
    if (
        instagram_job(job.instagram_url)
        and ig_cfg_style in {"edit_engine", "smart_engine", "kinetic_text"}
        and cfg.get("enable_ai_fx", True)
        and payload.enabled_effects is None
    ):
        from app.services.edit_engine_runner import render_with_engine
        from app.services.scheduler import _derive_ig_hook_text

        ts = int(asyncio.get_running_loop().time() * 1000)
        edited_path = current_path.parent / f"directed_{ts}{current_path.suffix}"
        is_kinetic = ig_cfg_style == "kinetic_text"
        hook_txt = (
            payload.hook_text_override.strip()[:60]
            if (payload.hook_text_override and payload.hook_text_override.strip())
            else _derive_ig_hook_text({"ig_caption": (meta.ig_caption if meta else "") or ""})
        )
        ee_res = await render_with_engine(
            str(original_backup),
            str(edited_path),
            style=ig_cfg_style,
            use_speech=None if payload.captions_enabled else False,
            mirror_horizontal=bool(payload.mirror_horizontal or cfg.get("ig_mirror_flip")),
            hook_text="" if is_kinetic else hook_txt,
            render_hook_banner=bool(payload.render_hook_banner and hook_txt) and not is_kinetic,
            subscribe_cta=bool(payload.subscribe_cta) and not is_kinetic,
            subscribe_text=(payload.subscribe_text or "Subscribe for more").strip()[:36],
        )
        fx_list = sorted({e.get("type", "") for e in ((ee_res.get("plan") or {}).get("events") or []) if e.get("type")})
        record_editing_choice(
            vibe="cinematic",
            effects=fx_list or [ig_cfg_style],
            hook_text=hook_txt,
        )
        job.video_path = str(edited_path)
        session.add(job)
        session.commit()
        session.refresh(job)
        return JobRead.from_job(job)

    auto = (instagram_job(job.instagram_url) and ig_cfg_style == "auto_director"
            and cfg.get("enable_ai_fx", True) and payload.enabled_effects is None)
    edl = await generate_edit_plan(
        video_path=str(original_backup),
        ig_caption=(meta.ig_caption if meta else "") or "",
        vibe=payload.vibe,
        api_key=settings.GEMINI_API_KEY,
        enabled_effects=payload.enabled_effects,
        ig_edit_style="auto_director" if auto else ("auto" if payload.enabled_effects is None else None),
        learning_context=build_learning_context(session),
    )

    if not auto and payload.hook_text_override and payload.hook_text_override.strip():
        edl["hook_text"] = payload.hook_text_override.strip()[:60]

    if payload.captions_enabled and not auto:
        cap_res = await generate_video_captions(
            video_path=str(original_backup),
            duration=float(edl.get("duration", 15.0)),
            api_key=settings.GEMINI_API_KEY,
            mode=payload.caption_mode,
        )
        edl["captions"] = cap_res.get("captions") or []
    else:
        edl["captions"] = []

    edl["subscribe_cta"] = payload.subscribe_cta and not auto
    edl["subscribe_text"] = (payload.subscribe_text or "Subscribe for more").strip()[:36]
    edl["mirror_horizontal"] = bool(payload.mirror_horizontal or (auto and cfg.get("ig_mirror_flip")))
    edl["preserve_timeline"] = True
    edl["render_hook_banner"] = bool(
        not auto and payload.render_hook_banner and edl.get("hook_text")
        and (payload.hook_text_override or not edl.get("suppress_hook_banner"))
    )

    record_editing_choice(
        vibe=edl.get("vibe"),
        effects=[s.get("effect", "") for s in edl.get("segments", []) if s.get("effect")],
        hook_text=edl.get("hook_text"),
    )

    ts = int(asyncio.get_running_loop().time() * 1000)
    prefix = "directed" if auto else "edited"
    edited_path = current_path.parent / f"{prefix}_{ts}{current_path.suffix}"
    try:
        await render_ai_effects(
            input_path=str(original_backup),
            output_path=str(edited_path),
            edl=edl,
        )
        if auto:
            save_studio(edited_path,edl)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"FX render failed: {exc}",
        ) from exc

    for old in current_path.parent.glob("edited_*"):
        if old != edited_path:
            with suppress(OSError):
                old.unlink()
    job.video_path = str(edited_path)

    if payload.generate_thumbnail:
        thumb_path = current_path.parent / f"ai_thumb_{ts}.jpg"
        for old in current_path.parent.glob("ai_thumb_*"):
            with suppress(OSError):
                old.unlink()
        try:
            await generate_ai_thumbnail(
                video_path=str(original_backup),
                output_path=str(thumb_path),
                hook_text=edl.get("hook_text", "WATCH THIS"),
                timestamp_sec=float(edl.get("thumbnail_timestamp", 1.5)),
            )
            job.thumbnail_path = str(thumb_path)
        except Exception as exc:
            logger.warning("AI thumbnail generation failed: %s", exc)

    session.add(job)
    session.commit()

    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return {
        "job": JobRead.from_job(loaded),
        "edl": edl,
    }


@router.get("", response_model=list[JobRead])
def list_jobs(session: Session = Depends(get_session)) -> list[JobRead]:
    """List all pipeline jobs ordered newest-first with metadata and results."""
    statement = (
        select(Job)
        .options(selectinload(Job.job_metadata), selectinload(Job.youtube_result))
        .order_by(Job.created_at.desc())
    )
    jobs = session.exec(statement).all()
    return [JobRead.from_job(job) for job in jobs]


class BatchJobsRequest(BaseModel):
    urls: list[str]


async def _run_batch_sequentially(job_items: list[tuple[str, str]]) -> None:
    for j_id, ig_url in job_items:
        await run_pipeline(
            job_id=j_id,
            instagram_url=ig_url,
            settings=settings,
            ws_manager=ws_manager,
        )


@router.post("/batch", response_model=list[JobRead], status_code=status.HTTP_201_CREATED)
async def create_batch_jobs(
    payload: BatchJobsRequest,
    session: Session = Depends(get_session),
) -> list[JobRead]:
    """Create multiple jobs from selected Instagram URLs and process them sequentially."""
    clean_urls = [u.strip() for u in payload.urls if u and u.strip()]
    if not clean_urls:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one Instagram URL is required.",
        )

    created_reads: list[JobRead] = []
    batch_queue: list[tuple[str, str]] = []

    for ig_url in clean_urls[:20]:
        job = Job(instagram_url=ig_url, status=JobStatus.QUEUED)
        session.add(job)
        session.commit()
        session.refresh(job)

        metadata = Metadata(job_id=job.id)
        session.add(metadata)
        session.commit()

        loaded = _get_job_with_relations(session, job.id)
        if loaded is not None:
            created_reads.append(JobRead.from_job(loaded))
            batch_queue.append((job.id, job.instagram_url))

    if batch_queue:
        task = asyncio.create_task(_run_batch_sequentially(batch_queue))
        _register_task(f"batch-{batch_queue[0][0]}", task)

    return created_reads


@router.get("/{job_id}", response_model=JobRead)
def get_job(
    job_id: str,
    session: Session = Depends(get_session),
) -> JobRead:
    """Get a single job detail by ID."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )
    return JobRead.from_job(job)


@router.put("/{job_id}/confirm", response_model=JobRead)
async def confirm_job(
    job_id: str,
    payload: JobConfirm,
    session: Session = Depends(get_session),
) -> JobRead:
    """Confirm edited metadata and start the YouTube upload step."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    if job.status not in (JobStatus.REVIEWING, JobStatus.FAILED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job cannot be confirmed while in '{job.status.value}' status",
        )

    if not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Downloaded video file is not available for upload",
        )

    meta = job.job_metadata
    if meta is None:
        meta = Metadata(job_id=job.id)

    meta.final_title = payload.final_title
    meta.final_description = payload.final_description
    meta.final_tags = payload.final_tags
    meta.privacy = payload.privacy
    meta.category = payload.category
    session.add(meta)

    job.status = JobStatus.UPLOADING
    job.error_message = None
    session.add(job)
    session.commit()

    loaded_job = _get_job_with_relations(session, job.id)
    assert loaded_job is not None

    task = asyncio.create_task(
        run_youtube_upload(
            job_id=job.id,
            settings=settings,
            ws_manager=ws_manager,
            target_channel=payload.target_channel,
        )
    )
    _register_task(job.id, task)

    return JobRead.from_job(loaded_job)


@router.post("/{job_id}/stop", response_model=JobRead)
async def stop_job_processing(
    job_id: str,
    session: Session = Depends(get_session),
) -> JobRead:
    """Stop any active background download/AI/upload task for this job without deleting it."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    active_task = _active_tasks.pop(job_id, None)
    if active_task is not None and not active_task.done():
        active_task.cancel()
        with suppress(asyncio.CancelledError):
            await active_task

    if job.video_path and Path(job.video_path).is_file():
        job.status = JobStatus.REVIEWING
        job.error_message = "Stopped by user — ready to edit or retry."
    else:
        job.status = JobStatus.FAILED
        job.error_message = "Stopped by user."
    session.add(job)
    session.commit()

    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return JobRead.from_job(loaded)


@router.post("/{job_id}/reopen", response_model=JobRead)
def reopen_job_for_editing(
    job_id: str,
    session: Session = Depends(get_session),
) -> JobRead:
    """Re-open a completed or failed job in Studio Review so it can be edited or uploaded again."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )
    if not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Local video file is no longer available for this job.",
        )

    job.status = JobStatus.REVIEWING
    job.error_message = None
    session.add(job)
    session.commit()

    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return JobRead.from_job(loaded)


class RegenerateMetadataRequest(BaseModel):
    narration_language: str | None = None


@router.post("/{job_id}/regenerate-metadata")
async def regenerate_job_metadata(
    job_id: str,
    payload: RegenerateMetadataRequest | None = None,
    session: Session = Depends(get_session),
) -> dict:
    """Regenerate viral YouTube title, description, 15-20 SEO tags, and banner hook for this job."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    meta = job.job_metadata
    if meta is None:
        meta = Metadata(job_id=job_id)

    result = await generate_metadata(
        ig_caption=meta.ig_caption or "",
        ig_username=meta.ig_username or "",
        api_key=settings.GEMINI_API_KEY,
        video_path=job.video_path,
        learning_context=build_learning_context(session),
        narration_language=payload.narration_language if payload else None,
    )
    meta.ai_title = result["ai_title"]
    meta.ai_description = result["ai_description"]
    meta.ai_tags = result["ai_tags"]
    session.add(meta)
    session.commit()

    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return {
        "job": JobRead.from_job(loaded),
        "hook_text": result.get("ai_hook_text", result["ai_title"]),
    }


class SpeedAdjustRequest(BaseModel):
    speed: float = 1.0


@router.post("/{job_id}/speed", response_model=JobRead)
async def adjust_job_video_speed(
    job_id: str,
    payload: SpeedAdjustRequest,
    session: Session = Depends(get_session),
) -> JobRead:
    """Adjust playback speed (1.0x normal reset, 1.1x, 1.2x) of the current video + audio + burned captions."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )
    if not job.video_path or not Path(job.video_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Video file is not available for this job.",
        )

    speed = round(max(0.5, min(2.0, float(payload.speed))), 2)
    current_path = Path(job.video_path)
    speed_base = current_path.parent / f"speed_base{current_path.suffix}"
    ts = int(asyncio.get_running_loop().time() * 1000)

    if abs(speed - 1.0) < 0.01:
        if speed_base.is_file():
            restored_path = current_path.parent / f"edited_{ts}{current_path.suffix}"
            shutil.copy2(speed_base, restored_path)
            for old in current_path.parent.glob("edited_*"):
                if old != restored_path:
                    with suppress(OSError):
                        old.unlink()
            with suppress(OSError):
                speed_base.unlink()
            job.video_path = str(restored_path)
            session.add(job)
            session.commit()
        loaded = _get_job_with_relations(session, job_id)
        assert loaded is not None
        return JobRead.from_job(loaded)

    if not speed_base.is_file():
        shutil.copy2(current_path, speed_base)

    info = await asyncio.to_thread(probe_video_info, str(speed_base))
    has_audio = bool(info.get("has_audio", True))
    edited_path = current_path.parent / f"edited_{ts}{current_path.suffix}"

    cmd = [
        "ffmpeg", "-y", "-i", str(speed_base),
        "-vf", f"setpts=PTS/{speed:.4f}",
    ]
    if has_audio:
        cmd.extend(["-af", f"atempo={speed:.4f}"])
    cmd.extend([
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
    ])
    if has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(edited_path)])

    proc = await asyncio.to_thread(
        subprocess.run,
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not edited_path.is_file():
        logger.error("FFmpeg speed adjust failed: %s", (proc.stderr or "")[-400:])
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to adjust video speed with FFmpeg.",
        )

    for old in current_path.parent.glob("edited_*"):
        if old != edited_path:
            with suppress(OSError):
                old.unlink()

    job.video_path = str(edited_path)
    session.add(job)
    session.commit()
    loaded = _get_job_with_relations(session, job_id)
    assert loaded is not None
    return JobRead.from_job(loaded)


@router.delete("/{job_id}")
async def delete_job(
    job_id: str,
    session: Session = Depends(get_session),
) -> dict[str, str]:
    """Cancel any active task, clean up downloaded files, and delete the job."""
    job = _get_job_with_relations(session, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' not found",
        )

    active_task = _active_tasks.pop(job_id, None)
    if active_task is not None and not active_task.done():
        active_task.cancel()
        with suppress(asyncio.CancelledError):
            await active_task

    # Clean up job's local video directory if it exists inside VIDEOS_DIR
    job_dir = Path(settings.VIDEOS_DIR) / job_id
    if job_dir.is_dir():
        shutil.rmtree(job_dir, ignore_errors=True)
    else:
        for file_path_str in (job.video_path, job.thumbnail_path):
            if file_path_str:
                file_path = Path(file_path_str)
                if file_path.is_file():
                    with suppress(OSError):
                        file_path.unlink()

    session.delete(job)
    session.commit()

    return {"detail": "Job deleted", "id": job_id}

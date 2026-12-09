"""API routes for AI Lab Studio (sandboxed experiments, reference video learner, Ghibli drama studio)."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import Session

from app.database import get_session
from app.services.lab_studio import (
    LAB_VOICE_PRESETS,
    _lab_previews_dir,
    _load_lab_state,
    analyze_reference_url,
    download_youtube_lab_video,
    generate_drama_script,
    generate_lab_voice,
    generate_or_edit_youtube_script,
    generate_script_from_video,
    generate_youtube_package,
    get_lab_state,
    queue_drama_to_youtube,
    render_drama_movie,
    render_youtube_lab_preview,
    run_lab_test_render,
    sync_daily_playbook_into_lab,
    update_lab_rules,
)
from app.services.narrator import NarratorLanguage

router = APIRouter(prefix="/api/lab", tags=["lab"])


class AnalyzeUrlRequest(BaseModel):
    url: str
    apply_to_lab_rules: bool = True


class UpdateLabRulesRequest(BaseModel):
    auto_apply_to_autopilot: Optional[bool] = None
    drop_effects: Optional[list[str]] = None
    boost_effects: Optional[list[str]] = None
    preferred_vibe: Optional[str] = None
    preferred_caption_style: Optional[str] = None
    drama_output_dir: Optional[str] = None
    notes: Optional[list[str]] = None


class TestRenderRequest(BaseModel):
    video_path: Optional[str] = None


class DramaScriptRequest(BaseModel):
    topic: str
    language: NarratorLanguage = "telugu"
    duration_sec: int = 35


class DramaRenderRequest(BaseModel):
    title: str
    lines: list[dict[str, Any]]
    language: NarratorLanguage = "telugu"
    music_mood: str = "emotional_piano"
    source_video_path: Optional[str] = None
    output_dir: Optional[str] = None


class DramaQueueRequest(BaseModel):
    drama_id: str


class YouTubeScriptRequest(BaseModel):
    topic: str = ""
    language: str = "english"
    duration_sec: int = 35
    current_script: str = ""
    edit_instruction: str = ""
    beats: Optional[list[dict[str, Any]]] = None
    tone: str = "storytelling"


class LabVoiceRequest(BaseModel):
    text: str
    voice: str = "en-US-AndrewNeural"
    rate: int = 0
    pitch: int = 0
    volume_db: float = 0.0
    cuteness: int = 0
    allow_edge_fallback: bool = True
    language: str = "telugu"
    target_duration_sec: float = 0.0
    auto_fit_to_video: bool = False
    beats: Optional[list[dict[str, Any]]] = None
    use_whisper_sync: bool = True


class YouTubeDownloadVideoRequest(BaseModel):
    url: str


class YouTubeScriptFromVideoRequest(BaseModel):
    video_path: str
    language: str = "english"
    duration_sec: int = 35
    instruction: str = ""
    tone: str = "storytelling"
    use_keyframes: bool = True


class YouTubePackageRequest(BaseModel):
    script_text: str = ""
    topic: str = ""
    language: str = "english"
    instruction: str = ""
    section: str = "all"


class YouTubeRenderRequest(BaseModel):
    audio_path: Optional[str] = None
    script_text: str = ""
    voice: str = "en-US-AndrewNeural"
    rate: int = 0
    pitch: int = 0
    volume_db: float = 0.0
    cuteness: int = 0
    banner_text: str = ""
    subscribe_enabled: bool = True
    subscribe_text: str = "Subscribe"
    source_video_path: Optional[str] = None


@router.get("/state")
def lab_state() -> dict[str, Any]:
    return get_lab_state()


@router.post("/sync-daily")
def lab_sync_daily() -> dict[str, Any]:
    return sync_daily_playbook_into_lab()


@router.post("/rules")
def lab_update_rules(payload: UpdateLabRulesRequest) -> dict[str, Any]:
    return update_lab_rules(
        auto_apply_to_autopilot=payload.auto_apply_to_autopilot,
        drop_effects=payload.drop_effects,
        boost_effects=payload.boost_effects,
        preferred_vibe=payload.preferred_vibe,
        preferred_caption_style=payload.preferred_caption_style,
        drama_output_dir=payload.drama_output_dir,
        notes=payload.notes,
    )


@router.post("/analyze-url")
async def lab_analyze_url(payload: AnalyzeUrlRequest) -> dict[str, Any]:
    try:
        return await analyze_reference_url(payload.url, apply_to_lab_rules=payload.apply_to_lab_rules)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/test-render")
async def lab_test_render(
    payload: TestRenderRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return await run_lab_test_render(session, video_path=payload.video_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/drama/script")
async def lab_drama_script(payload: DramaScriptRequest) -> dict[str, Any]:
    try:
        return await generate_drama_script(
            topic=payload.topic,
            language=payload.language,
            duration_sec=payload.duration_sec,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/drama/render")
async def lab_drama_render(payload: DramaRenderRequest) -> dict[str, Any]:
    try:
        return await render_drama_movie(
            title=payload.title,
            lines=payload.lines,
            language=payload.language,
            music_mood=payload.music_mood,
            source_video_path=payload.source_video_path,
            output_dir=payload.output_dir,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/drama/queue-yt")
def lab_drama_queue(payload: DramaQueueRequest) -> dict[str, Any]:
    try:
        return queue_drama_to_youtube(payload.drama_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/media/{kind}/{filename}")
def lab_media(kind: str, filename: str) -> FileResponse:
    safe_name = Path(filename).name
    if kind == "preview":
        target = _lab_previews_dir() / safe_name
    elif kind == "drama":
        state = _load_lab_state()
        target = Path(str(state.get("drama_output_dir") or "")) / safe_name
    else:
        raise HTTPException(status_code=400, detail="Invalid media kind.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found.")
    lower = safe_name.lower()
    if lower.endswith(".mp3"):
        media_type = "audio/mpeg"
    elif lower.endswith(".wav"):
        media_type = "audio/wav"
    else:
        media_type = "video/mp4"
    return FileResponse(path=str(target), media_type=media_type, filename=safe_name)


@router.get("/voices")
def lab_voices() -> dict[str, list[dict[str, str]]]:
    return LAB_VOICE_PRESETS


@router.post("/youtube/script")
async def lab_youtube_script(payload: YouTubeScriptRequest) -> dict[str, Any]:
    try:
        return await generate_or_edit_youtube_script(
            topic=payload.topic,
            language=payload.language,
            duration_sec=payload.duration_sec,
            current_script=payload.current_script,
            edit_instruction=payload.edit_instruction,
            beats=payload.beats,
            tone=payload.tone,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/voice/generate")
async def lab_voice_generate(payload: LabVoiceRequest) -> dict[str, Any]:
    try:
        return await generate_lab_voice(
            text=payload.text,
            voice=payload.voice,
            rate=payload.rate,
            pitch=payload.pitch,
            volume_db=payload.volume_db,
            cuteness=payload.cuteness,
            allow_edge_fallback=payload.allow_edge_fallback,
            language=payload.language,
            target_duration_sec=payload.target_duration_sec,
            auto_fit_to_video=payload.auto_fit_to_video,
            beats=payload.beats,
            use_whisper_sync=payload.use_whisper_sync,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/youtube/upload-video")
async def lab_youtube_upload_video(file: UploadFile = File(...)) -> dict[str, Any]:
    try:
        ext = Path(file.filename or "video.mp4").suffix or ".mp4"
        out_name = f"src_{uuid.uuid4().hex[:10]}{ext}"
        out_path = _lab_previews_dir() / out_name
        with out_path.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        from app.services.narrator import probe_video_info

        v_info = probe_video_info(str(out_path))
        return {
            "video_path": str(out_path),
            "video_url": f"/api/lab/media/preview/{out_name}",
            "filename": file.filename or out_name,
            "duration_sec": round(float(v_info.get("duration") or 0.0), 2),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/youtube/download-video")
async def lab_youtube_download_video(payload: YouTubeDownloadVideoRequest) -> dict[str, Any]:
    try:
        return await download_youtube_lab_video(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/youtube/script-from-video")
async def lab_youtube_script_from_video(payload: YouTubeScriptFromVideoRequest) -> dict[str, Any]:
    try:
        return await generate_script_from_video(
            video_path=payload.video_path,
            language=payload.language,
            duration_sec=payload.duration_sec,
            instruction=payload.instruction,
            tone=payload.tone,
            use_keyframes=payload.use_keyframes,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/youtube/package")
async def lab_youtube_package(payload: YouTubePackageRequest) -> dict[str, Any]:
    try:
        return await generate_youtube_package(
            script_text=payload.script_text,
            topic=payload.topic,
            language=payload.language,
            instruction=payload.instruction,
            section=payload.section,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/youtube/render")
async def lab_youtube_render(payload: YouTubeRenderRequest) -> dict[str, Any]:
    try:
        return await render_youtube_lab_preview(
            audio_path=payload.audio_path,
            script_text=payload.script_text,
            voice=payload.voice,
            rate=payload.rate,
            pitch=payload.pitch,
            volume_db=payload.volume_db,
            cuteness=payload.cuteness,
            banner_text=payload.banner_text,
            subscribe_enabled=payload.subscribe_enabled,
            subscribe_text=payload.subscribe_text,
            source_video_path=payload.source_video_path,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

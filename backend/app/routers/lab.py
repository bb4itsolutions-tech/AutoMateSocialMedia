"""API routes for AI Lab Studio (sandboxed experiments, reference video learner, Ghibli drama studio)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import Session

from app.database import get_session
from app.services.lab_studio import (
    _lab_previews_dir,
    _load_lab_state,
    analyze_reference_url,
    generate_drama_script,
    get_lab_state,
    queue_drama_to_youtube,
    render_drama_movie,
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
    return FileResponse(path=str(target), media_type="video/mp4", filename=safe_name)

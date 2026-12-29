import asyncio
from contextlib import suppress
from pathlib import Path
import re
import shutil
from typing import Literal, Optional
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.config import settings
from app.database import get_session
from app.models import Job, JobRead, JobStatus, Metadata
from app.services.ai_metadata import generate_metadata
from app.services.learning_memory import build_learning_context, record_safety_feedback
from app.services.local_library import (
    delete_library_item,
    download_ig_url_to_library,
    get_library_item,
    list_library_items,
    mark_library_item_uploaded,
    save_uploaded_local_file,
    set_library_safety_status,
    unmark_library_item_uploaded,
)
from app.services.safety_filter import review_video_safety
from app.services.scheduler import (
    _scheduler_lock,
    cancel_scheduled_item,
    clear_selected_library_edit,
    create_schedule_batch,
    get_scheduler_config,
    get_scheduler_status,
    list_scheduled_items,
    lock_selected_library_edit,
    move_scheduled_item,
    prepare_item_for_immediate_upload,
    prepare_sched_for_immediate_upload,
    preview_edit_library_item,
    prioritize_scheduled_item,
    process_due_scheduled_uploads,
    purge_deleted_library_item,
    reactivate_approved_library_item,
    recalculate_pending_schedule_slots,
    reorder_waiting_by_part,
    reschedule_scheduled_item,
    retry_scheduled_item,
    stop_current_processing,
    sync_autopilot_library,
    update_scheduler_config,
)

router = APIRouter(prefix="/api/library", tags=["library"])


class LibraryDownloadRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1)
    account: Optional[str] = None


class ScheduleBatchRequest(BaseModel):
    item_ids: list[str] = Field(..., min_length=1)
    per_day: Optional[int] = Field(default=None, ge=1, le=20)
    start_date: Optional[str] = None
    time_slots: Optional[list[str]] = None
    auto_ai_metadata: bool = True
    prioritize: bool = False
    manual_order: bool = False


@router.get("")
def get_library(
    account: Optional[str] = None,
    only_unuploaded: bool = False,
) -> list[dict]:
    """List videos stored in data/library/, optionally filtered by account or unuploaded status."""
    return list_library_items(account=account, only_unuploaded=only_unuploaded)


@router.get("/accounts")
def get_library_accounts() -> list[str]:
    """Return distinct account names present in the local library."""
    items = list_library_items()
    accounts = sorted(
        {
            (i.get("ig_username") or "local").strip().lstrip("@")
            for i in items
        }
    )
    return accounts


@router.post("/download")
async def download_urls_to_library(payload: LibraryDownloadRequest) -> dict:
    """Download Instagram URLs into local library storage, skipping already-downloaded videos."""
    clean_urls = [u.strip() for u in payload.urls if u and u.strip()]
    if not clean_urls:
        raise HTTPException(status_code=400, detail="Provide at least one Instagram URL.")

    downloaded: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []
    for url in clean_urls[:200]:
        try:
            entry = await download_ig_url_to_library(url, account_hint=payload.account)
            if entry.get("skipped_duplicate"):
                skipped.append(entry)
            else:
                downloaded.append(entry)
        except Exception as exc:
            errors.append({"url": url, "error": str(exc)})

    return {
        "downloaded_count": len(downloaded),
        "skipped_count": len(skipped),
        "error_count": len(errors),
        "downloaded": downloaded,
        "errors": errors,
    }


@router.post("/upload-file")
async def upload_local_video_file(file: UploadFile = File(...),
                                  platform: Literal["instagram", "youtube", "local"] = Form("local")) -> dict:
    """Upload a local video file (.mp4/.mov/.webm) from PC into data/library/."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    ext = Path(file.filename).suffix.lower()
    if ext not in {".mp4", ".mov", ".webm", ".mkv"}:
        raise HTTPException(status_code=400, detail="Only .mp4, .mov, .webm, .mkv files are supported.")
    return save_uploaded_local_file(file.filename, file.file, platform)


@router.post("/{item_id}/to-job", response_model=JobRead, status_code=status.HTTP_201_CREATED)
async def send_library_item_to_job(
    item_id: str,
    skip_metadata: bool = False,
    session: Session = Depends(get_session),
) -> JobRead:
    """Create a Dashboard Review job from a local library video so user can AI-edit & upload."""
    item = get_library_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Library video not found.")
    if item.get("uploaded_to_youtube"):
        raise HTTPException(
            status_code=400,
            detail="This video has already been uploaded to YouTube.",
        )

    job_id = str(uuid.uuid4())
    job_dir = Path(settings.VIDEOS_DIR) / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    src_vid = Path(item["video_path"])
    dest_vid = job_dir / src_vid.name
    shutil.copy2(src_vid, dest_vid)

    dest_thumb = None
    if item.get("thumbnail_path") and Path(item["thumbnail_path"]).is_file():
        src_t = Path(item["thumbnail_path"])
        dest_t = job_dir / src_t.name
        shutil.copy2(src_t, dest_t)
        dest_thumb = str(dest_t)

    job = Job(
        id=job_id,
        instagram_url=item.get("instagram_url") or f"lib://{item['id']}/{item.get('filename', src_vid.name)}",
        status=JobStatus.REVIEWING,
        video_path=str(dest_vid),
        thumbnail_path=dest_thumb,
        provider_used="local",
    )
    session.add(job)
    session.commit()

    if skip_metadata:
        ai_res = {"ai_title": "", "ai_description": "", "ai_tags": []}
    else:
        learning_ctx = build_learning_context(session)
        ai_res = await generate_metadata(
            ig_caption=item.get("ig_caption") or "",
            ig_username=item.get("ig_username") or "",
            api_key=settings.GEMINI_API_KEY,
            video_path=str(dest_vid),
            learning_context=learning_ctx,
            narration_language=None if item.get("source") == "youtube" else "english",
        )
    meta = Metadata(
        job_id=job_id,
        ig_caption=item.get("ig_caption") or "",
        ig_username=item.get("ig_username") or "",
        ai_title=ai_res["ai_title"],
        ai_description=ai_res["ai_description"],
        ai_tags=ai_res["ai_tags"],
    )
    session.add(meta)
    session.commit()
    session.refresh(job)
    return JobRead.from_job(job)


@router.post("/{item_id}/archive")
def archive_library_item(item_id: str) -> dict:
    """Mark a library video as already uploaded/archived and remove it from waiting schedule."""
    if not mark_library_item_uploaded(item_id):
        raise HTTPException(status_code=404, detail="Library video not found.")
    return {"archived": item_id}


@router.post("/{item_id}/activate")
def activate_library_item(item_id: str) -> dict:
    """Move an uploaded/archived library video back to Active and sync Auto-Pilot queue."""
    if not unmark_library_item_uploaded(item_id):
        raise HTTPException(status_code=404, detail="Library video not found.")
    added = sync_autopilot_library()
    return {"activated": item_id, "added_to_queue": added}


@router.delete("/{item_id}")
def remove_library_item(item_id: str) -> dict:
    if not purge_deleted_library_item(item_id):
        raise HTTPException(status_code=404, detail="Library video not found.")
    return {"deleted": item_id}


@router.get("/schedule")
def get_schedule_queue() -> list[dict]:
    return list_scheduled_items()


@router.post("/schedule")
async def schedule_library_videos(payload: ScheduleBatchRequest) -> dict:
    """Schedule selected local videos (e.g. 5/day at different time slots) to YouTube."""
    added = create_schedule_batch(
        item_ids=payload.item_ids,
        per_day=payload.per_day,
        start_date=payload.start_date,
        time_slots=payload.time_slots,
        auto_ai_metadata=payload.auto_ai_metadata,
        prioritize=payload.prioritize,
        manual_order=payload.manual_order,
    )
    if not added:
        raise HTTPException(status_code=400, detail="No valid library videos found to schedule.")

    # Only process immediately if Auto-Pilot is enabled
    if get_scheduler_config().get("autopilot_enabled"):
        asyncio.create_task(process_due_scheduled_uploads())
    return {"scheduled_count": len(added), "items": added}


@router.delete("/schedule/{sched_id}")
def delete_schedule_item(sched_id: str) -> dict:
    if not cancel_scheduled_item(sched_id):
        raise HTTPException(status_code=404, detail="Scheduled item not found.")
    return {"cancelled": sched_id}


@router.post("/schedule/{sched_id}/prioritize")
def prioritize_schedule_item(sched_id: str) -> dict:
    if not prioritize_scheduled_item(sched_id):
        raise HTTPException(status_code=404, detail="Waiting scheduled item not found.")
    return {"prioritized": sched_id, "queue": list_scheduled_items()}


class MoveScheduleRequest(BaseModel):
    direction: str = Field(..., pattern="^(up|down)$")


@router.post("/schedule/{sched_id}/move")
def move_schedule_item_endpoint(sched_id: str, payload: MoveScheduleRequest) -> dict:
    if not move_scheduled_item(sched_id, payload.direction):
        raise HTTPException(status_code=400, detail="Cannot move scheduled item in that direction.")
    return {"moved": sched_id, "direction": payload.direction, "queue": list_scheduled_items()}


@router.post("/schedule/stop")
def stop_scheduler_current() -> dict:
    """Stop the currently running Auto-Pilot editing or upload task."""
    return stop_current_processing()


class SchedulerConfigUpdate(BaseModel):
    autopilot_enabled: Optional[bool] = None
    ig_autopilot_enabled: Optional[bool] = None
    yt_autopilot_enabled: Optional[bool] = None
    per_day: Optional[int] = Field(default=None, ge=1, le=20)
    ig_per_day: Optional[int] = Field(default=None, ge=1, le=20)
    yt_per_day: Optional[int] = Field(default=None, ge=1, le=20)
    yt_api_daily_units: Optional[int] = Field(default=None, ge=1600, le=200000)
    schedule_for_tomorrow: Optional[bool] = None
    preupload_extra_on_quota: Optional[bool] = None
    time_slots: Optional[list[str]] = None
    vibe: Optional[str] = None
    caption_mode: Optional[str] = None
    caption_style: Optional[str] = None
    enable_ai_fx: Optional[bool] = None
    enable_captions: Optional[bool] = None
    subscribe_cta: Optional[bool] = None
    subscribe_text: Optional[str] = None
    enable_safety_filter: Optional[bool] = None
    safety_strictness: Optional[str] = None
    ig_target_channel: Optional[str] = None
    ig_mirror_flip: Optional[bool] = None
    ig_edit_style: Optional[str] = None
    yt_target_channel: Optional[str] = None
    yt_language: Optional[str] = None
    yt_caption_script: Optional[str] = None
    yt_tone: Optional[str] = None
    yt_voice_profile: Optional[str] = None


@router.get("/schedule/status")
def schedule_status() -> dict:
    """Return Auto-Pilot config, today's upload count (out of 5/day), and live activity."""
    return get_scheduler_status()


@router.put("/schedule/config")
async def schedule_config_update(payload: SchedulerConfigUpdate) -> dict:
    """Update Auto-Pilot & auto-edit preset settings."""
    cfg = update_scheduler_config(payload.model_dump(exclude_none=True))
    if payload.ig_autopilot_enabled is False:
        stop_current_processing("instagram")
    if payload.yt_autopilot_enabled is False:
        stop_current_processing("youtube")
    if payload.autopilot_enabled is False:
        stop_current_processing()
    if cfg.get("autopilot_enabled"):
        sync_autopilot_library()
        asyncio.create_task(process_due_scheduled_uploads())
    return get_scheduler_status()


@router.post("/schedule/run-now")
async def schedule_run_now(platform: Optional[str] = None) -> dict:
    """Immediately process the next scheduled item (optionally filtered by 'instagram' or 'youtube')."""
    sync_autopilot_library()
    asyncio.create_task(process_due_scheduled_uploads(force_one=True, platform_filter=platform))
    return {"started": True, "platform": platform, "status": get_scheduler_status()}


@router.post("/schedule/{sched_id}/run-now")
async def schedule_run_item_now(sched_id: str) -> dict:
    """Immediately edit & upload a specific scheduled item (bypassing daily limit)."""
    if _scheduler_lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Another video is currently processing. Stop it first or wait for it to finish.",
        )
    target = prepare_sched_for_immediate_upload(sched_id)
    if not target:
        raise HTTPException(status_code=404, detail="Scheduled item not found or already uploaded.")
    asyncio.create_task(
        process_due_scheduled_uploads(force_one=True, target_sched_id=sched_id)
    )
    return {"started": True, "sched_id": sched_id, "status": get_scheduler_status()}


@router.post("/{item_id}/upload-now")
async def upload_library_item_now(item_id: str) -> dict:
    """Immediately edit & upload a specific local library video (bypassing daily limit)."""
    if _scheduler_lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Another video is currently processing. Stop it first or wait for it to finish.",
        )
    item = get_library_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Library video not found.")
    if item.get("uploaded_to_youtube"):
        raise HTTPException(status_code=400, detail="This video has already been uploaded to YouTube.")
    entry = prepare_item_for_immediate_upload(item_id)
    if not entry:
        raise HTTPException(status_code=400, detail="Could not prepare library video for upload.")
    asyncio.create_task(
        process_due_scheduled_uploads(force_one=True, target_sched_id=entry["id"])
    )
    return {"started": True, "sched_id": entry["id"], "item_id": item_id}


@router.get("/ig-techniques")
def get_ig_techniques() -> dict:
    """List installed IG-only video editing techniques and recent anti-repetition history."""
    from app.services.ig_techniques import get_recent_ig_techniques, list_ig_techniques

    return {
        "techniques": list_ig_techniques(),
        "recent": get_recent_ig_techniques(limit=10),
    }


MotionStyle = Literal[
    "edit_engine",
    "smart_engine",
    "kinetic_text",
    "auto_director",
    "luxury_fashion",
    "orbit_3d",
    "music_video",
]


def _creative_item(item_id: str):
    if not item_id.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(status_code=404, detail="Library clip not found.")
    item = get_library_item(item_id)
    if not item or item.get("id") != item_id:
        raise HTTPException(status_code=404, detail="Library clip not found.")
    return item


@router.get("/{item_id}/creative-previews")
def saved_creative_previews(item_id: str):
    from app.services.creative_previews import saved, saved_smart_set

    item = _creative_item(item_id)
    return saved_smart_set(item) or saved(item) or []


@router.post("/{item_id}/creative-previews")
async def make_creative_previews(item_id: str):
    from app.services.creative_previews import render_smart_set

    item = _creative_item(item_id)
    return await asyncio.to_thread(render_smart_set, item)


@router.get("/{item_id}/creative-previews/{cut}")
def stream_creative_preview(item_id: str, cut: str, v: str):
    from app.services.creative_previews import directory, smart_directory

    if not re.fullmatch(r"[a-z0-9_-]{2,48}", cut):
        raise HTTPException(status_code=404, detail="Unknown cut.")
    item = _creative_item(item_id)
    for root in (smart_directory(item), directory(item)):
        path = root / f"{cut}.mp4"
        if root.name == v and (root / "cuts.json").is_file() and path.is_file():
            return FileResponse(str(path), media_type="video/mp4")
    raise HTTPException(status_code=404, detail="This comparison has expired. Render it again.")


class SelectEditRequest(BaseModel):
    source: Literal["creative", "preview"] = "creative"
    style: str
    cut_title: str = ""
    cut_summary: str = ""


@router.post("/{item_id}/select-edit")
async def select_library_edit(item_id: str, payload: SelectEditRequest) -> dict:
    """Lock a chosen `3 edits` cut or `Preview` so Scheduled & Studio uploads use that exact edit."""
    try:
        return await asyncio.to_thread(
            lock_selected_library_edit,
            item_id,
            source=payload.source,
            style=payload.style,
            cut_title=payload.cut_title,
            cut_summary=payload.cut_summary,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{item_id}/select-edit")
def unselect_library_edit(item_id: str) -> dict:
    """Clear a locked edit and return the video to automatic Smart Director editing."""
    try:
        return clear_selected_library_edit(item_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{item_id}/preview-edit")
async def create_preview_edit(item_id: str, style: Optional[MotionStyle] = None, refrain: str = "") -> dict:
    """Render an edited preview MP4 (with current IG Vibe + Video-Adaptive Technique + Mirror) for one library video."""
    item = get_library_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Library video not found.")
    res = await preview_edit_library_item(item, style, refrain[:10])
    out_path = str(res.get("output_path") or "")
    if not Path(out_path).is_file():
        raise HTTPException(status_code=500, detail="Preview render failed.")
    return {
        "item_id": item_id,
        "preview_url": f"/api/library/{item_id}/preview-video" + (f"?style={style}" if style else ""),
        "technique": res.get("technique"),
        "cut_title": res.get("cut_title"),
        "cut_summary": res.get("cut_summary"),
        "lab_applied": res.get("lab_applied"),
        "selected_for_schedule": bool(res.get("selected_for_schedule")),
        "palette": res.get("palette"),
        "badge_text": res.get("badge_text"),
        "adds_duration_sec": res.get("adds_duration_sec"),
        "beat_times": res.get("beat_times", []),
        "scenes": res.get("scenes", []),
        "reason": res.get("reason"),
        "review_status": res.get("review_status"),
        "review_detail": res.get("review_detail"),
        "applied_style": res.get("applied_style"),
    }


@router.get("/{item_id}/preview-video")
def stream_preview_video(item_id: str, style: Optional[MotionStyle] = None) -> FileResponse:
    """Stream the rendered preview MP4."""
    suffix = f"_{style}" if style else ""
    preview_file = Path(settings.VIDEOS_DIR).resolve().parent / "previews" / f"preview_{item_id}{suffix}.mp4"
    if not preview_file.is_file():
        raise HTTPException(status_code=404, detail="Preview video not found. Run Preview Edit first.")
    return FileResponse(str(preview_file), media_type="video/mp4")


@router.post("/schedule/{sched_id}/retry")
async def schedule_retry_item(sched_id: str) -> dict:
    if not retry_scheduled_item(sched_id):
        raise HTTPException(status_code=404, detail="Failed scheduled item not found.")
    asyncio.create_task(process_due_scheduled_uploads())
    return {"retried": sched_id}


class RescheduleRequest(BaseModel):
    publish_at_local: str


@router.post("/schedule/{sched_id}/reschedule")
async def schedule_reschedule_item(sched_id: str, payload: RescheduleRequest) -> dict:
    """Change publishAt date/time for a waiting item or an already-uploaded scheduled YouTube video."""
    try:
        updated = await reschedule_scheduled_item(sched_id, payload.publish_at_local)
        return {"rescheduled": sched_id, "item": updated, "status": get_scheduler_status()}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/schedule/sort-parts")
def schedule_sort_parts(platform: str = "youtube") -> dict:
    """Re-pack waiting items cleanly by Episode/Part order (1 -> 2 -> 3...) into daily slots."""
    count = reorder_waiting_by_part(platform=platform)
    return {"sorted_count": count, "queue": list_scheduled_items()}


class SafetyDecisionRequest(BaseModel):
    approved: bool
    reason: str = ""


@router.post("/{item_id}/safety-check")
async def check_library_item_safety(item_id: str) -> dict:
    """Run the 4-layer pixel + audio safety & cute-vibe check on a local library video."""
    item = get_library_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Library video not found.")
    cfg = get_scheduler_status()["config"]
    res = await review_video_safety(
        video_path=item["video_path"],
        api_key=settings.GEMINI_API_KEY,
        ig_username=item.get("ig_username"),
        strictness=cfg.get("safety_strictness", "balanced"),
    )
    status_str = "approved" if res.get("safe") else "blocked"
    set_library_safety_status(item_id, status_str, str(res.get("reason") or ""))
    return {"item_id": item_id, "safety_status": status_str, **res}


@router.post("/{item_id}/safety-decision")
async def decide_library_item_safety(item_id: str, payload: SafetyDecisionRequest) -> dict:
    """Record user's Approve/Reject decision; approved videos re-enter queue, rejected delete cleanly."""
    item = get_library_item(item_id)
    if not item:
        if not payload.approved and purge_deleted_library_item(item_id):
            return {"item_id": item_id, "safety_status": "deleted"}
        raise HTTPException(status_code=404, detail="Library video not found.")
    record_safety_feedback(
        account=item.get("ig_username"),
        approved=payload.approved,
        reason=payload.reason or item.get("safety_reason") or "",
    )
    if payload.approved:
        set_library_safety_status(item_id, "approved", "Manually approved by creator")
        res = reactivate_approved_library_item(item_id)
        if res.get("queued") and get_scheduler_config().get("autopilot_enabled"):
            asyncio.create_task(process_due_scheduled_uploads())
        return {"item_id": item_id, "safety_status": "approved", **res}
    purge_deleted_library_item(item_id)
    return {"item_id": item_id, "safety_status": "deleted"}

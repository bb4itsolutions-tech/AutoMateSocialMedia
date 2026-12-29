import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import threading
from urllib.parse import urlsplit
from uuid import uuid4
from typing import Optional

from sqlmodel import Session, select

from app.config import Settings
from app.database import engine
from app.models import Job, JobStatus, Metadata, YouTubeResult
from app.services.ai_metadata import generate_metadata
from app.services.download.manager import download_video
from app.services.learning_memory import build_learning_context
from app.services.local_library import find_existing_by_url, get_library_item, mark_library_uploaded_by_url
from app.services.ig_techniques.edit_history import save_studio, remember
from app.services.youtube_upload import resolve_credentials_path, upload_to_youtube
from app.websocket import ConnectionManager

logger = logging.getLogger(__name__)


def instagram_job(url: str) -> bool:
    parsed = urlsplit(url or "")
    if parsed.scheme == "lib":
        item = get_library_item(parsed.netloc)
        return bool(item and item.get("source", "instagram") == "instagram")
    host = (parsed.hostname or "").lower()
    return host in {"instagram.com", "instagr.am"} or host.endswith(".instagram.com")


async def prepare_studio_upload(job: Job) -> str:
    """Route direct IG uploads through the same local director & locked Library selection as the scheduler."""
    import shutil
    from app.services.scheduler import _derive_ig_hook_text, get_scheduler_config
    from app.services.ai_director import generate_edit_plan
    from app.services.fx_renderer import render_ai_effects, verify_original_timeline
    from app.services.edit_engine import ARCHETYPE_TITLES

    current = Path(job.video_path)
    cfg = get_scheduler_config()
    ig_style = str(cfg.get("ig_edit_style") or "edit_engine")
    if (ig_style not in {"auto_director", "edit_engine", "smart_engine", "kinetic_text", *ARCHETYPE_TITLES.keys()} or not cfg.get("enable_ai_fx", True)
            or not instagram_job(job.instagram_url)):
        return str(current)
    backup = current.with_name("original" + current.suffix)
    original = backup if backup.is_file() else current
    if current.name.startswith("directed_") and backup.is_file():
        await asyncio.to_thread(verify_original_timeline, str(original), str(current))
        return str(current)

    parsed_url = urlsplit(job.instagram_url or "")
    lib_item = get_library_item(parsed_url.netloc) if parsed_url.scheme == "lib" else find_existing_by_url(job.instagram_url or "")
    output = current.with_name(f"directed_{uuid4().hex}.mp4")

    if isinstance(lib_item, dict) and isinstance(lib_item.get("selected_edit"), dict):
        sel = lib_item["selected_edit"]
        locked_mp4 = Path(str(sel.get("locked_video_path") or ""))
        orig_stat = original.stat()
        if (
            locked_mp4.is_file()
            and locked_mp4.stat().st_size > 0
            and sel.get("source_size") == orig_stat.st_size
            and bool(sel.get("mirror_horizontal", False)) == bool(cfg.get("ig_mirror_flip", False))
        ):
            shutil.copy2(str(locked_mp4), str(output))
            await asyncio.to_thread(verify_original_timeline, str(original), str(output))
            return str(output)
        if sel.get("style") in {*ARCHETYPE_TITLES.keys(), "edit_engine", "smart_engine", "kinetic_text"}:
            ig_style = str(sel["style"])

    if ig_style in {"edit_engine", "smart_engine", "kinetic_text", *ARCHETYPE_TITLES.keys()}:
        from app.services.edit_engine_runner import render_with_engine

        is_kinetic = ig_style == "kinetic_text"
        hook_txt = _derive_ig_hook_text(lib_item or {"ig_caption": ""})
        await render_with_engine(
            str(original),
            str(output),
            style="kinetic_text" if is_kinetic else "edit_engine",
            use_speech=None if cfg.get("enable_captions", False) else False,
            mirror_horizontal=bool(cfg.get("ig_mirror_flip", False)),
            hook_text="" if is_kinetic else hook_txt,
            render_hook_banner=bool(hook_txt) and not is_kinetic,
            subscribe_cta=bool(cfg.get("subscribe_cta", True)),
            subscribe_text=str(cfg.get("subscribe_text") or "Subscribe for more")[:36],
            archetype_override=ig_style if ig_style in ARCHETYPE_TITLES else None,
        )
        await asyncio.to_thread(verify_original_timeline, str(original), str(output))
        return str(output)
    plan = await generate_edit_plan(video_path=str(original), ig_edit_style="auto_director")
    plan["mirror_horizontal"] = bool(cfg.get("ig_mirror_flip"))
    await render_ai_effects(input_path=str(original), output_path=str(output), edl=plan)
    await asyncio.to_thread(verify_original_timeline, str(original), str(output))
    save_studio(output,plan)
    return str(output)


def _upsert_metadata(
    session: Session,
    job_id: str,
    **fields: Optional[str],
) -> Metadata:
    meta = session.exec(select(Metadata).where(Metadata.job_id == job_id)).first()
    if meta is None:
        meta = Metadata(job_id=job_id)
    for key, value in fields.items():
        setattr(meta, key, value)
    session.add(meta)
    session.commit()
    session.refresh(meta)
    return meta


async def _run_pipeline_with_session(
    job_id: str,
    instagram_url: str,
    settings: Settings,
    ws_manager: ConnectionManager,
    session: Session,
) -> None:
    job = session.get(Job, job_id)
    if job is None:
        logger.error("Pipeline aborted: job %s not found", job_id)
        return

    current_step = 1
    current_step_name = "download"

    try:
        # Step 1: Download video via provider fallback chain
        job.status = JobStatus.DOWNLOADING
        job.error_message = None
        session.add(job)
        session.commit()

        job_output_dir = str(Path(settings.VIDEOS_DIR) / job_id)
        dl_result = await download_video(
            url=instagram_url,
            output_dir=job_output_dir,
            settings=settings,
            ws_manager=ws_manager,
            job_id=job_id,
            session=session,
        )

        job.video_path = dl_result["video_path"]
        job.thumbnail_path = dl_result.get("thumbnail_path")
        job.provider_used = dl_result.get("provider_used", "ytdlp")
        session.add(job)
        session.commit()

        ig_caption = dl_result.get("ig_caption") or ""
        ig_username = dl_result.get("ig_username") or ""
        _upsert_metadata(
            session,
            job_id,
            ig_caption=ig_caption,
            ig_username=ig_username,
        )

        # Step 2: Generate AI metadata using Gemini API (with caption fallback)
        current_step = 2
        current_step_name = "ai_metadata"
        job.status = JobStatus.GENERATING
        session.add(job)
        session.commit()

        await ws_manager.send_progress(
            job_id=job_id,
            step=2,
            name="ai_metadata",
            status="in_progress",
        )

        learning_ctx = build_learning_context(session)
        is_yt_url = "youtube.com" in job.instagram_url.lower() or "youtu.be" in job.instagram_url.lower()
        ai_result = await generate_metadata(
            ig_caption=ig_caption,
            ig_username=ig_username,
            api_key=settings.GEMINI_API_KEY,
            video_path=job.video_path,
            learning_context=learning_ctx,
            narration_language=None if is_yt_url else "english",
        )

        ai_tags_str = ai_result.get("ai_tags", "")
        if isinstance(ai_tags_str, list):
            ai_tags_str = ", ".join(str(t).strip() for t in ai_tags_str if str(t).strip())

        _upsert_metadata(
            session,
            job_id,
            ai_title=ai_result["ai_title"],
            ai_description=ai_result["ai_description"],
            ai_tags=ai_tags_str,
        )

        tags_list = [t.strip() for t in ai_tags_str.split(",") if t.strip()]
        await ws_manager.send_progress(
            job_id=job_id,
            step=2,
            name="ai_metadata",
            status="completed",
            data={
                "title": ai_result["ai_title"],
                "description": ai_result["ai_description"],
                "tags": tags_list,
                "hook_text": ai_result.get("ai_hook_text", ""),
                "ig_caption": ig_caption,
                "ig_username": ig_username,
            },
        )

        # Step 3: Pause pipeline and wait for user review/confirmation
        current_step = 3
        current_step_name = "review"
        job.status = JobStatus.REVIEWING
        session.add(job)
        session.commit()

        await ws_manager.send_progress(
            job_id=job_id,
            step=3,
            name="review",
            status="waiting_for_user",
        )
    except asyncio.CancelledError:
        cancel_ev.set()
        session.rollback()
        existing = session.get(Job, job_id)
        if existing is not None:
            existing.status = JobStatus.FAILED
            existing.error_message = "Job was cancelled"
            session.add(existing)
            session.commit()
        raise
    except Exception as exc:
        logger.exception("Pipeline failed for job %s at step %s", job_id, current_step_name)
        session.rollback()
        existing = session.get(Job, job_id)
        if existing is not None:
            existing.status = JobStatus.FAILED
            existing.error_message = str(exc)
            session.add(existing)
            session.commit()
        await ws_manager.send_progress(
            job_id=job_id,
            step=current_step,
            name=current_step_name,
            status="failed",
            error=str(exc),
            message=str(exc),
        )


async def run_pipeline(
    job_id: str,
    instagram_url: str,
    settings: Settings,
    ws_manager: ConnectionManager,
    session: Optional[Session] = None,
) -> None:
    """Run Steps 1-3 of the Insta2Tube pipeline (download, AI metadata, review)."""
    if session is not None:
        await _run_pipeline_with_session(job_id, instagram_url, settings, ws_manager, session)
        return

    with Session(engine) as db_session:
        await _run_pipeline_with_session(
            job_id, instagram_url, settings, ws_manager, db_session
        )


async def _run_youtube_upload_with_session(
    job_id: str,
    settings: Settings,
    ws_manager: ConnectionManager,
    session: Session,
    target_channel: str = "ig",
) -> None:
    job = session.get(Job, job_id)
    if job is None:
        logger.error("YouTube upload aborted: job %s not found", job_id)
        return

    meta = session.exec(select(Metadata).where(Metadata.job_id == job_id)).first()
    cancel_ev = threading.Event()

    try:
        if not job.video_path:
            raise ValueError(f"Job {job_id} has no downloaded video_path")

        await ws_manager.send_progress(
            job_id=job_id,
            step=3,
            name="review",
            status="completed",
        )

        job.status = JobStatus.UPLOADING
        job.error_message = None
        session.add(job)
        session.commit()

        await ws_manager.send_progress(
            job_id=job_id,
            step=4,
            name="youtube_upload",
            status="in_progress",
            progress=0,
        )

        last_pct = -5.0

        async def _on_upload_progress(percent: float) -> None:
            nonlocal last_pct
            if percent >= 100.0 or (percent - last_pct) >= 5.0:
                last_pct = percent
                await ws_manager.send_progress(
                    job_id=job_id,
                    step=4,
                    name="youtube_upload",
                    status="in_progress",
                    progress=percent,
                )

        title = (
            (meta.final_title if meta else None)
            or (meta.ai_title if meta else None)
            or "Untitled Video"
        )
        description = (
            (meta.final_description if meta else None)
            or (meta.ai_description if meta else None)
            or ""
        )
        tags = (
            (meta.final_tags if meta else None)
            or (meta.ai_tags if meta else None)
            or ""
        )
        privacy = meta.privacy.value if meta else "public"
        category = meta.category if meta else "22"
        creds_path = resolve_credentials_path(settings.TOKENS_DIR, target_channel)
        if not creds_path.is_file() and target_channel != "ig":
            # Fallback to default IG channel only if 2D channel wasn't connected yet
            creds_path = resolve_credentials_path(settings.TOKENS_DIR, "ig")
        credentials_path = str(creds_path)

        upload_path = await prepare_studio_upload(job)
        yt_result = await upload_to_youtube(
            video_path=upload_path,
            title=title,
            description=description,
            tags=tags,
            privacy=privacy,
            category=category,
            credentials_path=credentials_path,
            progress_callback=_on_upload_progress,
            thumbnail_path=job.thumbnail_path,
            cancel_event=cancel_ev,
        )

        if instagram_job(job.instagram_url):
            remember(yt_result, path=upload_path)
        existing_yt = session.exec(
            select(YouTubeResult).where(YouTubeResult.job_id == job_id)
        ).first()
        if existing_yt is None:
            existing_yt = YouTubeResult(
                job_id=job_id,
                youtube_id=yt_result["youtube_id"],
                youtube_url=yt_result["youtube_url"],
                channel_id=yt_result.get("channel_id"),
            )
        else:
            existing_yt.youtube_id = yt_result["youtube_id"]
            existing_yt.youtube_url = yt_result["youtube_url"]
            existing_yt.channel_id = yt_result.get("channel_id")
            existing_yt.uploaded_at = datetime.now(timezone.utc)

        session.add(existing_yt)
        job.status = JobStatus.COMPLETED
        job.completed_at = datetime.now(timezone.utc)
        session.add(job)
        session.commit()

        mark_library_uploaded_by_url(
            job.instagram_url,
            youtube_url=yt_result.get("youtube_url"),
            channel_id=yt_result.get("channel_id"),
        )

        await ws_manager.send_progress(
            job_id=job_id,
            step=4,
            name="youtube_upload",
            status="completed",
            progress=100,
            youtube_url=yt_result["youtube_url"],
            data=yt_result,
        )
    except asyncio.CancelledError:
        cancel_ev.set()
        session.rollback()
        existing = session.get(Job, job_id)
        if existing is not None:
            existing.status = JobStatus.FAILED
            existing.error_message = "YouTube upload cancelled"
            session.add(existing)
            session.commit()
        raise
    except Exception as exc:
        logger.exception("YouTube upload failed for job %s", job_id)
        session.rollback()
        existing = session.get(Job, job_id)
        if existing is not None:
            existing.status = JobStatus.FAILED
            existing.error_message = str(exc)
            session.add(existing)
            session.commit()
        await ws_manager.send_progress(
            job_id=job_id,
            step=4,
            name="youtube_upload",
            status="failed",
            error=str(exc),
            message=str(exc),
        )


async def run_youtube_upload(
    job_id: str,
    settings: Settings,
    ws_manager: ConnectionManager,
    session: Optional[Session] = None,
    target_channel: str = "ig",
) -> None:
    """Run Step 4 of the pipeline (upload confirmed video and metadata to YouTube)."""
    if session is not None:
        await _run_youtube_upload_with_session(job_id, settings, ws_manager, session, target_channel=target_channel)
        return

    with Session(engine) as db_session:
        await _run_youtube_upload_with_session(job_id, settings, ws_manager, db_session, target_channel=target_channel)

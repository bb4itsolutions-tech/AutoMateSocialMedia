"""Automated Instagram-to-YouTube Scheduler & Auto-Pilot Engine:
- Auto-queues unuploaded local library videos into 5/day future YouTube publishAt slots.
- Runs full AI editing (AI Director FX + Pro Captions + Subscribe CTA + AI Thumbnail + Metadata)
  in a temporary workspace before uploading, keeping data/library/ originals untouched.
- Enforces a 5 uploads/day YouTube API quota guard while laptop is on; YouTube's servers
  publish the videos automatically at their scheduled times even if laptop is shut down.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import random
import re
import shutil
import threading
from typing import Any, Optional
import uuid

from sqlmodel import Session, select

from app.config import settings
from app.database import engine
from app.models import Job, JobStatus, YouTubeResult
from app.services.ai_director import VibeType, _probe_duration, generate_edit_plan
from app.services.ai_metadata import generate_metadata
from app.services.caption_gen import CaptionMode, CaptionStyle, generate_video_captions
from app.services.fx_renderer import render_ai_effects
from app.services.learning_memory import build_learning_context, record_editing_choice, record_job_edit_recipe
from app.services.local_library import (
    _meta_path,
    delete_library_item,
    extract_part_number,
    find_manual_uploaded_job,
    get_library_item,
    list_library_items,
    mark_library_item_uploaded,
    set_library_safety_status,
)
from app.services.safety_filter import review_video_safety
from app.services.narrator import generate_narrator_script, render_narrated_video
from app.services.thumbnail_gen import generate_ai_thumbnail
from app.services.youtube_upload import resolve_credentials_path, update_youtube_publish_at, upload_to_youtube

logger = logging.getLogger(__name__)

# Prevent concurrent background + manual runs from double-uploading the same item.
_scheduler_lock = asyncio.Lock()
_current_item_task: Optional[asyncio.Task[Any]] = None
_cancel_requested: bool = False
_current_activity: dict[str, Any] = {
    "state": "idle",
    "platform": None,
    "step_index": 0,
    "total_steps": 5,
    "step_label": "",
    "item_id": None,
    "filename": None,
}

# Peak YouTube viewer hours (8 AM - 9 PM IST): morning, 12-3 PM peak, 5:30 PM, 8 PM peak
DEFAULT_TIME_SLOTS = ["08:30", "12:00", "14:30", "17:30", "20:00"]
_OVERFLOW_TIME_SLOTS = (
    "07:15", "09:45", "10:45", "11:30", "13:15",
    "15:45", "16:30", "18:45", "20:45", "21:30", "22:15", "23:00",
)
MAX_UPLOADS_PER_DAY = 20


def _clamp_per_day(val: Any, fallback: int = 5) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        n = fallback
    return max(1, min(MAX_UPLOADS_PER_DAY, n))


def _get_platform_daily_limit(cfg: dict[str, Any], platform: str) -> int:
    fallback = _clamp_per_day(cfg.get("per_day", 5))
    key = "yt_per_day" if platform == "youtube" else "ig_per_day"
    return _clamp_per_day(cfg.get(key, fallback), fallback)


def _data_dir() -> Path:
    p = Path(settings.VIDEOS_DIR).parent
    p.mkdir(parents=True, exist_ok=True)
    return p


def _schedule_file() -> Path:
    return _data_dir() / "schedule_queue.json"


def _config_file() -> Path:
    return _data_dir() / "scheduler_config.json"


def _quota_file() -> Path:
    return _data_dir() / "yt_api_quota_usage.json"


_YT_UPLOAD_UNIT_COST = 1600
_YT_UPDATE_UNIT_COST = 50
_YT_ID_EXTRACT_RE = re.compile(r"(?:youtu\.be/|v=|/shorts/)([A-Za-z0-9_-]{11})")


def _record_api_units(platform: str, units: int) -> None:
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    today_str = datetime.now(local_tz).strftime("%Y-%m-%d")
    qf = _quota_file()
    data: dict[str, Any] = {}
    if qf.is_file():
        try:
            data = json.loads(qf.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    day_bucket = data.get(today_str) if isinstance(data.get(today_str), dict) else {}
    day_bucket[platform] = int(day_bucket.get(platform, 0)) + max(0, int(units))
    # Keep only recent 7 days
    recent_keys = sorted(data.keys())[-6:]
    cleaned = {k: data[k] for k in recent_keys if k != today_str}
    cleaned[today_str] = day_bucket
    qf.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")


def _get_api_units_used(queue: list[dict[str, Any]], platform: str) -> int:
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    today_str = datetime.now(local_tz).strftime("%Y-%m-%d")
    recorded = 0
    qf = _quota_file()
    if qf.is_file():
        try:
            data = json.loads(qf.read_text(encoding="utf-8"))
            recorded = int((data.get(today_str) or {}).get(platform, 0))
        except Exception:
            recorded = 0
    inferred = _uploads_today_count(queue, platform_filter=platform) * _YT_UPLOAD_UNIT_COST
    return max(recorded, inferred)


def _load_queue() -> list[dict[str, Any]]:
    sf = _schedule_file()
    if not sf.is_file():
        return []
    try:
        return json.loads(sf.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_queue(items: list[dict[str, Any]]) -> None:
    _schedule_file().write_text(json.dumps(items, indent=2), encoding="utf-8")


def get_scheduler_config() -> dict[str, Any]:
    default = {
        "autopilot_enabled": False,
        "ig_autopilot_enabled": False,
        "yt_autopilot_enabled": False,
        "per_day": 5,
        "ig_per_day": 5,
        "yt_per_day": 5,
        "yt_api_daily_units": 10000,
        "preupload_extra_on_quota": True,
        "time_slots": list(DEFAULT_TIME_SLOTS),
        "vibe": "auto",
        "caption_mode": "romanized",
        "caption_style": "auto",
        "enable_ai_fx": True,
        "enable_captions": True,
        "subscribe_cta": True,
        "subscribe_text": "Subscribe for more",
        "enable_safety_filter": True,
        "safety_strictness": "balanced",
        "ig_target_channel": "ig",
        "ig_mirror_flip": False,
        "yt_target_channel": "youtube_2d",
        "yt_language": "telugu",
        "yt_caption_script": "native",
        "yt_tone": "satire",
        "yt_voice_profile": "cute_female",
    }
    cf = _config_file()
    if not cf.is_file():
        return default
    try:
        stored = json.loads(cf.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            default.update(stored)
            if "per_day" in stored:
                legacy = _clamp_per_day(stored["per_day"])
                if "ig_per_day" not in stored:
                    default["ig_per_day"] = legacy
                if "yt_per_day" not in stored:
                    default["yt_per_day"] = legacy
    except Exception:
        pass
    default["per_day"] = _clamp_per_day(default.get("per_day", 5))
    default["ig_per_day"] = _clamp_per_day(default.get("ig_per_day", default["per_day"]))
    default["yt_per_day"] = _clamp_per_day(default.get("yt_per_day", default["per_day"]))
    try:
        default["yt_api_daily_units"] = max(1600, min(200000, int(default.get("yt_api_daily_units", 10000))))
    except (TypeError, ValueError):
        default["yt_api_daily_units"] = 10000
    default["preupload_extra_on_quota"] = bool(default.get("preupload_extra_on_quota", True))
    return default


def update_scheduler_config(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = get_scheduler_config()
    for k, v in updates.items():
        if v is not None and k in cfg:
            cfg[k] = v
    cfg["autopilot_enabled"] = bool(cfg.get("ig_autopilot_enabled") or cfg.get("yt_autopilot_enabled"))
    if "per_day" in updates and updates["per_day"] is not None:
        base_limit = _clamp_per_day(updates["per_day"])
        cfg["per_day"] = base_limit
        if updates.get("ig_per_day") is None:
            cfg["ig_per_day"] = base_limit
        if updates.get("yt_per_day") is None:
            cfg["yt_per_day"] = base_limit
    cfg["ig_per_day"] = _clamp_per_day(cfg.get("ig_per_day", 5))
    cfg["yt_per_day"] = _clamp_per_day(cfg.get("yt_per_day", 5))
    if "per_day" not in updates or updates["per_day"] is None:
        cfg["per_day"] = max(cfg["ig_per_day"], cfg["yt_per_day"])
    else:
        cfg["per_day"] = _clamp_per_day(cfg["per_day"])
    _config_file().write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def recover_interrupted_items() -> None:
    """Reset interrupted items after shutdown and self-heal any expired or under-filled slots."""
    queue = _load_queue()
    changed = False
    for item in queue:
        if item.get("status") in {"editing", "uploading"}:
            item["status"] = "scheduled"
            item["error"] = None
            changed = True
    if changed:
        _save_queue(queue)
    normalize_schedule_if_needed()


def _display_name(item: dict[str, Any]) -> str:
    raw = (
        item.get("title")
        or item.get("ig_caption")
        or item.get("filename")
        or item.get("id")
        or ""
    )
    first_line = str(raw).strip().splitlines()[0] if str(raw).strip() else ""
    return first_line[:90] or str(item.get("filename") or item.get("id") or "")


def list_scheduled_items() -> list[dict[str, Any]]:
    if not _scheduler_lock.locked():
        if prune_missing_local_items() > 0:
            recalculate_pending_schedule_slots()
    queue = _load_queue()
    for q in queue:
        if not q.get("ig_caption") and q.get("library_item_id"):
            lib = get_library_item(q["library_item_id"])
            if lib and lib.get("ig_caption"):
                q["ig_caption"] = lib["ig_caption"]
    return queue


def cancel_scheduled_item(sched_id: str) -> bool:
    queue = _load_queue()
    target = next((q for q in queue if q.get("id") == sched_id), None)
    if target and target.get("library_item_id"):
        return purge_deleted_library_item(str(target["library_item_id"]))
    new_queue = [q for q in queue if q.get("id") != sched_id]
    if len(new_queue) == len(queue):
        return False
    _save_queue(new_queue)
    if target and target.get("status") == "scheduled":
        plat = target.get("platform") or "instagram"
        recalculate_pending_schedule_slots(platform_filter=plat)
    return True


def prune_missing_local_items() -> int:
    """Remove non-uploaded schedule entries whose local video file or metadata was deleted from disk."""
    queue = _load_queue()
    if not queue:
        return 0
    active_sched_id = _current_activity.get("item_id") if _scheduler_lock.locked() else None
    kept: list[dict[str, Any]] = []
    pruned = 0
    for q in queue:
        st = q.get("status")
        if st == "uploaded_scheduled" or (active_sched_id and q.get("id") == active_sched_id):
            kept.append(q)
            continue
        vp_str = q.get("video_path")
        lib_id = q.get("library_item_id")
        file_missing = not vp_str or not Path(vp_str).is_file()
        meta_missing = bool(lib_id) and not _meta_path(str(lib_id)).is_file()
        if file_missing or meta_missing:
            if lib_id and file_missing:
                delete_library_item(str(lib_id))
            pruned += 1
            continue
        kept.append(q)
    if pruned:
        _save_queue(kept)
    return pruned


def purge_deleted_library_item(item_id: str) -> bool:
    """Delete a local library video, stop it if processing, remove from schedule queue, and close slot gaps."""
    queue = _load_queue()
    if _scheduler_lock.locked():
        active_sched_id = _current_activity.get("item_id")
        if any(q.get("id") == active_sched_id and q.get("library_item_id") == item_id for q in queue):
            stop_current_processing()

    deleted = delete_library_item(item_id)
    queue_after = _load_queue()
    cleaned = [
        q for q in queue_after
        if q.get("library_item_id") != item_id
    ]
    queue_changed = len(cleaned) != len(queue_after)
    if queue_changed:
        _save_queue(cleaned)
    if deleted or queue_changed:
        recalculate_pending_schedule_slots()
        return True
    return False


def reactivate_approved_library_item(item_id: str) -> dict[str, Any]:
    """Clear blocked/failed queue status for a manually approved video and make it schedulable again."""
    lib_item = get_library_item(item_id)
    if not lib_item or lib_item.get("uploaded_to_youtube"):
        return {"queued": False, "auto_pilot": False}

    queue = _load_queue()
    had_queue_entry = False
    already_active = False
    cleaned: list[dict[str, Any]] = []
    for q in queue:
        if q.get("library_item_id") == item_id and q.get("status") != "uploaded_scheduled":
            if q.get("status") in {"scheduled", "safety_check", "editing", "uploading"}:
                already_active = True
                cleaned.append(q)
            else:
                had_queue_entry = True
                continue
        else:
            cleaned.append(q)

    if len(cleaned) != len(queue):
        _save_queue(cleaned)

    cfg = get_scheduler_config()
    plat = "youtube" if lib_item.get("source") == "youtube" else "instagram"
    auto_on = bool(cfg.get("yt_autopilot_enabled") if plat == "youtube" else cfg.get("ig_autopilot_enabled"))

    queued_now = already_active
    if not already_active and (auto_on or had_queue_entry):
        added = create_schedule_batch(
            item_ids=[item_id],
            per_day=None,
            time_slots=cfg.get("time_slots"),
            auto_ai_metadata=True,
            prioritize=True,
        )
        queued_now = bool(added)
        if queued_now:
            normalize_schedule_if_needed(platform_filter=plat)

    return {"queued": queued_now, "auto_pilot": auto_on}


def retry_scheduled_item(sched_id: str) -> bool:
    queue = _load_queue()
    for q in queue:
        if q.get("id") == sched_id and q.get("status") == "failed":
            q["status"] = "scheduled"
            q["error"] = None
            _save_queue(queue)
            return True
    return False


def prioritize_scheduled_item(sched_id: str) -> bool:
    """Move a scheduled item to the earliest upcoming slot on its platform."""
    queue = _load_queue()
    target = next((q for q in queue if q.get("id") == sched_id and q.get("status") == "scheduled"), None)
    if not target:
        return False
    plat = target.get("platform") or "instagram"
    same_plat = [
        q for q in queue
        if q.get("status") == "scheduled" and (q.get("platform") or "instagram") == plat
    ]
    if len(same_plat) <= 1:
        return True
    earliest = min(same_plat, key=lambda q: q.get("publish_at_local", "9999"))
    if earliest.get("id") == target.get("id"):
        return True
    # Swap timestamps & move target before earliest in queue order
    target["publish_at_local"], earliest["publish_at_local"] = (
        earliest.get("publish_at_local"),
        target.get("publish_at_local"),
    )
    target["publish_at_utc"], earliest["publish_at_utc"] = (
        earliest.get("publish_at_utc"),
        target.get("publish_at_utc"),
    )
    target["manual_order"] = True
    queue.sort(key=lambda q: q.get("publish_at_local", "9999"))
    _save_queue(queue)
    return True


def move_scheduled_item(sched_id: str, direction: str) -> bool:
    """Swap a waiting scheduled item one position up (earlier) or down (later) on its platform."""
    queue = _load_queue()
    target = next((q for q in queue if q.get("id") == sched_id and q.get("status") == "scheduled"), None)
    if not target:
        return False
    plat = target.get("platform") or "instagram"
    same_plat = sorted(
        [
            q for q in queue
            if q.get("status") == "scheduled" and (q.get("platform") or "instagram") == plat
        ],
        key=lambda q: q.get("publish_at_local", "9999"),
    )
    idx = next((i for i, q in enumerate(same_plat) if q.get("id") == sched_id), -1)
    if idx < 0:
        return False
    swap_idx = idx - 1 if direction == "up" else idx + 1
    if swap_idx < 0 or swap_idx >= len(same_plat):
        return False
    neighbor = same_plat[swap_idx]
    target["publish_at_local"], neighbor["publish_at_local"] = (
        neighbor.get("publish_at_local"),
        target.get("publish_at_local"),
    )
    target["publish_at_utc"], neighbor["publish_at_utc"] = (
        neighbor.get("publish_at_utc"),
        target.get("publish_at_utc"),
    )
    target["manual_order"] = True
    neighbor["manual_order"] = True
    queue.sort(key=lambda q: q.get("publish_at_local", "9999"))
    _save_queue(queue)
    return True


async def reschedule_scheduled_item(sched_id: str, new_publish_at_local: str) -> dict[str, Any]:
    """Change publishAt date/time for a waiting OR already-uploaded scheduled YouTube video."""
    clean_str = (new_publish_at_local or "").strip().replace("T", " ")
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    try:
        dt_local = datetime.strptime(clean_str[:16], "%Y-%m-%d %H:%M").replace(tzinfo=local_tz)
    except ValueError as exc:
        raise ValueError("Invalid datetime format. Use YYYY-MM-DD HH:MM.") from exc

    if dt_local <= datetime.now(local_tz) + timedelta(minutes=2):
        raise ValueError("Scheduled publish time must be in the future.")

    new_local_str = dt_local.strftime("%Y-%m-%d %H:%M")
    new_utc_str = dt_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    queue = _load_queue()
    target = next((q for q in queue if q.get("id") == sched_id), None)
    if not target:
        raise KeyError("Scheduled item not found.")

    plat = target.get("platform") or "instagram"
    if target.get("status") == "uploaded_scheduled" and target.get("youtube_url"):
        m = _YT_ID_EXTRACT_RE.search(str(target["youtube_url"]))
        if m:
            yt_id = m.group(1)
            cfg = get_scheduler_config()
            target_slot = cfg.get("yt_target_channel", "youtube_2d") if plat == "youtube" else cfg.get("ig_target_channel", "ig")
            creds_path = resolve_credentials_path(settings.TOKENS_DIR, target_slot)
            if not creds_path.is_file():
                ig_c = resolve_credentials_path(settings.TOKENS_DIR, "ig")
                yt_c = resolve_credentials_path(settings.TOKENS_DIR, "youtube_2d")
                creds_path = ig_c if ig_c.is_file() else yt_c
            if not creds_path.is_file():
                raise RuntimeError("YouTube credentials not connected.")
            await update_youtube_publish_at(yt_id, new_utc_str, str(creds_path))
            _record_api_units(plat, _YT_UPDATE_UNIT_COST)

    target["publish_at_local"] = new_local_str
    target["publish_at_utc"] = new_utc_str
    if target.get("status") == "scheduled":
        target["manual_order"] = True
    queue.sort(key=lambda q: q.get("publish_at_local", "9999"))
    _save_queue(queue)
    return target


def reorder_waiting_by_part(platform: str = "youtube") -> int:
    """Reset manual overrides on waiting items and sort cleanly by Episode/Part order."""
    queue = _load_queue()
    changed = False
    for q in queue:
        if q.get("status") == "scheduled" and (q.get("platform") or "instagram") == platform:
            if q.pop("manual_order", None) is not None:
                changed = True
    if changed:
        _save_queue(queue)
    return recalculate_pending_schedule_slots(platform_filter=platform)


def stop_current_processing(platform_filter: Optional[str] = None) -> dict[str, Any]:
    """Request cancellation of the currently running Auto-Pilot editing/upload task."""
    global _cancel_requested
    if platform_filter and _current_activity.get("platform") not in (None, platform_filter):
        return {"stopped": False, "detail": f"No active {platform_filter} Auto-Pilot task running."}
    _cancel_requested = True
    if _current_item_task is not None and not _current_item_task.done():
        item_id = _current_activity.get("item_id")
        filename = _current_activity.get("filename")
        _current_item_task.cancel()
        return {"stopped": True, "item_id": item_id, "filename": filename}
    return {"stopped": False, "detail": "No active Auto-Pilot task running."}


def _uploads_today_count(queue: list[dict[str, Any]], platform_filter: Optional[str] = None) -> int:
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    today_str = datetime.now(local_tz).strftime("%Y-%m-%d")
    count = 0
    seen_yt_urls: set[str] = set()
    for q in queue:
        if q.get("status") == "uploaded_scheduled" and q.get("uploaded_on_local_date") == today_str:
            if platform_filter and (q.get("platform") or "instagram") != platform_filter:
                continue
            count += 1
            if q.get("youtube_url"):
                seen_yt_urls.add(str(q["youtube_url"]).strip())

    # Also count manual uploads completed today (so manual + auto stay within daily_limit)
    try:
        with Session(engine) as session:
            rows = session.exec(
                select(Job, YouTubeResult)
                .join(YouTubeResult, YouTubeResult.job_id == Job.id)
                .where(Job.status == JobStatus.COMPLETED)
            ).all()
            for job, yt in rows:
                if not yt or not yt.uploaded_at:
                    continue
                up_dt = yt.uploaded_at
                if up_dt.tzinfo is None:
                    up_dt = up_dt.replace(tzinfo=timezone.utc)
                if up_dt.astimezone(local_tz).strftime("%Y-%m-%d") != today_str:
                    continue
                if yt.youtube_url and yt.youtube_url.strip() in seen_yt_urls:
                    continue
                j_url = (job.instagram_url or "").lower()
                j_plat = "youtube" if ("youtube.com" in j_url or "youtu.be" in j_url) else "instagram"
                if platform_filter and j_plat != platform_filter:
                    continue
                count += 1
                if yt.youtube_url:
                    seen_yt_urls.add(yt.youtube_url.strip())
    except Exception:
        pass

    return count


def get_scheduler_status() -> dict[str, Any]:
    cfg = get_scheduler_config()
    queue = _load_queue()
    creds_ok = (
        resolve_credentials_path(settings.TOKENS_DIR, "ig").is_file()
        or resolve_credentials_path(settings.TOKENS_DIR, "youtube_2d").is_file()
    )
    pending = [q for q in queue if q.get("status") in {"scheduled", "editing", "uploading"}]
    completed = [q for q in queue if q.get("status") == "uploaded_scheduled"]
    failed = [q for q in queue if q.get("status") == "failed"]
    unuploaded_lib = len(list_library_items(only_unuploaded=True))

    api_limit = int(cfg.get("yt_api_daily_units", 10000))
    ig_units_used = _get_api_units_used(queue, "instagram")
    yt_units_used = _get_api_units_used(queue, "youtube")
    ig_units_left = max(0, api_limit - ig_units_used)
    yt_units_left = max(0, api_limit - yt_units_used)

    return {
        "config": cfg,
        "youtube_connected": creds_ok,
        "uploads_today": _uploads_today_count(queue),
        "ig_uploads_today": _uploads_today_count(queue, platform_filter="instagram"),
        "yt_uploads_today": _uploads_today_count(queue, platform_filter="youtube"),
        "daily_limit": cfg["per_day"],
        "ig_daily_limit": _get_platform_daily_limit(cfg, "instagram"),
        "yt_daily_limit": _get_platform_daily_limit(cfg, "youtube"),
        "ig_units_used": ig_units_used,
        "ig_units_limit": api_limit,
        "ig_units_left": ig_units_left,
        "ig_extra_uploads_possible": ig_units_left // _YT_UPLOAD_UNIT_COST,
        "yt_units_used": yt_units_used,
        "yt_units_limit": api_limit,
        "yt_units_left": yt_units_left,
        "yt_extra_uploads_possible": yt_units_left // _YT_UPLOAD_UNIT_COST,
        "pending_count": len(pending),
        "completed_count": len(completed),
        "failed_count": len(failed),
        "library_active_count": unuploaded_lib,
        "runner_mode": os.environ.get("INSTA2TUBE_RUNNER_MODE", "app"),
        "activity": dict(_current_activity),
    }


def _next_available_slot(
    taken_local_slots: set[str],
    base_day: datetime,
    now_local: datetime,
    slots: list[str],
    daily_limit: int,
) -> datetime:
    day_offset = 0
    step_slots = [f"{m // 60:02d}:{m % 60:02d}" for m in range(6 * 60 + 30, 23 * 60 + 51, 20)]
    while day_offset < 180:
        day_dt = base_day + timedelta(days=day_offset)
        day_str = day_dt.strftime("%Y-%m-%d")
        used_on_day = sum(1 for s in taken_local_slots if s.startswith(day_str))
        if used_on_day < daily_limit:
            candidate_times = list(slots)
            if daily_limit > len(slots):
                seen = set(candidate_times)
                for extra in (*_OVERFLOW_TIME_SLOTS, *step_slots):
                    if extra not in seen:
                        candidate_times.append(extra)
                        seen.add(extra)
            for slot_str in candidate_times:
                try:
                    hh, mm = (int(x) for x in slot_str.split(":", 1))
                except ValueError:
                    continue
                cand = day_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
                cand_key = cand.strftime("%Y-%m-%d %H:%M")
                if cand > now_local + timedelta(minutes=10) and cand_key not in taken_local_slots:
                    return cand
        day_offset += 1
    return now_local + timedelta(hours=1)


def recalculate_pending_schedule_slots(platform_filter: Optional[str] = None) -> int:
    """Re-assign upcoming time slots for waiting 'scheduled' items in exact queue order.

    - Skips Today when today's upload limit is already reached so no dead Waiting slots remain on Today.
    - Packs every day up to that platform's daily_limit (counting already-uploaded future slots).
    """
    cfg = get_scheduler_config()
    slots = [s.strip() for s in (cfg.get("time_slots") or DEFAULT_TIME_SLOTS) if s.strip()] or list(DEFAULT_TIME_SLOTS)
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    now_local = datetime.now(local_tz)
    today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)

    queue = _load_queue()
    kept: list[dict[str, Any]] = []
    pending_by_plat: dict[str, list[dict[str, Any]]] = {"instagram": [], "youtube": []}

    for q in queue:
        plat = q.get("platform") or "instagram"
        if q.get("status") == "scheduled" and (platform_filter is None or plat == platform_filter):
            pending_by_plat.setdefault(plat, []).append(q)
        else:
            kept.append(q)

    if not any(pending_by_plat.values()):
        return 0

    taken_by_plat: dict[str, set[str]] = {"instagram": set(), "youtube": set()}
    for q in kept:
        if q.get("status") in {"scheduled", "editing", "uploading", "uploaded_scheduled"}:
            plat = q.get("platform") or "instagram"
            if q.get("publish_at_local"):
                taken_by_plat.setdefault(plat, set()).add(q["publish_at_local"])

    reassigned = 0
    for plat, items_list in pending_by_plat.items():
        if not items_list:
            continue
        manual_items = sorted(
            [x for x in items_list if x.get("manual_order")],
            key=lambda x: x.get("publish_at_local", "9999"),
        )
        auto_items = [x for x in items_list if not x.get("manual_order")]
        if plat == "youtube":
            auto_items.sort(key=lambda x: _auto_sort_key(get_library_item(x.get("library_item_id", "")) or x))
        else:
            auto_items.sort(key=lambda x: x.get("publish_at_local", "9999"))
        ordered_items = manual_items + auto_items

        daily_limit = _get_platform_daily_limit(cfg, plat)
        uploads_today = _uploads_today_count(kept, platform_filter=plat)
        plat_base_day = (
            today_start + timedelta(days=1)
            if uploads_today >= daily_limit
            else today_start
        )
        plat_taken = taken_by_plat.setdefault(plat, set())
        for q in ordered_items:
            target_local = _next_available_slot(plat_taken, plat_base_day, now_local, slots, daily_limit)
            local_key = target_local.strftime("%Y-%m-%d %H:%M")
            plat_taken.add(local_key)
            q["publish_at_local"] = local_key
            q["publish_at_utc"] = target_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            kept.append(q)
            reassigned += 1

    kept.sort(key=lambda q: q.get("publish_at_local", "9999"))
    _save_queue(kept)
    return reassigned


def normalize_schedule_if_needed(platform_filter: Optional[str] = None) -> int:
    """Self-heal waiting slots when local files are deleted, slots expire, or future days have gaps."""
    pruned = prune_missing_local_items()
    cfg = get_scheduler_config()
    queue = _load_queue()
    if not queue:
        return pruned
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    now_local = datetime.now(local_tz)
    now_utc = datetime.now(timezone.utc)
    today_str = now_local.strftime("%Y-%m-%d")

    rebalanced = 0
    platforms = [platform_filter] if platform_filter else ["instagram", "youtube"]
    for plat in platforms:
        daily_limit = _get_platform_daily_limit(cfg, plat)
        uploads_today = _uploads_today_count(queue, platform_filter=plat)
        plat_waiting = [
            q for q in queue
            if (q.get("platform") or "instagram") == plat and q.get("status") == "scheduled"
        ]
        if not plat_waiting:
            continue

        needs_fix = False
        # 1. Any expired slot or waiting item placed on Today when Today's upload quota is already full
        for q in plat_waiting:
            day_part = (q.get("publish_at_local") or "").split(" ")[0]
            if uploads_today >= daily_limit and day_part <= today_str:
                needs_fix = True
                break
            try:
                pub_dt = datetime.fromisoformat(str(q.get("publish_at_utc", "")).replace("Z", "+00:00"))
            except Exception:
                pub_dt = now_utc
            if pub_dt <= now_utc + timedelta(minutes=5):
                needs_fix = True
                break

        # 2. Any future day (tomorrow onward) has fewer active items than daily_limit while a later day has waiting items
        if not needs_fix:
            active_by_day: dict[str, int] = {}
            waiting_days: set[str] = set()
            for q in queue:
                if (q.get("platform") or "instagram") != plat:
                    continue
                if q.get("status") not in {"scheduled", "editing", "uploading", "uploaded_scheduled"}:
                    continue
                d_str = (q.get("publish_at_local") or "").split(" ")[0]
                if not d_str or d_str <= today_str:
                    continue
                active_by_day[d_str] = active_by_day.get(d_str, 0) + 1
                if q.get("status") == "scheduled":
                    waiting_days.add(d_str)
            if len(waiting_days) > 1:
                sorted_days = sorted(waiting_days)
                for earlier_day in sorted_days[:-1]:
                    if active_by_day.get(earlier_day, 0) < daily_limit:
                        needs_fix = True
                        break

        if needs_fix:
            rebalanced += recalculate_pending_schedule_slots(platform_filter=plat)
            queue = _load_queue()

    return rebalanced


def create_schedule_batch(
    item_ids: list[str],
    per_day: Optional[int] = None,
    start_date: Optional[str] = None,
    time_slots: Optional[list[str]] = None,
    auto_ai_metadata: bool = True,
    prioritize: bool = False,
    manual_order: bool = False,
) -> list[dict[str, Any]]:
    """Assign daily YouTube publishAt time slots per platform using configured daily limits.
    When `prioritize=True`, selected items are placed at the front of their platform's waiting queue.
    """
    cfg = get_scheduler_config()
    slots = [s.strip() for s in (time_slots or cfg.get("time_slots") or DEFAULT_TIME_SLOTS) if s.strip()] or list(DEFAULT_TIME_SLOTS)
    explicit_limit = _clamp_per_day(per_day) if per_day is not None else None

    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    if start_date:
        base_day = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=local_tz)
    else:
        base_day = datetime.now(local_tz).replace(hour=0, minute=0, second=0, microsecond=0)

    now_local = datetime.now(local_tz)
    queue = _load_queue()
    added: list[dict[str, Any]] = []

    if prioritize and item_ids:
        sel_set = set(item_ids)
        deferred_by_plat: dict[str, list[dict[str, Any]]] = {"instagram": [], "youtube": []}
        kept_queue: list[dict[str, Any]] = []
        for q in queue:
            if q.get("library_item_id") in sel_set and q.get("status") in {"scheduled", "failed", "blocked_review"}:
                continue
            if q.get("status") == "scheduled":
                plat = q.get("platform") or "instagram"
                deferred_by_plat.setdefault(plat, []).append(q)
            else:
                kept_queue.append(q)
        queue = kept_queue
    else:
        deferred_by_plat = {"instagram": [], "youtube": []}

    already_queued_ids = {
        q.get("library_item_id")
        for q in queue
        if q.get("status") in {"scheduled", "editing", "uploading", "uploaded_scheduled"}
    }
    taken_by_plat: dict[str, set[str]] = {
        "instagram": {
            q.get("publish_at_local", "")
            for q in queue
            if (q.get("platform") or "instagram") == "instagram"
            and q.get("status") in {"scheduled", "editing", "uploading", "uploaded_scheduled"}
        },
        "youtube": {
            q.get("publish_at_local", "")
            for q in queue
            if (q.get("platform") or "instagram") == "youtube"
            and q.get("status") in {"scheduled", "editing", "uploading", "uploaded_scheduled"}
        },
    }

    for item_id in item_ids:
        if item_id in already_queued_ids:
            continue
        lib_item = get_library_item(item_id)
        if not lib_item or lib_item.get("uploaded_to_youtube"):
            continue
        manual_yt = find_manual_uploaded_job(lib_item.get("instagram_url"))
        if manual_yt:
            mark_library_item_uploaded(item_id, youtube_url=manual_yt)
            continue

        plat = "youtube" if lib_item.get("source") == "youtube" else "instagram"
        plat_limit = explicit_limit if explicit_limit is not None else _get_platform_daily_limit(cfg, plat)
        plat_base_day = base_day
        if not start_date and _uploads_today_count(queue, platform_filter=plat) >= plat_limit:
            plat_base_day = base_day + timedelta(days=1)
        plat_taken = taken_by_plat.setdefault(plat, set())
        target_local = _next_available_slot(plat_taken, plat_base_day, now_local, slots, plat_limit)
        local_key = target_local.strftime("%Y-%m-%d %H:%M")
        plat_taken.add(local_key)
        publish_utc = target_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        entry = {
            "id": str(uuid.uuid4())[:12],
            "library_item_id": item_id,
            "platform": plat,
            "filename": lib_item.get("filename"),
            "video_path": lib_item.get("video_path"),
            "thumbnail_path": lib_item.get("thumbnail_path"),
            "ig_caption": lib_item.get("ig_caption", ""),
            "ig_username": lib_item.get("ig_username", ""),
            "publish_at_utc": publish_utc,
            "publish_at_local": local_key,
            "auto_ai_metadata": auto_ai_metadata,
            "manual_order": bool(manual_order or prioritize),
            "status": "scheduled",
            "youtube_url": None,
            "title": None,
            "error": None,
        }
        queue.append(entry)
        added.append(entry)

    if prioritize:
        for plat, items_list in deferred_by_plat.items():
            plat_limit = explicit_limit if explicit_limit is not None else _get_platform_daily_limit(cfg, plat)
            plat_base_day = base_day
            if not start_date and _uploads_today_count(queue, platform_filter=plat) >= plat_limit:
                plat_base_day = base_day + timedelta(days=1)
            plat_taken = taken_by_plat.setdefault(plat, set())
            for q in items_list:
                target_local = _next_available_slot(plat_taken, plat_base_day, now_local, slots, plat_limit)
                local_key = target_local.strftime("%Y-%m-%d %H:%M")
                plat_taken.add(local_key)
                q["publish_at_local"] = local_key
                q["publish_at_utc"] = target_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                queue.append(q)
        queue.sort(key=lambda q: q.get("publish_at_local", "9999"))

    _save_queue(queue)
    return added


def _auto_sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
    part = item.get("part_number")
    if part is None:
        part = extract_part_number(item.get("ig_caption") or item.get("filename") or "")
    if part is not None:
        return (0, int(part), item.get("created_at") or "")
    return (1, 0, item.get("created_at") or "")


def sync_autopilot_library() -> int:
    """If IG or YT Auto-Pilot is ON, prune deleted local videos and auto-queue matching items.

    - YouTube 2D: strictly ordered by Episode/Part number (1 -> 2 -> 3...).
    - Instagram: randomly shuffled unless the user explicitly picked an order.
    """
    prune_missing_local_items()
    cfg = get_scheduler_config()
    ig_on = bool(cfg.get("ig_autopilot_enabled"))
    yt_on = bool(cfg.get("yt_autopilot_enabled"))
    if not ig_on and not yt_on:
        return 0
    unuploaded = list_library_items(only_unuploaded=True)
    yt_items = [i for i in unuploaded if i.get("source") == "youtube"] if yt_on else []
    ig_items = [i for i in unuploaded if i.get("source") != "youtube"] if ig_on else []
    yt_items.sort(key=_auto_sort_key)
    random.shuffle(ig_items)
    target_ids = [i["id"] for i in yt_items] + [i["id"] for i in ig_items]
    if not target_ids:
        return 0
    added = create_schedule_batch(
        item_ids=target_ids,
        per_day=None,
        time_slots=cfg.get("time_slots"),
        auto_ai_metadata=True,
        manual_order=False,
    )
    return len(added)


async def _prepare_edited_assets(
    item: dict[str, Any],
    cfg: dict[str, Any],
    learning_ctx: str,
    work_dir: Path,
) -> tuple[str, Optional[str]]:
    """Run AI Director FX + Pro Captions + Subscribe CTA + AI Thumbnail into a temp workspace."""
    src_video = str(item["video_path"])
    work_dir.mkdir(parents=True, exist_ok=True)
    edited_video = str(work_dir / f"edited_{item['id']}.mp4")
    thumb_out = str(work_dir / f"thumb_{item['id']}.jpg")

    duration = _probe_duration(src_video)
    vibe: VibeType = cfg.get("vibe", "auto")
    cap_mode: CaptionMode = cfg.get("caption_mode", "romanized")
    cap_style: CaptionStyle = cfg.get("caption_style", "auto")

    # Apply Lab rules ONLY when explicitly promoted (auto_apply_to_autopilot=True)
    from app.services.lab_studio import get_active_autopilot_lab_rules

    lab_rules = get_active_autopilot_lab_rules()
    lab_enabled_effects: Optional[list[str]] = None
    effective_learning_ctx = learning_ctx
    if lab_rules:
        if vibe == "auto" and lab_rules.get("preferred_vibe") and lab_rules["preferred_vibe"] != "auto":
            vibe = lab_rules["preferred_vibe"]  # type: ignore[assignment]
        if cap_style == "auto" and lab_rules.get("preferred_caption_style") and lab_rules["preferred_caption_style"] != "auto":
            cap_style = lab_rules["preferred_caption_style"]  # type: ignore[assignment]
        drops = set(lab_rules.get("drop_effects") or [])
        boosts = [e for e in (lab_rules.get("boost_effects") or []) if e not in drops]
        base_pool = boosts if boosts else [e for e in ("zoom_in", "zoom_out", "bloom", "punch_in") if e not in drops]
        if base_pool:
            lab_enabled_effects = base_pool
        if lab_rules.get("notes"):
            effective_learning_ctx = (
                f"{learning_ctx}\nPROMOTED LAB RULES:\n"
                + "\n".join(f"- {n}" for n in lab_rules["notes"][:4])
            ).strip()

    edl: dict[str, Any] = {
        "vibe": "minimal",
        "color_grade": "none",
        "duration": duration,
        "segments": [],
        "captions": [],
        "caption_style": "hormozi",
        "subscribe_cta": bool(cfg.get("subscribe_cta", True)),
        "subscribe_text": str(cfg.get("subscribe_text") or "Subscribe for more")[:36],
        "hook_text": "",
        "thumbnail_timestamp": min(1.5, duration / 2),
    }

    if cfg.get("enable_ai_fx", True):
        try:
            edl = await generate_edit_plan(
                video_path=src_video,
                ig_caption=item.get("ig_caption") or "",
                api_key=settings.GEMINI_API_KEY,
                vibe=vibe,
                enabled_effects=lab_enabled_effects,
                learning_context=effective_learning_ctx,
            )
            edl["subscribe_cta"] = bool(cfg.get("subscribe_cta", True))
            edl["subscribe_text"] = str(cfg.get("subscribe_text") or "Subscribe for more")[:36]
        except Exception as exc:
            logger.warning("Auto-scheduler AI Director fallback for %s: %s", item.get("id"), exc)

    if cfg.get("enable_captions", True):
        try:
            cap_res = await generate_video_captions(
                video_path=src_video,
                duration=duration,
                api_key=settings.GEMINI_API_KEY,
                mode=cap_mode,
                style=cap_style,
                learning_context=effective_learning_ctx,
            )
            if cap_res.get("captions"):
                edl["captions"] = cap_res["captions"]
                edl["caption_style"] = cap_res.get("style", "hormozi")
        except Exception as exc:
            logger.warning("Auto-scheduler captions skipped for %s: %s", item.get("id"), exc)

    edl["mirror_horizontal"] = bool(cfg.get("ig_mirror_flip", False))
    edl["render_hook_banner"] = False

    record_job_edit_recipe(
        job_id=f"sched_{item['id']}",
        vibe=str(edl.get("vibe", "auto")),
        color_grade=str(edl.get("color_grade", "none")),
        effects=[s.get("effect") for s in (edl.get("segments") or []) if s.get("effect")],
        caption_style=str(edl.get("caption_style", "hormozi")),
        caption_mode=cap_mode,
        hook_text=str(edl.get("hook_text", "")),
    )

    final_video_path = src_video
    try:
        await render_ai_effects(input_path=src_video, output_path=edited_video, edl=edl)
        if Path(edited_video).is_file():
            final_video_path = edited_video
    except Exception as exc:
        logger.warning("Auto-scheduler FX render fallback to raw video for %s: %s", item.get("id"), exc)

    final_thumb = item.get("thumbnail_path")
    try:
        await generate_ai_thumbnail(
            video_path=src_video,
            output_path=thumb_out,
            hook_text=edl.get("hook_text") or "WATCH THIS",
            timestamp_sec=float(edl.get("thumbnail_timestamp", 1.5)),
        )
        if Path(thumb_out).is_file():
            final_thumb = thumb_out
    except Exception as exc:
        logger.warning("Auto-scheduler thumbnail skipped for %s: %s", item.get("id"), exc)

    return final_video_path, final_thumb


async def preview_edit_library_item(item: dict[str, Any]) -> str:
    """Render a test edit of a single IG library item into data/previews for in-browser review."""
    cfg = get_scheduler_config()
    with Session(engine) as session:
        learning_ctx = build_learning_context(session)
    preview_dir = Path(settings.VIDEOS_DIR).resolve().parent / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    edited_video, _ = await _prepare_edited_assets(item, cfg, learning_ctx, preview_dir)
    target = preview_dir / f"preview_{item['id']}.mp4"
    if edited_video != str(target) and Path(edited_video).is_file():
        import shutil

        shutil.copy2(edited_video, target)
    return str(target)


async def process_due_scheduled_uploads(
    force_one: bool = False,
    platform_filter: Optional[str] = None,
    target_sched_id: Optional[str] = None,
) -> int:
    """Edit & upload scheduled videos immediately (up to daily_limit/day) with future publishAt."""
    global _current_item_task, _cancel_requested
    if _scheduler_lock.locked():
        return 0

    async with _scheduler_lock:
        _cancel_requested = False
        ig_creds = resolve_credentials_path(settings.TOKENS_DIR, "ig")
        yt_creds = resolve_credentials_path(settings.TOKENS_DIR, "youtube_2d")
        if not ig_creds.is_file() and not yt_creds.is_file():
            return 0
        creds_path = ig_creds if ig_creds.is_file() else yt_creds

        if not target_sched_id:
            sync_autopilot_library()
            normalize_schedule_if_needed(platform_filter=platform_filter)
        cfg = get_scheduler_config()
        queue = _load_queue()
        local_tz = datetime.now().astimezone().tzinfo or timezone.utc
        now_local = datetime.now(local_tz)
        today_str = now_local.strftime("%Y-%m-%d")
        processed = 0

        for item in queue:
            if target_sched_id and item.get("id") != target_sched_id:
                continue
            if item.get("status") != "scheduled":
                continue

            lib_item = get_library_item(item.get("library_item_id", ""))
            is_yt_source = (lib_item or {}).get("source") == "youtube" or item.get("platform") == "youtube"
            item_platform = "youtube" if is_yt_source else "instagram"
            if platform_filter and item_platform != platform_filter:
                continue
            if not force_one and not target_sched_id:
                plat_enabled = (
                    bool(cfg.get("yt_autopilot_enabled"))
                    if item_platform == "youtube"
                    else bool(cfg.get("ig_autopilot_enabled"))
                )
                if not plat_enabled:
                    continue
            manual_yt = find_manual_uploaded_job((lib_item or {}).get("instagram_url"))
            if manual_yt:
                item["status"] = "uploaded_scheduled"
                item["youtube_url"] = manual_yt
                if item.get("library_item_id"):
                    mark_library_item_uploaded(item["library_item_id"], youtube_url=manual_yt)
                _save_queue(queue)
                continue

            plat_daily_limit = _get_platform_daily_limit(cfg, item_platform)
            uploads_now = _uploads_today_count(queue, platform_filter=item_platform)
            if not force_one and uploads_now >= plat_daily_limit:
                # If user enabled extra next-day pre-uploading and API units remain today, pre-upload up to +2 tomorrow items
                api_limit = int(cfg.get("yt_api_daily_units", 10000))
                units_left = max(0, api_limit - _get_api_units_used(queue, item_platform))
                item_day = (item.get("publish_at_local") or "").split(" ")[0]
                can_preupload = (
                    bool(cfg.get("preupload_extra_on_quota", True))
                    and units_left >= _YT_UPLOAD_UNIT_COST
                    and uploads_now < plat_daily_limit + 2
                    and item_day > today_str
                )
                if not can_preupload:
                    logger.info("Daily scheduled upload limit reached for %s (%d).", item_platform, plat_daily_limit)
                    continue

            video_path = item.get("video_path")
            if not video_path or not Path(video_path).is_file():
                # Video was deleted from local disk — remove from waiting queue rather than marking failed
                if item.get("library_item_id"):
                    delete_library_item(item["library_item_id"])
                queue[:] = [q for q in queue if q.get("id") != item.get("id")]
                _save_queue(queue)
                continue

            # Ensure publishAt is always in the future (if laptop was off past the slot, bump cleanly)
            try:
                pub_dt = datetime.fromisoformat(item["publish_at_utc"].replace("Z", "+00:00"))
            except Exception:
                pub_dt = datetime.now(timezone.utc)
            if pub_dt <= datetime.now(timezone.utc) + timedelta(minutes=5):
                taken = {
                    q.get("publish_at_local", "")
                    for q in queue
                    if q.get("id") != item.get("id")
                    and (q.get("platform") or "instagram") == item_platform
                    and q.get("status") in {"editing", "uploading", "uploaded_scheduled"}
                }
                base_day = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
                next_local = _next_available_slot(
                    taken, base_day, now_local, cfg.get("time_slots") or DEFAULT_TIME_SLOTS, plat_daily_limit
                )
                item["publish_at_local"] = next_local.strftime("%Y-%m-%d %H:%M")
                item["publish_at_utc"] = next_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            work_dir = _data_dir() / "videos" / f"sched_{item['id']}"
            cancel_ev = threading.Event()

            async def _run_item() -> bool:
                # Step 1: 4-Layer Safety & Cute-Vibe Gate
                if cfg.get("enable_safety_filter", True) and (lib_item or {}).get("safety_status") != "approved":
                    item["status"] = "safety_check"
                    _current_activity.update({
                        "state": "safety_check",
                        "platform": item_platform,
                        "step_index": 1,
                        "total_steps": 5,
                        "step_label": "4-Layer Safety Scan (Pixels + Audio)...",
                        "item_id": item["id"],
                        "filename": _display_name(item),
                    })
                    _save_queue(queue)
                    safety_res = await review_video_safety(
                        video_path=video_path,
                        api_key=settings.GEMINI_API_KEY,
                        ig_username=item.get("ig_username"),
                        strictness=cfg.get("safety_strictness", "balanced"),
                    )
                    if not safety_res.get("safe"):
                        reason = str(safety_res.get("reason") or "Flagged by safety filter")
                        item["status"] = "blocked_review"
                        item["error"] = reason
                        if item.get("library_item_id"):
                            set_library_safety_status(item["library_item_id"], "blocked", reason)
                        _save_queue(queue)
                        return False
                    if item.get("library_item_id"):
                        set_library_safety_status(item["library_item_id"], "approved", str(safety_res.get("reason") or ""))

                item["status"] = "editing"
                _current_activity.update({
                    "state": "editing",
                    "platform": item_platform,
                    "step_index": 2,
                    "total_steps": 5,
                    "step_label": (
                        f"Writing {cfg.get('yt_language', 'telugu').title()} Story Script..."
                        if is_yt_source
                        else "Running AI Director FX & Captions..."
                    ),
                    "item_id": item["id"],
                    "filename": _display_name(item),
                })
                _save_queue(queue)

                with Session(engine) as session:
                    learning_ctx = build_learning_context(session)

                target_slot = cfg.get("yt_target_channel", "youtube_2d") if is_yt_source else cfg.get("ig_target_channel", "ig")
                slot_creds = resolve_credentials_path(settings.TOKENS_DIR, target_slot)
                if not slot_creds.is_file():
                    slot_creds = creds_path

                meta_caption = item.get("ig_caption") or ""
                if is_yt_source:
                    edited_video = str(work_dir / f"narrated_{item['id']}.mp4")
                    thumb_out = str(work_dir / f"thumb_{item['id']}.jpg")
                    work_dir.mkdir(parents=True, exist_ok=True)
                    script_res = await generate_narrator_script(
                        video_path=video_path,
                        api_key=settings.GEMINI_API_KEY,
                        language=cfg.get("yt_language", "telugu"),
                        caption_script=cfg.get("yt_caption_script", "native"),
                        tone=cfg.get("yt_tone", "satire"),
                        learning_context=learning_ctx,
                    )
                    _current_activity.update({
                        "step_index": 3,
                        "step_label": "Composing Mood Music, Voice & Hook Cover...",
                    })
                    await render_narrated_video(
                        input_path=video_path,
                        output_path=edited_video,
                        beats=script_res["beats"],
                        api_key=settings.GEMINI_API_KEY,
                        language=cfg.get("yt_language", "telugu"),
                        caption_script=cfg.get("yt_caption_script", "native"),
                        voice_profile=cfg.get("yt_voice_profile", "cute_female"),
                        tone=cfg.get("yt_tone", "satire"),
                        include_captions=True,
                        clean_2d_hook=True,
                        hook_headline=script_res.get("hook_headline", ""),
                        show_progress_bar=True,
                        include_subscribe_cta=bool(cfg.get("subscribe_cta", True)),
                        subscribe_text=str(cfg.get("subscribe_text") or "Subscribe for more")[:36],
                        music_mood=str(script_res.get("music_mood") or "cozy_lofi"),
                        music_bpm=int(script_res.get("music_bpm") or 84),
                        thumbnail_timestamp=float(script_res.get("thumbnail_timestamp") or 1.5),
                        prepend_hook_cover=True,
                        thumbnail_output_path=thumb_out,
                    )
                    edited_thumb = thumb_out if Path(thumb_out).is_file() else item.get("thumbnail_path")
                    narrated_lines = " ".join(
                        str(b.get("narration") or "") for b in (script_res.get("beats") or [])
                    ).strip()
                    yt_lang = cfg.get("yt_language", "telugu")
                    hook_hl = str(script_res.get("hook_headline") or "").strip()
                    series_ctx = str(script_res.get("series_context") or "").strip()
                    meta_caption = (
                        f"[Narration Language: {yt_lang}] "
                        f"{f'Story Theme: {series_ctx}. ' if series_ctx else ''}"
                        f"{f'Banner Hook: {hook_hl}. ' if hook_hl else ''}"
                        f"{f'Story Voiceover: {narrated_lines[:1200]}. ' if narrated_lines else ''}"
                        f"{meta_caption}"
                    ).strip()
                else:
                    edited_video, edited_thumb = await _prepare_edited_assets(item, cfg, learning_ctx, work_dir)

                _current_activity.update({
                    "step_index": 4,
                    "step_label": "Generating Viral Title, Tags & Metadata...",
                })
                meta = await generate_metadata(
                    ig_caption=meta_caption,
                    ig_username=item.get("ig_username") or "",
                    api_key=settings.GEMINI_API_KEY,
                    video_path=edited_video,
                    learning_context=learning_ctx,
                    narration_language=cfg.get("yt_language", "telugu") if is_yt_source else None,
                )

                item["status"] = "uploading"
                item["title"] = meta["ai_title"]
                _current_activity.update({
                    "state": "uploading",
                    "platform": item_platform,
                    "step_index": 5,
                    "total_steps": 5,
                    "step_label": f"Uploading to YouTube ({target_slot})...",
                    "item_id": item["id"],
                    "filename": _display_name(item),
                })
                _save_queue(queue)

                yt_res = await upload_to_youtube(
                    video_path=edited_video,
                    title=meta["ai_title"],
                    description=meta["ai_description"],
                    tags=meta["ai_tags"],
                    privacy="private",
                    category="Entertainment",
                    credentials_path=str(slot_creds),
                    thumbnail_path=edited_thumb,
                    publish_at=item["publish_at_utc"],
                    cancel_event=cancel_ev,
                )
                item["status"] = "uploaded_scheduled"
                item["youtube_url"] = yt_res.get("youtube_url")
                item["uploaded_on_local_date"] = today_str
                item["uploaded_at_local"] = datetime.now(local_tz).strftime("%Y-%m-%d %H:%M")
                item["uploaded_via"] = os.environ.get("INSTA2TUBE_RUNNER_MODE", "app")
                item["error"] = None
                _record_api_units(item_platform, _YT_UPLOAD_UNIT_COST)

                if item.get("library_item_id"):
                    mark_library_item_uploaded(
                        item["library_item_id"],
                        youtube_url=yt_res.get("youtube_url"),
                        channel_id=yt_res.get("channel_id"),
                    )
                return True

            try:
                _current_item_task = asyncio.create_task(_run_item())
                did_upload = await _current_item_task
                if did_upload:
                    processed += 1
                    if force_one:
                        break
            except asyncio.CancelledError:
                cancel_ev.set()
                logger.info("Scheduled auto-edit/upload stopped by user for %s", item.get("id"))
                item["status"] = "failed"
                item["error"] = "Stopped by user"
                if _cancel_requested:
                    break
                raise
            except Exception as exc:
                logger.exception("Scheduled auto-edit/upload failed for %s", item.get("id"))
                item["status"] = "failed"
                item["error"] = str(exc)
            finally:
                _current_item_task = None
                _current_activity.update({
                    "state": "idle",
                    "platform": None,
                    "step_index": 0,
                    "total_steps": 5,
                    "step_label": "",
                    "item_id": None,
                    "filename": None,
                })
                shutil.rmtree(work_dir, ignore_errors=True)
                _save_queue(queue)

        return processed


def prepare_item_for_immediate_upload(library_item_id: str) -> Optional[dict[str, Any]]:
    """Ensure a library item is in schedule_queue.json with status='scheduled' and return its entry."""
    queue = _load_queue()
    existing = next(
        (
            q for q in queue
            if q.get("library_item_id") == library_item_id
            and q.get("status") in {"scheduled", "failed", "blocked_review"}
        ),
        None,
    )
    if existing:
        if existing.get("status") != "scheduled":
            existing["status"] = "scheduled"
            existing["error"] = None
            _save_queue(queue)
        return existing

    cfg = get_scheduler_config()
    added = create_schedule_batch(
        item_ids=[library_item_id],
        per_day=None,
        time_slots=cfg.get("time_slots"),
        auto_ai_metadata=True,
        prioritize=True,
    )
    return added[0] if added else None


def prepare_sched_for_immediate_upload(sched_id: str) -> Optional[dict[str, Any]]:
    """Reset a waiting/failed/blocked scheduled item to 'scheduled' so it can be uploaded now."""
    queue = _load_queue()
    target = next((q for q in queue if q.get("id") == sched_id), None)
    if not target or target.get("status") == "uploaded_scheduled":
        return None
    if target.get("status") != "scheduled":
        target["status"] = "scheduled"
        target["error"] = None
        _save_queue(queue)
    return target


async def scheduler_background_loop() -> None:
    """Periodic background loop checking Auto-Pilot & due scheduled YouTube uploads every 60s."""
    recover_interrupted_items()
    await asyncio.sleep(5)
    while True:
        try:
            await process_due_scheduled_uploads()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Scheduler loop error: %s", exc)
        await asyncio.sleep(60)

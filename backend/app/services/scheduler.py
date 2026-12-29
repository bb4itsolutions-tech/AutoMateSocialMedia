"""Automated Instagram-to-YouTube Scheduler & Auto-Pilot Engine:
- Auto-queues unuploaded local library videos into 5/day future YouTube publishAt slots
  between 5:00 AM and 9:00 PM local time.
- Plans Next-Day by default (`schedule_for_tomorrow=True`): today's uploads populate
  tomorrow's full morning-to-night schedule on YouTube so opening the laptop late
  (e.g. 11 AM–12 PM or evening) never misses morning slots or wastes daily quota.
- Runs full AI editing (AI Director FX + Pro Captions + Subscribe CTA + AI Thumbnail + Metadata)
  in a temporary workspace before uploading, keeping data/library/ originals untouched.
- Enforces a daily YouTube API quota guard while laptop is on; YouTube's servers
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
from app.services.ig_techniques.motion_plan import PREVIEW_STYLES as MOTION_STYLES
from app.services.ig_techniques.edit_history import recipe, remember
from app.services.learning_memory import build_learning_context, record_editing_choice, record_job_edit_recipe
from app.services.local_library import (
    _meta_path,
    delete_library_item,
    extract_part_number,
    find_manual_uploaded_job,
    get_library_item,
    list_library_items,
    locked_previews_dir,
    mark_library_item_uploaded,
    set_library_safety_status,
    set_library_selected_edit,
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

# 5 evenly spaced peak YouTube Shorts hours inside the 5:00 AM - 9:00 PM window
DEFAULT_TIME_SLOTS = ["06:00", "09:30", "13:00", "17:00", "20:30"]
_OVERFLOW_TIME_SLOTS = (
    "05:15", "07:45", "11:15", "14:45", "15:45",
    "18:30", "19:30", "21:00",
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
    sf = _schedule_file()
    payload = json.dumps(items, indent=2)
    tmp = sf.with_suffix(".json.tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, sf)
    except Exception:
        sf.write_text(payload, encoding="utf-8")


def _update_queue_item(sched_id: str, updates: dict[str, Any]) -> bool:
    """Reload latest queue from disk, update a single schedule entry, and save cleanly."""
    queue = _load_queue()
    for q in queue:
        if q.get("id") == sched_id:
            q.update(updates)
            _save_queue(queue)
            return True
    return False


def _remove_queue_item(sched_id: str) -> bool:
    """Reload latest queue from disk, remove a single schedule entry, and save cleanly."""
    queue = _load_queue()
    kept = [q for q in queue if q.get("id") != sched_id]
    if len(kept) == len(queue):
        return False
    _save_queue(kept)
    return True


def _clean_time_slots(raw_slots: Any) -> list[str]:
    """Return validated HH:MM time slots (fallback to DEFAULT_TIME_SLOTS)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    if isinstance(raw_slots, list):
        for s in raw_slots:
            txt = str(s or "").strip()
            if ":" not in txt:
                continue
            try:
                hh_str, mm_str = txt.split(":", 1)
                hh, mm = int(hh_str), int(mm_str)
                if 0 <= hh <= 23 and 0 <= mm <= 59:
                    norm = f"{hh:02d}:{mm:02d}"
                    if norm not in seen:
                        cleaned.append(norm)
                        seen.add(norm)
            except ValueError:
                continue
    return cleaned or list(DEFAULT_TIME_SLOTS)


def get_scheduler_config() -> dict[str, Any]:
    default = {
        "autopilot_enabled": False,
        "ig_autopilot_enabled": False,
        "yt_autopilot_enabled": False,
        "per_day": 5,
        "ig_per_day": 5,
        "yt_per_day": 5,
        "yt_api_daily_units": 10000,
        "schedule_for_tomorrow": True,
        "preupload_extra_on_quota": False,
        "time_slots": list(DEFAULT_TIME_SLOTS),
        "vibe": "auto",
        "caption_mode": "romanized",
        "caption_style": "auto",
        "enable_ai_fx": True,
        "enable_captions": False,
        "subscribe_cta": True,
        "subscribe_text": "Subscribe for more",
        "enable_safety_filter": True,
        "safety_strictness": "balanced",
        "ig_target_channel": "ig",
        "ig_mirror_flip": False,
        "ig_edit_style": "edit_engine",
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
    default["schedule_for_tomorrow"] = bool(default.get("schedule_for_tomorrow", True))
    default["preupload_extra_on_quota"] = bool(default.get("preupload_extra_on_quota", False))
    default["time_slots"] = _clean_time_slots(default.get("time_slots"))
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
    cfg["schedule_for_tomorrow"] = bool(cfg.get("schedule_for_tomorrow", True))
    cfg["preupload_extra_on_quota"] = bool(cfg.get("preupload_extra_on_quota", False))
    cfg["time_slots"] = _clean_time_slots(cfg.get("time_slots"))
    _config_file().write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    if any(
        k in updates and updates[k] is not None
        for k in ("per_day", "ig_per_day", "yt_per_day", "time_slots", "schedule_for_tomorrow")
    ):
        recalculate_pending_schedule_slots()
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
        if q.get("library_item_id"):
            lib = get_library_item(q["library_item_id"])
            if lib:
                if not q.get("ig_caption") and lib.get("ig_caption"):
                    q["ig_caption"] = lib["ig_caption"]
                if lib.get("selected_edit"):
                    q["selected_edit"] = lib["selected_edit"]
                else:
                    q.pop("selected_edit", None)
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
    """Remove stale/duplicate non-uploaded schedule entries (missing files, already-uploaded,
    stale blocked entries already approved, or duplicate waiting copies for the same video).
    """
    queue = _load_queue()
    if not queue:
        return 0
    active_sched_id = _current_activity.get("item_id") if _scheduler_lock.locked() else None
    uploaded_lib_ids = {
        str(q["library_item_id"])
        for q in queue
        if q.get("status") == "uploaded_scheduled" and q.get("library_item_id")
    }
    seen_waiting_lib_ids: set[str] = set()
    seen_blocked_lib_ids: set[str] = set()
    kept: list[dict[str, Any]] = []
    pruned = 0

    for q in sorted(queue, key=lambda x: (0 if x.get("status") == "uploaded_scheduled" else 1, x.get("publish_at_local", "9999"))):
        st = q.get("status")
        if st == "uploaded_scheduled" or (active_sched_id and q.get("id") == active_sched_id):
            kept.append(q)
            continue
        vp_str = q.get("video_path")
        lib_id = str(q.get("library_item_id") or "")
        file_missing = not vp_str or not Path(vp_str).is_file()
        meta_missing = bool(lib_id) and not _meta_path(lib_id).is_file()
        if file_missing or meta_missing:
            if lib_id and file_missing:
                delete_library_item(lib_id)
            pruned += 1
            continue

        lib_item = get_library_item(lib_id) if lib_id else None
        if lib_id and (lib_id in uploaded_lib_ids or (lib_item and lib_item.get("uploaded_to_youtube"))):
            pruned += 1
            continue

        if st == "blocked_review":
            if lib_item and lib_item.get("safety_status") == "approved":
                pruned += 1
                continue
            if lib_id and lib_id in seen_blocked_lib_ids:
                pruned += 1
                continue
            if lib_id:
                seen_blocked_lib_ids.add(lib_id)
            kept.append(q)
            continue

        if st == "scheduled":
            if lib_item and lib_item.get("safety_status") == "blocked":
                pruned += 1
                continue
            if lib_id and lib_id in seen_waiting_lib_ids:
                pruned += 1
                continue
            if lib_id:
                seen_waiting_lib_ids.add(lib_id)
            kept.append(q)
            continue

        kept.append(q)

    if pruned:
        kept.sort(key=lambda x: x.get("publish_at_local", "9999"))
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
            plat = q.get("platform")
            _save_queue(queue)
            recalculate_pending_schedule_slots(plat)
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
        target["pinned_slot"] = True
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
            if q.pop("pinned_slot", None) is not None:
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


def _scheduled_on_youtube_for_date(
    queue: list[dict[str, Any]],
    local_date_str: str,
    platform_filter: Optional[str] = None,
) -> int:
    """Count videos already uploaded to YouTube (`uploaded_scheduled`) to publish on `local_date_str`."""
    count = 0
    for q in queue:
        if q.get("status") != "uploaded_scheduled":
            continue
        if platform_filter and (q.get("platform") or "instagram") != platform_filter:
            continue
        if (q.get("publish_at_local") or "").startswith(local_date_str):
            count += 1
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

    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    now_local = datetime.now(local_tz)
    today_str = now_local.strftime("%Y-%m-%d")
    tomorrow_str = (now_local + timedelta(days=1)).strftime("%Y-%m-%d")

    api_limit = int(cfg.get("yt_api_daily_units", 10000))
    ig_units_used = _get_api_units_used(queue, "instagram")
    yt_units_used = _get_api_units_used(queue, "youtube")
    ig_units_left = max(0, api_limit - ig_units_used)
    yt_units_left = max(0, api_limit - yt_units_used)

    return {
        "config": cfg,
        "youtube_connected": creds_ok,
        "today_date": today_str,
        "tomorrow_date": tomorrow_str,
        "uploads_today": _uploads_today_count(queue),
        "ig_uploads_today": _uploads_today_count(queue, platform_filter="instagram"),
        "yt_uploads_today": _uploads_today_count(queue, platform_filter="youtube"),
        "ig_today_scheduled": _scheduled_on_youtube_for_date(queue, today_str, "instagram"),
        "yt_today_scheduled": _scheduled_on_youtube_for_date(queue, today_str, "youtube"),
        "ig_tomorrow_scheduled": _scheduled_on_youtube_for_date(queue, tomorrow_str, "instagram"),
        "yt_tomorrow_scheduled": _scheduled_on_youtube_for_date(queue, tomorrow_str, "youtube"),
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


def _default_schedule_base_day(
    cfg: dict[str, Any],
    now_local: datetime,
    uploads_today: int,
    daily_limit: int,
) -> datetime:
    """Earliest local date eligible for assigning waiting schedule slots.

    - Next-Day mode (`schedule_for_tomorrow=True`, default): always starts on Tomorrow
      (`today + 1 day`) so opening the laptop late never misses morning slots.
    - Same-Day mode (`schedule_for_tomorrow=False`): starts on Today until today's upload
      limit is met, then moves to Tomorrow.
    """
    today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if bool(cfg.get("schedule_for_tomorrow", True)) or uploads_today >= daily_limit:
        return today_start + timedelta(days=1)
    return today_start


def _next_available_slot(
    taken_local_slots: set[str],
    base_day: datetime,
    now_local: datetime,
    slots: list[str],
    daily_limit: int,
) -> datetime:
    day_offset = 0
    valid_slots = _clean_time_slots(slots)
    step_slots = [f"{m // 60:02d}:{m % 60:02d}" for m in range(5 * 60, 21 * 60 + 1, 20)]
    while day_offset < 180:
        day_dt = base_day + timedelta(days=day_offset)
        day_str = day_dt.strftime("%Y-%m-%d")
        used_on_day = sum(1 for s in taken_local_slots if s.startswith(day_str))
        if used_on_day < daily_limit:
            candidate_times = list(valid_slots)
            if daily_limit > len(valid_slots):
                seen = set(candidate_times)
                for extra in (*_OVERFLOW_TIME_SLOTS, *step_slots):
                    if extra not in seen:
                        candidate_times.append(extra)
                        seen.add(extra)
            parsed_candidates: list[datetime] = []
            for slot_str in candidate_times:
                try:
                    hh, mm = (int(x) for x in slot_str.split(":", 1))
                    if not (0 <= hh <= 23 and 0 <= mm <= 59):
                        continue
                except ValueError:
                    continue
                parsed_candidates.append(day_dt.replace(hour=hh, minute=mm, second=0, microsecond=0))
            parsed_candidates.sort()
            for cand in parsed_candidates:
                cand_key = cand.strftime("%Y-%m-%d %H:%M")
                if cand > now_local + timedelta(minutes=10) and cand_key not in taken_local_slots:
                    return cand
        day_offset += 1
    return now_local + timedelta(hours=1)


def recalculate_pending_schedule_slots(platform_filter: Optional[str] = None) -> int:
    """Re-assign upcoming time slots for waiting 'scheduled' items in exact queue order.

    - In Next-Day mode (`schedule_for_tomorrow=True`), always plans starting from Tomorrow
      (`today + 1 day`) across the 5 AM–9 PM daily slots so opening the laptop late never
      misses morning uploads.
    - Packs every day up to that platform's daily_limit (counting already-uploaded future slots).
    - Preserves manually pinned future slots (`pinned_slot=True`) until they expire.
    """
    cfg = get_scheduler_config()
    slots = _clean_time_slots(cfg.get("time_slots"))
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    now_local = datetime.now(local_tz)
    now_utc = datetime.now(timezone.utc)

    queue = _load_queue()
    kept: list[dict[str, Any]] = []
    pending_by_plat: dict[str, list[dict[str, Any]]] = {"instagram": [], "youtube": []}

    for q in queue:
        plat = q.get("platform") or "instagram"
        if q.get("status") == "scheduled" and (platform_filter is None or plat == platform_filter):
            if q.get("pinned_slot"):
                try:
                    pub_dt = datetime.fromisoformat(str(q.get("publish_at_utc", "")).replace("Z", "+00:00"))
                except Exception:
                    pub_dt = now_utc
                if pub_dt > now_utc + timedelta(minutes=5):
                    kept.append(q)
                    continue
                q.pop("pinned_slot", None)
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
        plat_base_day = _default_schedule_base_day(cfg, now_local, uploads_today, daily_limit)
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
    """Self-heal waiting slots when local files/duplicates are pruned, slots expire,
    items sit on Today in Next-Day mode, or future days have gaps."""
    pruned = prune_missing_local_items()
    cfg = get_scheduler_config()
    queue = _load_queue()
    if not queue:
        return pruned
    slots = _clean_time_slots(cfg.get("time_slots"))
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    now_local = datetime.now(local_tz)
    now_utc = datetime.now(timezone.utc)
    today_str = now_local.strftime("%Y-%m-%d")

    rebalanced = 0
    platforms = [platform_filter] if platform_filter else ["instagram", "youtube"]
    for plat in platforms:
        daily_limit = _get_platform_daily_limit(cfg, plat)
        uploads_today = _uploads_today_count(queue, platform_filter=plat)
        earliest_base_day = _default_schedule_base_day(cfg, now_local, uploads_today, daily_limit)
        earliest_base_str = earliest_base_day.strftime("%Y-%m-%d")

        plat_waiting = [
            q for q in queue
            if (q.get("platform") or "instagram") == plat and q.get("status") == "scheduled"
        ]
        if not plat_waiting:
            continue

        needs_fix = pruned > 0
        # 1. Expired slot, or unpinned waiting item placed before earliest allowed base day (e.g. Today in Next-Day mode)
        if not needs_fix:
            for q in plat_waiting:
                day_part = (q.get("publish_at_local") or "").split(" ")[0]
                if not q.get("pinned_slot") and day_part < earliest_base_str:
                    needs_fix = True
                    break
                try:
                    pub_dt = datetime.fromisoformat(str(q.get("publish_at_utc", "")).replace("Z", "+00:00"))
                except Exception:
                    pub_dt = now_utc
                if pub_dt <= now_utc + timedelta(minutes=5):
                    needs_fix = True
                    break

        # 2. Any day from earliest_base_day up to the last waiting day has fewer active items than daily_limit
        if not needs_fix:
            active_by_day: dict[str, int] = {}
            taken_slots: set[str] = set()
            unpinned_waiting_days: list[str] = []
            for q in queue:
                if (q.get("platform") or "instagram") != plat:
                    continue
                if q.get("status") not in {"scheduled", "editing", "uploading", "uploaded_scheduled"}:
                    continue
                pub_local = q.get("publish_at_local") or ""
                d_str = pub_local.split(" ")[0]
                if not d_str or d_str < earliest_base_str:
                    continue
                taken_slots.add(pub_local)
                active_by_day[d_str] = active_by_day.get(d_str, 0) + 1
                if q.get("status") == "scheduled" and not q.get("pinned_slot"):
                    unpinned_waiting_days.append(d_str)

            if unpinned_waiting_days:
                last_waiting_dt = datetime.strptime(max(unpinned_waiting_days), "%Y-%m-%d").replace(tzinfo=local_tz)
                check_dt = earliest_base_day
                while check_dt < last_waiting_dt:
                    d_str = check_dt.strftime("%Y-%m-%d")
                    if active_by_day.get(d_str, 0) < daily_limit:
                        if d_str == today_str:
                            # In same-day mode, only treat Today as a gap if a future slot still exists today.
                            cand = _next_available_slot(taken_slots, check_dt, now_local, slots, daily_limit)
                            if cand.strftime("%Y-%m-%d") == today_str:
                                needs_fix = True
                                break
                        else:
                            needs_fix = True
                            break
                    check_dt += timedelta(days=1)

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
    slots = _clean_time_slots(time_slots or cfg.get("time_slots"))
    explicit_limit = _clamp_per_day(per_day) if per_day is not None else None

    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    now_local = datetime.now(local_tz)
    explicit_base_day = (
        datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=local_tz)
        if start_date
        else None
    )

    queue = _load_queue()
    added: list[dict[str, Any]] = []

    if prioritize and item_ids:
        sel_set = set(item_ids)
        deferred_by_plat: dict[str, list[dict[str, Any]]] = {"instagram": [], "youtube": []}
        kept_queue: list[dict[str, Any]] = []
        for q in queue:
            if q.get("library_item_id") in sel_set and q.get("status") in {"scheduled", "failed", "blocked_review"}:
                continue
            if q.get("status") == "scheduled" and not q.get("pinned_slot"):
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
        uploads_today = _uploads_today_count(queue, platform_filter=plat)
        plat_base_day = (
            explicit_base_day
            if explicit_base_day is not None
            else _default_schedule_base_day(cfg, now_local, uploads_today, plat_limit)
        )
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
        if lib_item.get("selected_edit"):
            entry["selected_edit"] = lib_item["selected_edit"]
        queue.append(entry)
        already_queued_ids.add(item_id)
        added.append(entry)

    if prioritize:
        for plat, items_list in deferred_by_plat.items():
            plat_limit = explicit_limit if explicit_limit is not None else _get_platform_daily_limit(cfg, plat)
            uploads_today = _uploads_today_count(queue, platform_filter=plat)
            plat_base_day = (
                explicit_base_day
                if explicit_base_day is not None
                else _default_schedule_base_day(cfg, now_local, uploads_today, plat_limit)
            )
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


_WEAK_PASSIVE_HOOKS = {
    "golden hour glow",
    "golden hour walk",
    "quiet aesthetic vibe",
    "pure aesthetic vibe",
    "after hours mood",
    "pure energy & vibe",
    "effortless grace",
    "watch till the end",
    "main character energy",
    "cozy aesthetic mood",
}


def _derive_ig_hook_text(
    item: dict[str, Any],
    mood: str = "",
    activity: str = "",
    visual_signals: Optional[dict[str, Any]] = None,
) -> str:
    """Derive a specific, open-loop curiosity top-banner hook grounded in the video's measured actions."""
    raw_hook = (
        str(item.get("ai_hook_text") or "").strip()
        or str(item.get("ai_title") or "").strip()
        or (str(item.get("ig_caption") or "").strip().splitlines()[0] if item.get("ig_caption") else "")
    )
    clean_hook = re.sub(r"#\S+|@\S+", "", raw_hook).strip(" |-–—:.,")
    if re.match(r"^(?:video|reel|post|instagram\s+reel)\s+by\b", clean_hook, re.IGNORECASE):
        clean_hook = ""
    norm_low = re.sub(r"[^\w\s]", "", clean_hook).strip().lower()
    if clean_hook and norm_low not in _WEAK_PASSIVE_HOOKS and len(norm_low) >= 6 and not re.search(r"[\u0900-\u0D7F]", clean_hook):
        return clean_hook[:34].strip()

    sig = dict(visual_signals or {})
    if not sig and item.get("video_path"):
        vp = Path(str(item["video_path"]))
        if vp.is_file() and vp.stat().st_size > 2048:
            try:
                from app.services.edit_engine.auto import analyze_clip

                sig = dict(analyze_clip(str(vp)).get("visual_signals") or {})
            except Exception:
                sig = {}

    eff_act = str(sig.get("primary_action") or activity or "").lower()
    eff_mood = str(sig.get("mood") or mood or "warm").lower()
    outfit_col = str(sig.get("outfit_color") or "").strip()
    smile_at = sig.get("smile_at")
    turn_at = sig.get("turn_at")
    shots = int(sig.get("shots") or 1)

    options: list[str] = []
    if isinstance(smile_at, (int, float)) and float(smile_at) >= 2.2:
        sec_i = int(round(float(smile_at)))
        options.append(f"Wait for that smile at 0:{sec_i:02d} ✨")
        options.append("Watch her expression change 👀")
        options.append("That sudden smile said it all 🌸")
    if outfit_col and outfit_col not in {"neutral", "classic"}:
        col_t = outfit_col.title()
        if "turn" in eff_act:
            options.append(f"Wait for the turn in {col_t} ✨")
        options.append(f"That {col_t} look hit different 🦋")
    if shots >= 3:
        options.append("Don't blink on the 2nd cut 👀")
        options.append("Which cut won — 1, 2 or 3? ✨")
        options.append("Wait for the beat transition 🎶")
    if "dance" in eff_act or eff_mood == "fast":
        options.append("Every move locked to the beat 🎶")
        options.append("Wait for the rhythm switch ✨")
    elif "turn" in eff_act or (isinstance(turn_at, (int, float)) and float(turn_at) >= 1.5):
        options.append("Wait for that effortless turn ✨")
        options.append("Watch how smooth this turn is 🦋")
    elif "walk" in eff_act:
        options.append("Wait until she looks back 👀")
        options.append("This slow-mo walk hit different ✨")

    if not options:
        by_mood_pool = {
            "warm": ["Wait for the best frame here ✨", "Watch how the light catches this 🌸", "Did you catch that subtle smile? 👀"],
            "cool": ["Wait for the calmest moment 🦋", "This quiet frame hit different ✨"],
            "dark": ["Wait for the after-hours glow ✨", "Watch the shadow transition 👀"],
            "fast": ["Don't blink on the beat drop 🎶", "Wait for the fastest cut ✨"],
        }
        options = by_mood_pool.get(eff_mood, ["Wait for the best moment ✨", "Watch until the final frame 👀"])

    seed_key = str(item.get("id") or item.get("filename") or "reel")
    pick_i = sum(ord(c) for c in seed_key) % len(options)
    return options[pick_i][:34]


async def _prepare_edited_assets(
    item: dict[str, Any],
    cfg: dict[str, Any],
    learning_ctx: str,
    work_dir: Path,
    is_preview: bool = False,
) -> tuple[str, Optional[str], dict[str, Any]]:
    """Run IG-only AI Director FX (with video-adaptive IG signature techniques & locked user edits) + Thumbnail."""
    fresh_item = get_library_item(str(item.get("id") or "")) if item.get("id") else None
    if fresh_item:
        item = {**item, "selected_edit": fresh_item.get("selected_edit")}
    src_video = str(item["video_path"])
    work_dir.mkdir(parents=True, exist_ok=True)
    edited_video = str(work_dir / f"edited_{item['id']}.mp4")
    thumb_out = str(work_dir / f"thumb_{item['id']}.jpg")

    duration = _probe_duration(src_video)
    vibe: VibeType = cfg.get("vibe", "auto")
    cap_mode: CaptionMode = cfg.get("caption_mode", "romanized")
    cap_style: CaptionStyle = cfg.get("caption_style", "auto")
    ig_edit_style = str(cfg.get("ig_edit_style") or "edit_engine")
    if (ig_edit_style in {"edit_engine", "smart_engine", "kinetic_text", "auto_director"} and item.get("source") in {"youtube", "local_folder", "local_upload"}
            and not (is_preview and cfg.get("explicit_preview_style"))):
        ig_edit_style = "auto"

    # Honor user-selected edit from Library ("3 edits" or "Preview") unless explicitly previewing a different style
    sel = item.get("selected_edit")
    if (
        isinstance(sel, dict)
        and sel.get("style")
        and not cfg.get("_ignore_selected_edit")
        and not (is_preview and cfg.get("explicit_preview_style"))
    ):
        from app.services.edit_engine import ARCHETYPE_TITLES
        from app.services.ig_techniques.creative_cuts import CUTS, creative_plan
        from app.services.ig_techniques.motion_plan import analyze_motion
        from app.services.fx_renderer import _render_fx_sync

        sel_style = str(sel["style"])
        sel_title = str(sel.get("cut_title") or sel_style.replace("_", " ").title())
        sel_summary = str(sel.get("cut_summary") or sel.get("reason") or "")
        locked_mp4 = Path(str(sel.get("locked_video_path") or ""))
        src_stat = Path(src_video).stat()
        want_mirror = bool(cfg.get("ig_mirror_flip", False))
        want_cta = bool(cfg.get("subscribe_cta", True))
        want_cta_txt = str(cfg.get("subscribe_text") or "Subscribe for more")[:36]
        hook_txt = str(sel.get("hook_text") or _derive_ig_hook_text(item))

        can_reuse_locked = (
            locked_mp4.is_file()
            and locked_mp4.stat().st_size > 0
            and sel.get("source_mtime_ns") == src_stat.st_mtime_ns
            and sel.get("source_size") == src_stat.st_size
            and bool(sel.get("mirror_horizontal", False)) == want_mirror
            and (is_preview or bool(sel.get("subscribe_cta", True)) == want_cta)
        )
        if can_reuse_locked:
            shutil.copy2(str(locked_mp4), edited_video)
        else:
            if sel_style in {*ARCHETYPE_TITLES.keys(), "edit_engine", "smart_engine", "kinetic_text"}:
                from app.services.edit_engine_runner import render_with_engine

                is_kin = sel_style == "kinetic_text"
                await render_with_engine(
                    src_video,
                    edited_video,
                    style="kinetic_text" if is_kin else "edit_engine",
                    use_speech=None if cfg.get("enable_captions", False) else False,
                    remember=not is_preview,
                    mirror_horizontal=want_mirror,
                    hook_text="" if is_kin else hook_txt,
                    render_hook_banner=bool(hook_txt) and not is_kin,
                    subscribe_cta=want_cta,
                    subscribe_text=want_cta_txt,
                    archetype_override=sel_style if sel_style in ARCHETYPE_TITLES else None,
                )
            elif sel_style in CUTS:
                analysis_c = await asyncio.to_thread(analyze_motion, src_video)
                plan_c = creative_plan(analysis_c, sel_style)
                plan_c["mirror_horizontal"] = want_mirror
                plan_c["subscribe_cta"] = want_cta
                plan_c["subscribe_text"] = want_cta_txt
                plan_c["hook_text"] = hook_txt
                plan_c["render_hook_banner"] = bool(hook_txt)
                await asyncio.to_thread(_render_fx_sync, src_video, edited_video, plan_c)
            else:
                sub_cfg = {**cfg, "ig_edit_style": sel_style, "_ignore_selected_edit": True}
                sub_vid, sub_thumb, sub_meta = await _prepare_edited_assets(
                    item, sub_cfg, learning_ctx, work_dir, is_preview=is_preview
                )
                return sub_vid, sub_thumb, {**sub_meta, "selected_for_schedule": True, "cut_title": sel_title}

            # Refresh the locked cache with the up-to-date render
            if Path(edited_video).is_file() and Path(edited_video).stat().st_size > 0:
                try:
                    dest_locked = locked_previews_dir() / f"locked_{item['id']}.mp4"
                    shutil.copy2(edited_video, str(dest_locked))
                except Exception:
                    pass

        if not Path(edited_video).is_file() or not Path(edited_video).stat().st_size:
            raise RuntimeError("Selected edit could not be prepared. Upload stopped.")

        if not is_preview:
            record_job_edit_recipe(
                job_id=f"sched_{item['id']}",
                vibe="cinematic",
                color_grade="source_original",
                effects=[f"selected:{sel_style}"],
                caption_style=str(cfg.get("caption_style") or "auto"),
                caption_mode=cap_mode,
                hook_text=hook_txt,
            )

        locked_meta = {
            "technique": sel_style,
            "applied_style": sel_style,
            "cut_title": sel_title,
            "cut_summary": sel_summary,
            "lab_applied": sel.get("lab_applied"),
            "selected_for_schedule": True,
            "palette": None,
            "badge_text": "",
            "adds_duration_sec": 0.0,
            "beat_times": sel.get("beat_times") or [],
            "scenes": sel.get("scenes") or [],
            "reason": f"Selected for Schedule: {sel_title}" + (f" · {sel_summary}" if sel_summary else ""),
        }
        if is_preview:
            return edited_video, None, locked_meta

        final_thumb = item.get("thumbnail_path")
        try:
            await generate_ai_thumbnail(
                video_path=src_video,
                output_path=thumb_out,
                hook_text=hook_txt or "WATCH THIS",
                timestamp_sec=min(1.5, duration / 2),
            )
            if Path(thumb_out).is_file():
                final_thumb = thumb_out
        except Exception as exc:
            logger.warning("Auto-scheduler thumbnail skipped for %s: %s", item.get("id"), exc)
        return edited_video, final_thumb, locked_meta

    from app.services.edit_engine import ARCHETYPE_TITLES as _EE_ARCHETYPES
    if ig_edit_style in {"edit_engine", "smart_engine", "kinetic_text", *_EE_ARCHETYPES.keys()} and cfg.get("enable_ai_fx", True):
        from app.services.edit_engine_runner import render_with_engine

        hook_txt = _derive_ig_hook_text(item)
        is_kinetic = ig_edit_style == "kinetic_text"
        speech_pref = None if cfg.get("enable_captions", False) else False
        ee_res = await render_with_engine(
            src_video,
            edited_video,
            style=ig_edit_style,
            use_speech=speech_pref,
            remember=not is_preview,
            mirror_horizontal=bool(cfg.get("ig_mirror_flip", False)),
            hook_text="" if is_kinetic else hook_txt,
            render_hook_banner=bool(hook_txt) and not is_kinetic,
            subscribe_cta=bool(cfg.get("subscribe_cta", True)),
            subscribe_text=str(cfg.get("subscribe_text") or "Subscribe for more")[:36],
            archetype_override=ig_edit_style if ig_edit_style in _EE_ARCHETYPES else None,
        )
        if not Path(edited_video).is_file() or not Path(edited_video).stat().st_size:
            raise RuntimeError("No edited video was produced. Upload stopped.")
        applied_engine_style = str(ee_res.get("applied_style") or ig_edit_style)
        report = ee_res.get("report") or {}
        plan = ee_res.get("plan") or {}
        picked = report.get("picked") or []
        cut_title = str(report.get("cut_title") or str(report.get("archetype") or "").replace("_", " ").title())
        cut_summary = str(report.get("cut_summary") or "")
        lab_applied = str(report.get("lab_applied") or "")
        prefix = f"{lab_applied} · " if lab_applied else ""
        arch_part = f"{cut_title} · " if cut_title else ""
        reason = f"{prefix}{arch_part}{str(report.get('mood', 'warm')).capitalize()} · {report.get('shots', 1)} shots · " + (cut_summary or (", ".join(picked[:4]) if picked else "clean flow"))
        if is_kinetic and applied_engine_style != "kinetic_text":
            reason = "Music-only fallback -> " + reason
        if not is_preview:
            fx_names = sorted({e.get("type") for e in (plan.get("events") or []) if e.get("type")})
            if lab_applied:
                fx_names.append(f"lab:{lab_applied}")
            record_job_edit_recipe(
                job_id=f"sched_{item['id']}",
                vibe="cinematic",
                color_grade=str(report.get("mood", "warm")),
                effects=fx_names or [applied_engine_style],
                caption_style=str(cfg.get("caption_style") or "auto"),
                caption_mode=cap_mode,
                hook_text=hook_txt,
            )
        preview_scenes: list[dict[str, Any]] = []
        skip_cue_types = {"push", "pull", "punch", "caption"}
        for ev_item in sorted(
            (plan.get("events") or []),
            key=lambda x: float(x.get("start", x.get("at", 0.0))),
        ):
            ev_type = str(ev_item.get("type") or "")
            if not ev_type or ev_type in skip_cue_types:
                continue
            if ev_type == "transition":
                at_t = float(ev_item.get("at", 0.0))
                st_name = str(ev_item.get("style") or "cut").replace("_", " ").title()
                preview_scenes.append({
                    "start": round(max(0.0, at_t - 0.2), 2),
                    "end": round(at_t + 0.2, 2),
                    "accent_at": round(at_t, 2),
                    "effect": "transition",
                    "name": f"{st_name} Cut",
                    "cue": "transition",
                })
            else:
                s_t = float(ev_item.get("start", 0.0))
                e_t = float(ev_item.get("end", s_t + 1.2))
                disp = str(ev_item.get("id") if ev_type == "plugin" else ev_type).replace("_", " ").title()
                preview_scenes.append({
                    "start": round(s_t, 2),
                    "end": round(e_t, 2),
                    "accent_at": round(min(e_t, s_t + 0.35), 2),
                    "effect": ev_type,
                    "name": disp,
                    "cue": ev_type,
                })
        edit_meta = {
            "technique": applied_engine_style,
            "cut_title": cut_title,
            "cut_summary": cut_summary,
            "lab_applied": lab_applied or None,
            "palette": None,
            "badge_text": "",
            "adds_duration_sec": 0.0,
            "beat_times": [round(float(b), 2) for b in (plan.get("beats") or [])[:24]],
            "scenes": preview_scenes,
            "reason": reason,
        }
        if is_preview:
            edit_meta["applied_style"] = applied_engine_style
            return edited_video, None, edit_meta
        final_thumb = item.get("thumbnail_path")
        try:
            await generate_ai_thumbnail(
                video_path=src_video,
                output_path=thumb_out,
                hook_text=hook_txt or "WATCH THIS",
                timestamp_sec=min(1.5, duration / 2),
            )
            if Path(thumb_out).is_file():
                final_thumb = thumb_out
        except Exception as exc:
            logger.warning("Auto-scheduler thumbnail skipped for %s: %s", item.get("id"), exc)
        return edited_video, final_thumb, edit_meta

    # Connect promoted AI Lab Studio rules (`boost_effects`, `drop_effects`, `preferred_vibe`) when active
    lab_enabled_effects: Optional[list[str]] = None
    effective_learning_ctx = ""
    try:
        from app.services.lab_studio import get_active_autopilot_lab_rules
        from app.services.learning_memory import _ALL_FX

        lab_rules = get_active_autopilot_lab_rules()
        if lab_rules:
            drops = set(lab_rules.get("drop_effects") or [])
            boosts = [str(x) for x in (lab_rules.get("boost_effects") or []) if x]
            if drops:
                lab_enabled_effects = [fx for fx in _ALL_FX if fx not in drops]
            pref_vibe = str(lab_rules.get("preferred_vibe") or "auto")
            if pref_vibe != "auto" and vibe == "auto":
                vibe = pref_vibe  # type: ignore[assignment]
            if boosts:
                effective_learning_ctx = "Promoted Lab Studio priority effects: " + ", ".join(boosts)
    except Exception:
        pass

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
        edl = await generate_edit_plan(
            video_path=src_video,
            ig_caption=item.get("ig_caption") or "",
            api_key=settings.GEMINI_API_KEY,
            vibe=vibe,
            enabled_effects=lab_enabled_effects,
            learning_context=effective_learning_ctx,
            ig_edit_style=ig_edit_style,
            is_preview=is_preview,
        )
        edl["subscribe_cta"] = bool(cfg.get("subscribe_cta", True))
        edl["subscribe_text"] = str(cfg.get("subscribe_text") or "Subscribe for more")[:36]
    edl["preserve_timeline"] = True

    if edl.get("motion_design"):
        edl["motion_design"]["refrain"] = str(cfg.get("motion_refrain") or "").strip().upper()[:10]
        edl["suppress_hook_banner"] = False
        if not str(edl.get("hook_text") or "").strip():
            act = str(((edl.get("motion_design") or {}).get("analysis") or {}).get("activity", {}).get("primary") or "")
            mood = str(((edl.get("motion_design") or {}).get("analysis") or {}).get("music", {}).get("mood") or "")
            edl["hook_text"] = _derive_ig_hook_text(item, mood=mood, activity=act)

    if cfg.get("enable_captions", False) and not edl.get("motion_design"):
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
    hook_txt = str(edl.get("hook_text") or "").strip()
    edl["render_hook_banner"] = (
        bool(hook_txt) and hook_txt.lower() not in {"effortless grace", "watch till the end"}
        and not edl.get("suppress_hook_banner") and ig_edit_style != "clean_minimal"
        and len(hook_txt) <= 36 and not edl.get("captions")
    )

    ig_tech = str(edl.get("ig_technique") or "clean_cinematic")
    ig_pal = (edl.get("ig_palette") or {}).get("id") if isinstance(edl.get("ig_palette"), dict) else None
    ig_reason = str(edl.get("ig_technique_reason") or "")
    adds_sec = float(edl.get("adds_duration_sec") or 0.0)
    logger.info(
        "IG edit plan for %s: technique=%s palette=%s (+%.1fs) — %s",
        item.get("id"),
        ig_tech,
        ig_pal,
        adds_sec,
        ig_reason,
    )

    # A failed render must never silently publish the raw Reel.
    await render_ai_effects(input_path=src_video, output_path=edited_video, edl=edl)
    if not Path(edited_video).is_file() or not Path(edited_video).stat().st_size:
        raise RuntimeError("No edited video was produced. Upload stopped.")

    if not is_preview:
        from app.services.ig_techniques import record_ig_technique

        record_ig_technique(
            technique_id=ig_tech,
            palette_id=ig_pal,
            job_id=f"sched_{item['id']}",
            title_badge=str(edl.get("ig_badge_text") or ""),
        )

        fx_names = [s.get("effect") for s in (edl.get("segments") or []) if s.get("effect")]
        design = edl.get("motion_design") or {}
        fx_names.extend(dict.fromkeys(s["effect"] for s in design.get("scenes", []) if s["effect"] != "live"))
        if design.get("reference_id"):
            fx_names.append("reference_" + design["reference_id"])
        if ig_tech and ig_tech != "clean_cinematic":
            fx_names.append(ig_tech)

        record_job_edit_recipe(
            job_id=f"sched_{item['id']}",
            vibe=str(edl.get("vibe", "auto")),
            color_grade=str(edl.get("color_grade", "none")),
            effects=fx_names,
            caption_style=str(edl.get("caption_style", "hormozi")),
            caption_mode=cap_mode,
            hook_text=str(edl.get("hook_text", "")),
        )

    edit_meta = {
        "recipe": recipe(edl),
        "technique": ig_tech,
        "palette": (edl.get("ig_palette") or {}).get("name") if isinstance(edl.get("ig_palette"), dict) else None,
        "badge_text": edl.get("ig_badge_text") or "",
        "adds_duration_sec": adds_sec,
        "beat_times": edl.get("beat_times", []),
        "scenes": (edl.get("motion_design") or {}).get("scenes", []),
        "reason": ig_reason,
    }
    if is_preview:
        analysis = (edl.get("motion_design") or {}).get("analysis") or {}
        edit_meta.update(
            review_status=analysis.get("review_status"),
            review_detail=analysis.get("review_detail"),
            applied_style=ig_edit_style if cfg.get("enable_ai_fx", True) else None,
        )
        return edited_video, None, edit_meta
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

    return edited_video, final_thumb, edit_meta


async def preview_edit_library_item(
    item: dict[str, Any], style: Optional[str] = None, refrain: str = ""
) -> dict[str, Any]:
    """An explicit preview style is local to this render, never a scheduler update."""
    from app.services.edit_engine import ARCHETYPE_TITLES

    cfg = dict(get_scheduler_config())
    if style is not None:
        allowed_styles = set(MOTION_STYLES) | set(ARCHETYPE_TITLES.keys())
        if style not in allowed_styles:
            raise ValueError("Unknown preview style")
        cfg.update(enable_ai_fx=True, ig_edit_style=style, motion_refrain=refrain, explicit_preview_style=True)
    preview_dir = Path(settings.VIDEOS_DIR).resolve().parent / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    import tempfile

    suffix = f"_{style}" if style else ""
    target = preview_dir / f"preview_{item['id']}{suffix}.mp4"
    with tempfile.TemporaryDirectory(dir=preview_dir) as folder:
        video, _, meta = await _prepare_edited_assets(item, cfg, "", Path(folder), is_preview=True)
        Path(video).replace(target)
    return {"output_path": str(target), **meta}


def lock_selected_library_edit(
    item_id: str,
    *,
    source: str,
    style: str,
    cut_title: str = "",
    cut_summary: str = "",
) -> dict[str, Any]:
    """Lock a user-selected `3 edits` cut or `Preview` so Scheduled & Studio uploads use that exact edit."""
    from app.services.creative_previews import directory, smart_directory
    from app.services.fx_renderer import verify_original_timeline

    item = get_library_item(item_id)
    if not item:
        raise KeyError("Library video not found.")
    clean_style = (style or "").strip()
    if not clean_style or not re.fullmatch(r"[a-zA-Z0-9_-]{2,48}", clean_style):
        raise ValueError("Invalid edit style identifier.")

    previews_root = Path(settings.VIDEOS_DIR).resolve().parent / "previews"
    cand_mp4: Optional[Path] = None
    cut_meta: dict[str, Any] = {}

    if source == "creative":
        for root_dir in (smart_directory(item), directory(item)):
            mp4_try = root_dir / f"{clean_style}.mp4"
            if mp4_try.is_file() and mp4_try.stat().st_size > 0:
                cand_mp4 = mp4_try
                cuts_json = root_dir / "cuts.json"
                if cuts_json.is_file():
                    try:
                        rows = json.loads(cuts_json.read_text(encoding="utf-8"))
                        match = next((r for r in rows if r.get("applied_style") == clean_style), None)
                        if isinstance(match, dict):
                            cut_meta = match
                    except Exception:
                        pass
                break
    else:
        candidates = [
            c
            for c in (
                previews_root / f"preview_{item_id}_{clean_style}.mp4",
                previews_root / f"preview_{item_id}.mp4",
            )
            if c.is_file() and c.stat().st_size > 0
        ]
        if candidates:
            cand_mp4 = max(candidates, key=lambda p: p.stat().st_mtime_ns)

    if cand_mp4 is None or not cand_mp4.is_file():
        raise ValueError("Rendered preview file not found. Render the preview first, then select it.")

    src_path = Path(str(item["video_path"]))
    if item.get("source") != "youtube":
        verify_original_timeline(str(src_path), str(cand_mp4))

    locked_dir = locked_previews_dir()
    locked_target = locked_dir / f"locked_{item_id}.mp4"
    tmp_locked = locked_dir / f"_tmp_{uuid.uuid4().hex[:10]}.mp4"
    shutil.copy2(str(cand_mp4), str(tmp_locked))
    tmp_locked.replace(locked_target)

    src_stat = src_path.stat()
    cfg = get_scheduler_config()
    resolved_title = (
        cut_title.strip()
        or str(cut_meta.get("cut_title") or "").strip()
        or clean_style.replace("_", " ").title()
    )
    resolved_summary = (
        cut_summary.strip()
        or str(cut_meta.get("cut_summary") or "").strip()
        or str(cut_meta.get("reason") or "").strip()
    )
    selected_payload = {
        "source": source,
        "style": clean_style,
        "cut_title": resolved_title,
        "cut_summary": resolved_summary,
        "lab_applied": cut_meta.get("lab_applied"),
        "reason": cut_meta.get("reason") or resolved_summary or resolved_title,
        "scenes": cut_meta.get("scenes") or [],
        "beat_times": cut_meta.get("beat_times") or [],
        "hook_text": cut_meta.get("hook_text") or _derive_ig_hook_text(item),
        "locked_video_path": str(locked_target),
        "source_mtime_ns": src_stat.st_mtime_ns,
        "source_size": src_stat.st_size,
        "mirror_horizontal": bool(cfg.get("ig_mirror_flip", False)),
        "subscribe_cta": bool(cfg.get("subscribe_cta", True)),
        "subscribe_text": str(cfg.get("subscribe_text") or "Subscribe for more")[:36],
        "selected_at": datetime.now(timezone.utc).isoformat(),
    }
    set_library_selected_edit(item_id, selected_payload)

    # Ensure active unuploaded videos are queued in the schedule so the chosen edit will upload automatically
    queue = _load_queue()
    existing_q = next(
        (
            q for q in queue
            if q.get("library_item_id") == item_id
            and q.get("status") in {"scheduled", "editing", "uploading", "uploaded_scheduled"}
        ),
        None,
    )
    scheduled_slot: Optional[str] = existing_q.get("publish_at_local") if existing_q else None
    if existing_q is None and not item.get("uploaded_to_youtube") and item.get("safety_status") != "blocked":
        added = create_schedule_batch(
            item_ids=[item_id],
            per_day=None,
            time_slots=cfg.get("time_slots"),
            auto_ai_metadata=True,
        )
        if added:
            scheduled_slot = added[0].get("publish_at_local")

    return {
        "item_id": item_id,
        "selected_edit": selected_payload,
        "queued": bool(scheduled_slot),
        "scheduled_slot": scheduled_slot,
    }


def clear_selected_library_edit(item_id: str) -> dict[str, Any]:
    """Clear a locked edit so the item returns to automatic Smart Director editing."""
    item = get_library_item(item_id)
    if not item:
        raise KeyError("Library video not found.")
    set_library_selected_edit(item_id, None)
    locked_mp4 = locked_previews_dir() / f"locked_{item_id}.mp4"
    locked_mp4.unlink(missing_ok=True)
    return {"item_id": item_id, "selected_edit": None}


async def process_due_scheduled_uploads(
    force_one: bool = False,
    platform_filter: Optional[str] = None,
    target_sched_id: Optional[str] = None,
) -> int:
    """Edit & upload scheduled videos up to daily_limit/day with future publishAt.

    - In Next-Day mode (`schedule_for_tomorrow=True`, default): uploads today's full quota
      into Tomorrow's (and next open future day's) 5 AM–9 PM slots so opening the laptop
      late never misses morning uploads or wastes daily quota.
    - Reloads queue state between items and immediately backfills slots if an item is
      blocked by safety review or fails, preventing gaps in tomorrow's schedule.
    """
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

        local_tz = datetime.now().astimezone().tzinfo or timezone.utc
        processed = 0
        visited_ids: set[str] = set()
        limit_logged_platforms: set[str] = set()
        paused_platforms: set[str] = set()

        while True:
            cfg = get_scheduler_config()
            queue = _load_queue()
            now_local = datetime.now(local_tz)
            today_str = now_local.strftime("%Y-%m-%d")
            tomorrow_str = (now_local + timedelta(days=1)).strftime("%Y-%m-%d")
            day_after_tomorrow_str = (now_local + timedelta(days=2)).strftime("%Y-%m-%d")
            schedule_for_tomorrow = bool(cfg.get("schedule_for_tomorrow", True))
            preupload_extra = bool(cfg.get("preupload_extra_on_quota", False))
            api_limit = int(cfg.get("yt_api_daily_units", 10000))

            ordered_queue = sorted(queue, key=lambda q: q.get("publish_at_local", "9999"))
            selected_item: Optional[dict[str, Any]] = None
            selected_lib: Optional[dict[str, Any]] = None
            selected_platform = "instagram"
            selected_is_yt = False
            selected_daily_limit = 5
            selected_uploads_now = 0
            mutated_queue = False

            for candidate in ordered_queue:
                cid = str(candidate.get("id") or "")
                if not cid or cid in visited_ids:
                    continue
                if target_sched_id and cid != target_sched_id:
                    continue
                if candidate.get("status") != "scheduled":
                    continue

                lib_item = get_library_item(candidate.get("library_item_id", ""))
                is_yt_source = (lib_item or {}).get("source") == "youtube" or candidate.get("platform") == "youtube"
                item_platform = "youtube" if is_yt_source else "instagram"
                if platform_filter and item_platform != platform_filter:
                    continue
                if item_platform in paused_platforms:
                    continue
                if not force_one and not target_sched_id:
                    plat_enabled = (
                        bool(cfg.get("yt_autopilot_enabled"))
                        if item_platform == "youtube"
                        else bool(cfg.get("ig_autopilot_enabled"))
                    )
                    if not plat_enabled:
                        continue

                # Skip/clean missing local files
                video_path = candidate.get("video_path")
                if not video_path or not Path(video_path).is_file():
                    if candidate.get("library_item_id"):
                        delete_library_item(candidate["library_item_id"])
                    _remove_queue_item(cid)
                    recalculate_pending_schedule_slots(platform_filter=item_platform)
                    mutated_queue = True
                    break

                # Guard against re-uploading already-uploaded library items (manual or duplicate queue entry)
                lib_id = candidate.get("library_item_id")
                already_uploaded_in_queue = bool(lib_id) and any(
                    q.get("library_item_id") == lib_id and q.get("status") == "uploaded_scheduled"
                    for q in queue
                )
                manual_yt = find_manual_uploaded_job((lib_item or {}).get("instagram_url"))
                if (lib_item and lib_item.get("uploaded_to_youtube")) or already_uploaded_in_queue or manual_yt:
                    yt_url = manual_yt or (lib_item or {}).get("youtube_url")
                    if already_uploaded_in_queue:
                        _remove_queue_item(cid)
                    else:
                        _update_queue_item(cid, {"status": "uploaded_scheduled", "youtube_url": yt_url})
                    if lib_id and not (lib_item and lib_item.get("uploaded_to_youtube")):
                        mark_library_item_uploaded(lib_id, youtube_url=yt_url)
                    recalculate_pending_schedule_slots(platform_filter=item_platform)
                    mutated_queue = True
                    break

                # Guard against stale waiting copy of a safety-blocked library item
                if lib_item and lib_item.get("safety_status") == "blocked":
                    has_blocked_entry = bool(lib_id) and any(
                        q.get("library_item_id") == lib_id and q.get("status") == "blocked_review"
                        for q in queue
                    )
                    if has_blocked_entry:
                        _remove_queue_item(cid)
                    else:
                        _update_queue_item(
                            cid,
                            {
                                "status": "blocked_review",
                                "error": lib_item.get("safety_reason") or "Flagged by safety filter",
                            },
                        )
                    recalculate_pending_schedule_slots(platform_filter=item_platform)
                    mutated_queue = True
                    break

                plat_daily_limit = _get_platform_daily_limit(cfg, item_platform)
                uploads_now = _uploads_today_count(queue, platform_filter=item_platform)
                item_day = (candidate.get("publish_at_local") or "").split(" ")[0]
                units_left = max(0, api_limit - _get_api_units_used(queue, item_platform))

                if not force_one:
                    if schedule_for_tomorrow:
                        if uploads_now >= plat_daily_limit:
                            can_preupload = (
                                preupload_extra
                                and uploads_now < plat_daily_limit + 2
                                and units_left >= _YT_UPLOAD_UNIT_COST
                                and (not item_day or item_day <= day_after_tomorrow_str)
                            )
                            if not can_preupload:
                                if item_platform not in limit_logged_platforms:
                                    logger.info(
                                        "Daily scheduled upload limit reached for %s (%d).",
                                        item_platform,
                                        plat_daily_limit,
                                    )
                                    limit_logged_platforms.add(item_platform)
                                continue
                    else:
                        if item_day > today_str:
                            can_preupload = (
                                preupload_extra
                                and item_day == tomorrow_str
                                and uploads_now >= plat_daily_limit
                                and uploads_now < plat_daily_limit + 2
                                and units_left >= _YT_UPLOAD_UNIT_COST
                            )
                            if not can_preupload:
                                continue
                        elif uploads_now >= plat_daily_limit:
                            if item_platform not in limit_logged_platforms:
                                logger.info(
                                    "Daily scheduled upload limit reached for %s (%d).",
                                    item_platform,
                                    plat_daily_limit,
                                )
                                limit_logged_platforms.add(item_platform)
                            continue

                selected_item = candidate
                selected_lib = lib_item
                selected_platform = item_platform
                selected_is_yt = is_yt_source
                selected_daily_limit = plat_daily_limit
                selected_uploads_now = uploads_now
                break

            if mutated_queue:
                continue
            if selected_item is None:
                break

            item = selected_item
            sched_id = str(item["id"])
            visited_ids.add(sched_id)
            lib_item = selected_lib
            item_platform = selected_platform
            is_yt_source = selected_is_yt
            plat_daily_limit = selected_daily_limit
            uploads_now = selected_uploads_now
            video_path = str(item["video_path"])

            # Ensure publishAt is always in the future (if laptop was off past the slot, bump cleanly)
            try:
                pub_dt = datetime.fromisoformat(str(item.get("publish_at_utc", "")).replace("Z", "+00:00"))
            except Exception:
                pub_dt = datetime.now(timezone.utc)
            if pub_dt <= datetime.now(timezone.utc) + timedelta(minutes=5):
                taken = {
                    q.get("publish_at_local", "")
                    for q in queue
                    if q.get("id") != sched_id
                    and (q.get("platform") or "instagram") == item_platform
                    and q.get("status") in {"scheduled", "editing", "uploading", "uploaded_scheduled"}
                }
                base_day = _default_schedule_base_day(cfg, now_local, uploads_now, plat_daily_limit)
                next_local = _next_available_slot(
                    taken, base_day, now_local, cfg.get("time_slots") or DEFAULT_TIME_SLOTS, plat_daily_limit
                )
                item["publish_at_local"] = next_local.strftime("%Y-%m-%d %H:%M")
                item["publish_at_utc"] = next_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                _update_queue_item(
                    sched_id,
                    {
                        "publish_at_local": item["publish_at_local"],
                        "publish_at_utc": item["publish_at_utc"],
                    },
                )

            work_dir = _data_dir() / "videos" / f"sched_{sched_id}"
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
                        "item_id": sched_id,
                        "filename": _display_name(item),
                    })
                    _update_queue_item(sched_id, {"status": "safety_check"})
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
                        _update_queue_item(sched_id, {"status": "blocked_review", "error": reason})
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
                        else "Matching visual edits to the original song..."
                    ),
                    "item_id": sched_id,
                    "filename": _display_name(item),
                })
                _update_queue_item(sched_id, {"status": "editing"})

                with Session(engine) as session:
                    learning_ctx = build_learning_context(session)

                target_slot = cfg.get("yt_target_channel", "youtube_2d") if is_yt_source else cfg.get("ig_target_channel", "ig")
                slot_creds = resolve_credentials_path(settings.TOKENS_DIR, target_slot)
                if not slot_creds.is_file():
                    slot_creds = creds_path

                meta_caption = item.get("ig_caption") or ""
                if is_yt_source:
                    edited_video = str(work_dir / f"narrated_{sched_id}.mp4")
                    thumb_out = str(work_dir / f"thumb_{sched_id}.jpg")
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
                    # Unified Metadata-Before-Render Pipeline:
                    # 1. Measure cached visual telemetry on clean source video
                    # 2. Generate viral YouTube Title, 3-Tier SEO Tags & Hook Text FIRST
                    # 3. Render video Hook Banner + AI Thumbnail with the exact winning hook!
                    visual_ctx = ""
                    try:
                        vp_obj = Path(video_path)
                        if vp_obj.is_file() and vp_obj.stat().st_size > 2048:
                            from app.services.edit_engine.auto import analyze_clip, format_visual_telemetry

                            clip_info = await asyncio.to_thread(analyze_clip, video_path)
                            visual_ctx = format_visual_telemetry(clip_info.get("visual_signals") or {})
                    except Exception:
                        visual_ctx = ""

                    _current_activity.update({
                        "step_index": 3,
                        "step_label": "Crafting Viral Hook, Title & 3-Tier SEO Tags...",
                    })
                    meta_kwargs: dict[str, Any] = {
                        "ig_caption": meta_caption,
                        "ig_username": item.get("ig_username") or "",
                        "api_key": settings.GEMINI_API_KEY,
                        "video_path": video_path,
                        "learning_context": "",
                        "narration_language": "english",
                    }
                    if visual_ctx:
                        meta_kwargs["visual_context"] = visual_ctx
                    meta = await generate_metadata(**meta_kwargs)

                    _current_activity.update({
                        "step_index": 4,
                        "step_label": "Rendering Lossless Visual Edits & Hook Banner...",
                    })
                    enriched_item = {
                        **item,
                        "ai_hook_text": meta.get("ai_hook_text") or item.get("ai_hook_text"),
                        "ai_title": meta.get("ai_title") or item.get("ai_title"),
                    }
                    prep_res = await _prepare_edited_assets(enriched_item, cfg, learning_ctx, work_dir)
                    edited_video, edited_thumb = prep_res[0], prep_res[1]

                if is_yt_source:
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
                        narration_language=cfg.get("yt_language", "telugu"),
                    )

                item["status"] = "uploading"
                item["title"] = meta["ai_title"]
                _current_activity.update({
                    "state": "uploading",
                    "platform": item_platform,
                    "step_index": 5,
                    "total_steps": 5,
                    "step_label": f"Uploading to YouTube ({target_slot})...",
                    "item_id": sched_id,
                    "filename": _display_name(item),
                })
                _update_queue_item(sched_id, {"status": "uploading", "title": meta["ai_title"]})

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
                done_local = datetime.now(local_tz)
                done_fields = {
                    "status": "uploaded_scheduled",
                    "youtube_url": yt_res.get("youtube_url"),
                    "uploaded_on_local_date": done_local.strftime("%Y-%m-%d"),
                    "uploaded_at_local": done_local.strftime("%Y-%m-%d %H:%M"),
                    "uploaded_via": os.environ.get("INSTA2TUBE_RUNNER_MODE", "app"),
                    "error": None,
                }
                item.update(done_fields)
                _update_queue_item(sched_id, done_fields)
                if not is_yt_source and len(prep_res)>2:
                    remember(yt_res, prep_res[2].get("recipe"))
                _record_api_units(item_platform, _YT_UPLOAD_UNIT_COST)

                if item.get("library_item_id"):
                    mark_library_item_uploaded(
                        item["library_item_id"],
                        youtube_url=yt_res.get("youtube_url"),
                        channel_id=yt_res.get("channel_id"),
                    )
                return True

            need_slot_backfill = False
            stop_loop = False
            try:
                _current_item_task = asyncio.create_task(_run_item())
                did_upload = await _current_item_task
                if did_upload:
                    processed += 1
                    if force_one or target_sched_id:
                        stop_loop = True
                else:
                    # Blocked by safety review: pull the next waiting video into the freed slot immediately.
                    need_slot_backfill = True
                    if target_sched_id:
                        stop_loop = True
            except asyncio.CancelledError:
                cancel_ev.set()
                logger.info("Scheduled auto-edit/upload stopped by user for %s", sched_id)
                _update_queue_item(sched_id, {"status": "failed", "error": "Stopped by user"})
                if _cancel_requested:
                    stop_loop = True
                else:
                    raise
            except Exception as exc:
                logger.exception("Scheduled auto-edit/upload failed for %s", sched_id)
                err_txt = str(exc)
                err_low = err_txt.lower()
                if "invalid_grant" in err_low or "expired or revoked" in err_low:
                    ch_label = "YouTube 2D" if item_platform == "youtube" else "Channel 1 (IG)"
                    _update_queue_item(
                        sched_id,
                        {
                            "status": "failed",
                            "error": f"YouTube login expired — reconnect {ch_label} in Settings, then click Retry.",
                        },
                    )
                    flag = "yt_autopilot_enabled" if item_platform == "youtube" else "ig_autopilot_enabled"
                    update_scheduler_config({flag: False})
                    paused_platforms.add(item_platform)
                    if target_sched_id:
                        stop_loop = True
                elif "quotaexceeded" in err_low or "uploadlimitexceeded" in err_low:
                    _update_queue_item(sched_id, {"status": "failed", "error": err_txt})
                    paused_platforms.add(item_platform)
                    if target_sched_id:
                        stop_loop = True
                else:
                    _update_queue_item(sched_id, {"status": "failed", "error": err_txt})
                    need_slot_backfill = True
                    if target_sched_id:
                        stop_loop = True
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

            if need_slot_backfill:
                recalculate_pending_schedule_slots(platform_filter=item_platform)
            if stop_loop:
                break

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

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import shutil
from typing import Any, Optional
import uuid

from sqlmodel import Session, select

from app.config import settings
from app.database import engine
from app.models import Job, JobStatus, YouTubeResult
from app.services.download.ytdlp import ytdlp_download

logger = logging.getLogger(__name__)

_SHORTCODE_RE = re.compile(r"/(?:reel|p|tv)/([A-Za-z0-9_-]+)")
_YT_ID_RE = re.compile(r"(?:v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{11})")


def library_dir() -> Path:
    d = Path(settings.VIDEOS_DIR).parent / "library"
    d.mkdir(parents=True, exist_ok=True)
    return d


def locked_previews_dir() -> Path:
    d = Path(settings.VIDEOS_DIR).resolve().parent / "previews" / "locked"
    d.mkdir(parents=True, exist_ok=True)
    return d


def set_library_selected_edit(
    item_id: str,
    selected_edit: Optional[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """Persist or clear the user-selected edit (`3 edits` cut or `Preview`) on a library item and schedule queue."""
    mp = _meta_path(item_id)
    if not mp.is_file():
        return None
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        if selected_edit is None:
            data.pop("selected_edit", None)
        else:
            data["selected_edit"] = selected_edit
        mp.write_text(json.dumps(data, indent=2), encoding="utf-8")

        sched_file = library_dir().parent / "schedule_queue.json"
        if sched_file.is_file():
            try:
                queue = json.loads(sched_file.read_text(encoding="utf-8"))
                changed = False
                for q in queue:
                    if q.get("library_item_id") == item_id and q.get("status") != "uploaded_scheduled":
                        if selected_edit is None:
                            if "selected_edit" in q:
                                q.pop("selected_edit", None)
                                changed = True
                        else:
                            q["selected_edit"] = {
                                "source": selected_edit.get("source"),
                                "style": selected_edit.get("style"),
                                "cut_title": selected_edit.get("cut_title"),
                                "cut_summary": selected_edit.get("cut_summary"),
                                "selected_at": selected_edit.get("selected_at"),
                            }
                            changed = True
                if changed:
                    sched_file.write_text(json.dumps(queue, indent=2), encoding="utf-8")
            except Exception:
                pass
        return get_library_item(item_id)
    except Exception as exc:
        logger.warning("Could not update selected_edit for %s: %s", item_id, exc)
        return None


def organize_library_folders() -> int:
    """Move any flat files in data/library/ into data/library/<platform>/<account>/ subfolders
    and update video_path/thumbnail_path in metadata JSON and schedule_queue.json.
    """
    root = library_dir()
    moved = 0
    path_remap: dict[str, str] = {}

    for meta_file in list(root.glob("*.json")):
        if meta_file.name.startswith("_tmp_"):
            continue
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        source = (data.get("source") or "").lower()
        url = (data.get("instagram_url") or "").lower()
        if source == "youtube" or "youtube.com" in url or "youtu.be" in url:
            platform = "youtube"
        elif source in {"local_upload", "local_folder"}:
            platform = "local"
        else:
            platform = "instagram"

        account = data.get("ig_username") or platform
        dest_dir = _item_dir(platform, account)

        old_vp = Path(data.get("video_path") or "")
        if old_vp.is_file() and old_vp.parent.resolve() != dest_dir.resolve():
            new_vp = dest_dir / old_vp.name
            if not new_vp.exists():
                shutil.move(str(old_vp), str(new_vp))
            path_remap[str(old_vp)] = str(new_vp)
            data["video_path"] = str(new_vp)

        old_tp_str = data.get("thumbnail_path")
        if old_tp_str:
            old_tp = Path(old_tp_str)
            if old_tp.is_file() and old_tp.parent.resolve() != dest_dir.resolve():
                new_tp = dest_dir / old_tp.name
                if not new_tp.exists():
                    shutil.move(str(old_tp), str(new_tp))
                path_remap[str(old_tp)] = str(new_tp)
                data["thumbnail_path"] = str(new_tp)

        new_meta = dest_dir / meta_file.name
        new_meta.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if new_meta.resolve() != meta_file.resolve():
            meta_file.unlink(missing_ok=True)
        moved += 1

    # Update schedule_queue.json paths if any files were moved
    if path_remap:
        sched_file = root.parent / "schedule_queue.json"
        if sched_file.is_file():
            try:
                queue = json.loads(sched_file.read_text(encoding="utf-8"))
                changed = False
                for q in queue:
                    for key in ("video_path", "thumbnail_path"):
                        val = q.get(key)
                        if val and val in path_remap:
                            q[key] = path_remap[val]
                            changed = True
                if changed:
                    sched_file.write_text(json.dumps(queue, indent=2), encoding="utf-8")
            except Exception:
                pass

    return moved


def _sanitize_folder_name(name: Optional[str], fallback: str) -> str:
    cleaned = (name or "").strip().lstrip("@")
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", cleaned)
    cleaned = cleaned.strip(". ")
    if not cleaned or cleaned.isdigit():
        return fallback
    return cleaned[:80]


def _item_dir(platform: str, account: Optional[str] = None) -> Path:
    plat_dir = "youtube" if platform == "youtube" else "instagram" if platform == "instagram" else "local"
    if plat_dir == "local":
        d = library_dir() / "local"
    else:
        acct_folder = _sanitize_folder_name(account, plat_dir)
        d = library_dir() / plat_dir / acct_folder
    d.mkdir(parents=True, exist_ok=True)
    return d


def _meta_path(item_id: str) -> Path:
    root = library_dir()
    direct = root / f"{item_id}.json"
    if direct.is_file():
        return direct
    for found in root.rglob(f"{item_id}.json"):
        if "_tmp_" not in found.parts:
            return found
    return direct


def extract_shortcode(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    m = _SHORTCODE_RE.search(url)
    if m:
        return m.group(1)
    yt_m = _YT_ID_RE.search(url)
    return yt_m.group(1) if yt_m else None


def extract_part_number(text: Optional[str]) -> Optional[int]:
    """Extract an episode/part number from a title, caption, or filename (e.g. 'Part 2', 'Ep 03', '#4')."""
    if not text:
        return None
    for pattern in (
        r"\b(?:part|pt|ep|episode|chapter|ch)\s*[-:#.]?\s*(\d{1,4})\b",
        r"#(\d{1,4})\b",
        r"^\s*(\d{1,4})\s*[-.):|]\s+",
    ):
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                pass
    return None


def list_library_items(
    account: Optional[str] = None,
    only_unuploaded: bool = False,
) -> list[dict[str, Any]]:
    """List videos stored in data/library/ (including platform/account subfolders), with optional filters."""
    root = library_dir()
    items: list[dict[str, Any]] = []
    seen_videos: set[str] = set()

    json_files = [
        p for p in root.rglob("*.json")
        if not any(part.startswith("_tmp_") for part in p.parts)
    ]
    for meta_file in sorted(json_files, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            vp = Path(data.get("video_path", ""))
            if not vp.is_file():
                # Clean up orphaned metadata/thumbnail if an unuploaded video was deleted from local disk
                if not data.get("uploaded_to_youtube"):
                    thumb = Path(data.get("thumbnail_path") or "")
                    if data.get("thumbnail_path"):
                        thumb.unlink(missing_ok=True)
                    meta_file.unlink(missing_ok=True)
                continue
            seen_videos.add(str(vp.resolve()))
            data.setdefault("uploaded_to_youtube", False)
            data.setdefault("youtube_url", None)
            data.setdefault("rights", "")
            items.append(data)
        except Exception:
            continue

    # Auto-discover any raw .mp4/.mov/.webm dropped manually into data/library/ or its subfolders
    all_vids = [
        p for p in root.rglob("*")
        if p.is_file()
        and p.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}
        and not any(part.startswith("_tmp_") for part in p.parts)
    ]
    for vid in sorted(all_vids, key=lambda p: p.stat().st_mtime, reverse=True):
        if str(vid.resolve()) not in seen_videos:
            item_id = vid.stem
            thumb = vid.with_suffix(".jpg")
            rel_parts = vid.relative_to(root).parts
            inferred_source = "local_folder"
            inferred_user = "local"
            if len(rel_parts) >= 3 and rel_parts[0].lower() in {"instagram", "youtube"}:
                inferred_source = rel_parts[0].lower()
                inferred_user = rel_parts[1]
            entry = {
                "id": item_id,
                "source": inferred_source,
                "instagram_url": None,
                "shortcode": None,
                "video_path": str(vid),
                "thumbnail_path": str(thumb) if thumb.is_file() else None,
                "filename": vid.name,
                "size_mb": round(vid.stat().st_size / (1024 * 1024), 2),
                "ig_caption": "",
                "ig_username": inferred_user,
                "uploaded_to_youtube": False,
                "youtube_url": None,
                "created_at": datetime.fromtimestamp(vid.stat().st_mtime, tz=timezone.utc).isoformat(),
            }
            vid.with_suffix(".json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
            items.append(entry)

    if only_unuploaded:
        items = [
            i for i in items
            if not i.get("uploaded_to_youtube") and i.get("safety_status") != "blocked"
        ]

    if account and account.strip() and account.strip().lower() != "all":
        target = account.strip().lstrip("@").lower()
        items = [
            i for i in items
            if (i.get("ig_username") or "local").strip().lstrip("@").lower() == target
        ]

    for item in items:
        vp_str = str(item.get("video_path") or "")
        if vp_str:
            try:
                rel_v = Path(vp_str).resolve().relative_to(root.resolve())
                item["media_url"] = f"/library-media/{rel_v.as_posix()}"
                folder = rel_v.parts[0].lower() if rel_v.parts else "local"
                item["folder"] = folder
                if not item.get("platform"):
                    if folder.startswith("youtube") or item.get("source") == "youtube":
                        item["platform"] = "youtube"
                    elif folder == "instagram" or item.get("source") == "instagram":
                        item["platform"] = "instagram"
                    else:
                        item["platform"] = folder
            except Exception:
                pass
        tp_str = str(item.get("thumbnail_path") or "")
        if tp_str and Path(tp_str).is_file():
            try:
                rel_t = Path(tp_str).resolve().relative_to(root.resolve())
                item["thumbnail_url"] = f"/library-media/{rel_t.as_posix()}"
            except Exception:
                pass

    return items


def find_existing_by_url(url: str) -> dict[str, Any] | None:
    """Return existing library item matching the same Instagram URL or shortcode."""
    code = extract_shortcode(url)
    clean_url = url.strip().rstrip("/")
    for item in list_library_items():
        existing_url = (item.get("instagram_url") or "").strip().rstrip("/")
        existing_code = item.get("shortcode") or extract_shortcode(existing_url)
        if (code and existing_code and code == existing_code) or (existing_url and existing_url == clean_url):
            return item
    return None


def find_manual_uploaded_job(url: Optional[str]) -> Optional[str]:
    """Check SQLite Job history to see if this Instagram URL/shortcode was already uploaded manually."""
    if not url or not url.strip():
        return None
    code = extract_shortcode(url)
    clean_url = url.strip().rstrip("/")
    try:
        with Session(engine) as session:
            rows = session.exec(
                select(Job, YouTubeResult)
                .outerjoin(YouTubeResult, YouTubeResult.job_id == Job.id)
                .where(Job.status.in_([JobStatus.UPLOADING, JobStatus.COMPLETED]))
            ).all()
            for job, yt in rows:
                j_url = (job.instagram_url or "").strip().rstrip("/")
                j_code = extract_shortcode(j_url)
                if (code and j_code and code == j_code) or (j_url and j_url == clean_url):
                    return yt.youtube_url if yt else "already_uploaded"
    except Exception:
        return None
    return None


def get_library_item(item_id: str) -> dict[str, Any] | None:
    mp = _meta_path(item_id)
    if not mp.is_file():
        return None
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        if Path(data.get("video_path", "")).is_file():
            data.setdefault("uploaded_to_youtube", False)
            return data
    except Exception:
        pass
    return None


def mark_library_item_uploaded(
    item_id: str,
    youtube_url: Optional[str] = None,
    channel_id: Optional[str] = None,
) -> bool:
    """Mark a library video as uploaded to YouTube so it won't be uploaded again."""
    mp = _meta_path(item_id)
    if not mp.is_file():
        return False
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        data["uploaded_to_youtube"] = True
        data["youtube_url"] = youtube_url
        data["youtube_channel_id"] = channel_id
        data["uploaded_at"] = datetime.now(timezone.utc).isoformat()
        mp.write_text(json.dumps(data, indent=2), encoding="utf-8")

        # Also mark/clean any waiting/failed/blocked entry in schedule_queue.json without creating duplicate uploaded entries
        sched_file = library_dir().parent / "schedule_queue.json"
        if sched_file.is_file():
            try:
                queue = json.loads(sched_file.read_text(encoding="utf-8"))
                has_uploaded = any(
                    q.get("library_item_id") == item_id and q.get("status") == "uploaded_scheduled"
                    for q in queue
                )
                new_queue: list[dict[str, Any]] = []
                changed = False
                for q in queue:
                    if q.get("library_item_id") == item_id and q.get("status") != "uploaded_scheduled":
                        if has_uploaded:
                            changed = True
                            continue
                        q["status"] = "uploaded_scheduled"
                        if youtube_url:
                            q["youtube_url"] = youtube_url
                        has_uploaded = True
                        changed = True
                    new_queue.append(q)
                if changed:
                    sched_file.write_text(json.dumps(new_queue, indent=2), encoding="utf-8")
            except Exception:
                pass
        return True
    except Exception as exc:
        logger.warning("Could not mark library item %s uploaded: %s", item_id, exc)
        return False


def unmark_library_item_uploaded(item_id: str) -> bool:
    """Move an uploaded/archived library video back to Active so it can be scheduled again."""
    meta = _meta_path(item_id)
    if not meta.is_file():
        return False
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
        data["uploaded_to_youtube"] = False
        data.pop("uploaded_at", None)
        if data.get("safety_status") == "blocked":
            data["safety_status"] = "approved"
        meta.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception as exc:
        logger.warning("Could not reactivate library item %s: %s", item_id, exc)
        return False


def set_library_safety_status(
    item_id: str,
    safety_status: str,
    safety_reason: str = "",
) -> bool:
    """Persist safety review result ('approved' | 'blocked' | 'pending') on a library item."""
    mp = _meta_path(item_id)
    if not mp.is_file():
        return False
    try:
        data = json.loads(mp.read_text(encoding="utf-8"))
        data["safety_status"] = safety_status
        data["safety_reason"] = safety_reason
        data["safety_checked_at"] = datetime.now(timezone.utc).isoformat()
        mp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception as exc:
        logger.warning("Could not update safety status for %s: %s", item_id, exc)
        return False


def mark_library_uploaded_by_url(
    instagram_url: Optional[str],
    youtube_url: Optional[str] = None,
    channel_id: Optional[str] = None,
) -> bool:
    """Find library item by Instagram URL/shortcode or local://id and mark it uploaded."""
    if not instagram_url:
        return False
    # Check if job came from library item via local://<item_id> or matching IG URL
    if instagram_url.startswith("lib://"):
        lib_id = instagram_url.split("lib://", 1)[1].split("/", 1)[0]
        return mark_library_item_uploaded(lib_id, youtube_url=youtube_url, channel_id=channel_id)
    existing = find_existing_by_url(instagram_url)
    if existing:
        return mark_library_item_uploaded(existing["id"], youtube_url=youtube_url, channel_id=channel_id)
    return False


def delete_library_item(item_id: str) -> bool:
    mp = _meta_path(item_id)
    item = get_library_item(item_id)
    if not item and mp.is_file():
        try:
            item = json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            item = None

    deleted_any = False
    vid_path_str: Optional[str] = None
    if item:
        vid_path_str = item.get("video_path")
        for key in ("video_path", "thumbnail_path"):
            p_str = item.get(key)
            if p_str:
                p = Path(p_str)
                if p.exists():
                    p.unlink(missing_ok=True)
                    deleted_any = True
    if mp.is_file():
        mp.unlink(missing_ok=True)
        deleted_any = True
    preview_mp4 = library_dir() / "_previews" / f"preview_{item_id}.mp4"
    if preview_mp4.is_file():
        preview_mp4.unlink(missing_ok=True)
        deleted_any = True
    locked_mp4 = locked_previews_dir() / f"locked_{item_id}.mp4"
    if locked_mp4.is_file():
        locked_mp4.unlink(missing_ok=True)
        deleted_any = True

    # Remove any non-uploaded entries for this deleted video from schedule_queue.json
    sched_file = library_dir().parent / "schedule_queue.json"
    if sched_file.is_file():
        try:
            queue = json.loads(sched_file.read_text(encoding="utf-8"))
            filtered = [
                q for q in queue
                if not (
                    q.get("library_item_id") == item_id
                    or (vid_path_str and q.get("video_path") == vid_path_str)
                )
            ]
            if len(filtered) != len(queue):
                sched_file.write_text(json.dumps(filtered, indent=2), encoding="utf-8")
                deleted_any = True
        except Exception:
            pass
    return deleted_any


def save_uploaded_local_file(filename: str, file_obj: Any, platform: str = "local") -> dict[str, Any]:
    """Keep local imports in the workflow selected by the uploader."""
    item_id = str(uuid.uuid4())[:12]
    ext = Path(filename or "video.mp4").suffix.lower() or ".mp4"
    dest_dir = _item_dir(platform, "local") if platform != "local" else _item_dir("local")
    dest = dest_dir / f"{item_id}{ext}"
    with dest.open("wb") as out:
        shutil.copyfileobj(file_obj, out)

    entry = {
        "id": item_id,
        "source": platform if platform != "local" else "local_upload",
        "instagram_url": None,
        "shortcode": None,
        "video_path": str(dest),
        "thumbnail_path": None,
        "filename": filename,
        "size_mb": round(dest.stat().st_size / (1024 * 1024), 2),
        "ig_caption": Path(filename).stem.replace("_", " ").replace("-", " "),
        "ig_username": "local",
        "uploaded_to_youtube": False,
        "youtube_url": None,
        "rights": "",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (dest_dir / f"{item_id}.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
    return entry


async def download_ig_url_to_library(
    url: str,
    account_hint: Optional[str] = None,
) -> dict[str, Any]:
    """Download an Instagram or YouTube URL into data/library/<platform>/<account>/, skipping duplicates."""
    existing = find_existing_by_url(url)
    if existing:
        return {**existing, "skipped_duplicate": True}

    manual_yt_url = find_manual_uploaded_job(url)
    if manual_yt_url:
        return {
            "id": extract_shortcode(url) or "already_uploaded",
            "instagram_url": url.strip(),
            "youtube_url": manual_yt_url,
            "uploaded_to_youtube": True,
            "skipped_duplicate": True,
            "already_uploaded_manually": True,
        }

    item_id = str(uuid.uuid4())[:12]
    tmp_dir = library_dir() / f"_tmp_{item_id}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        dl = await ytdlp_download(url.strip(), str(tmp_dir))
        raw_user = (dl.get("ig_username") or "").strip().lstrip("@")
        clean_hint = (account_hint or "").strip().lstrip("@")
        is_youtube = "youtube.com" in url.lower() or "youtu.be" in url.lower()
        platform = "youtube" if is_youtube else "instagram"
        final_user = clean_hint or ("" if raw_user.isdigit() else raw_user) or platform

        dest_dir = _item_dir(platform, final_user)
        src_vid = Path(dl["video_path"])
        dest_vid = dest_dir / f"{item_id}{src_vid.suffix}"
        shutil.move(str(src_vid), str(dest_vid))

        dest_thumb = None
        if dl.get("thumbnail_path") and Path(dl["thumbnail_path"]).is_file():
            src_t = Path(dl["thumbnail_path"])
            dest_t = dest_dir / f"{item_id}{src_t.suffix}"
            shutil.move(str(src_t), str(dest_t))
            dest_thumb = str(dest_t)

        caption = dl.get("ig_caption") or ""
        entry = {
            "id": item_id,
            "source": platform,
            "instagram_url": url.strip(),
            "shortcode": extract_shortcode(url),
            "video_path": str(dest_vid),
            "thumbnail_path": dest_thumb,
            "filename": dest_vid.name,
            "size_mb": round(dest_vid.stat().st_size / (1024 * 1024), 2),
            "ig_caption": caption,
            "ig_username": final_user,
            "part_number": extract_part_number(caption) or extract_part_number(dest_vid.stem),
            "uploaded_to_youtube": False,
            "youtube_url": None,
            "rights": "",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        (dest_dir / f"{item_id}.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
        return entry
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

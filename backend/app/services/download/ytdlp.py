import asyncio
from pathlib import Path
import shutil
import tempfile
from typing import Any, Callable, Optional
from urllib.parse import quote, unquote

import yt_dlp

from app.config import settings

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v"}
THUMBNAIL_EXTENSIONS = (".jpg", ".jpeg", ".webp", ".png")


def _find_downloaded_video(
    info: dict[str, Any], prepared_path: Path, output_path: Path
) -> Path:
    """Locate the downloaded video file from yt-dlp info or output directory."""
    requested = info.get("requested_downloads") or []
    for item in requested:
        filepath = item.get("filepath")
        if filepath and Path(filepath).is_file():
            return Path(filepath)

    if prepared_path.is_file():
        return prepared_path

    # Check common merged extensions sharing the same stem
    for ext in VIDEO_EXTENSIONS:
        candidate = prepared_path.with_suffix(ext)
        if candidate.is_file():
            return candidate

    # Fallback: newest video file inside output_dir
    video_files = [
        p for p in output_path.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if video_files:
        return max(video_files, key=lambda p: p.stat().st_mtime)

    raise FileNotFoundError(f"Downloaded video file not found in {output_path}")


def _find_thumbnail(video_path: Path, output_path: Path) -> Optional[str]:
    """Locate the downloaded thumbnail image matching the video stem if present."""
    for ext in THUMBNAIL_EXTENSIONS:
        candidate = video_path.with_suffix(ext)
        if candidate.is_file():
            return str(candidate)

    for ext in THUMBNAIL_EXTENSIONS:
        matches = list(output_path.glob(f"*{ext}"))
        if matches:
            return str(matches[0])

    return None


async def ytdlp_download(
    url: str,
    output_dir: str,
    progress_callback: Optional[Callable[[float], Any]] = None,
    *,
    reference_visual_only: bool = False,
) -> dict[str, Any]:
    """Download a video and extract metadata using the yt-dlp Python API."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    loop = asyncio.get_running_loop()

    def _emit_progress(percent: float) -> None:
        if progress_callback is None:
            return
        result = progress_callback(percent)
        if asyncio.iscoroutine(result):
            asyncio.run_coroutine_threadsafe(result, loop)

    def _progress_hook(data: dict[str, Any]) -> None:
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes") or 0
            if reference_visual_only and max(total, downloaded) > 150*1024*1024:
                raise ValueError("Reference exceeds 150 MB.")
            if total > 0:
                pct = min(99.0, round((downloaded / total) * 100.0, 1))
                _emit_progress(pct)
        elif status == "finished":
            _emit_progress(100.0)

    has_ffmpeg = shutil.which("ffmpeg") is not None
    video_format = (
        "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        if has_ffmpeg
        else "best[ext=mp4]/best"
    )

    ydl_opts: dict[str, Any] = {
        "outtmpl": str(output_path / "%(id)s.%(ext)s"),
        "format": video_format,
        "writethumbnail": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_progress_hook],
    }
    if reference_visual_only:
        # No merged stream or audio fallback. Keep references out of the publishing library.
        ydl_opts.update({
            "format": "bestvideo[acodec=none][height<=1920]/bestvideo[acodec=none]",
            "outtmpl": str(output_path / "reference.%(ext)s"),
            "writethumbnail": False, "max_filesize": 150*1024*1024, "playlistend": 1,
            "socket_timeout": 15, "retries": 1, "extractor_retries": 1,
        })

    def _create_cookie_file() -> Optional[Path]:
        raw_sid = (settings.INSTAGRAM_SESSION_ID or "").strip()
        if not raw_sid:
            return None
        if raw_sid.lower().startswith("sessionid="):
            raw_sid = raw_sid.split("=", 1)[1].strip()
        encoded_sid = quote(raw_sid, safe="") if (":" in raw_sid and "%3A" not in raw_sid) else raw_sid
        decoded = unquote(encoded_sid)
        uid = decoded.split(":", 1)[0] if ":" in decoded else ""
        lines = [
            "# Netscape HTTP Cookie File",
            f".instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\t{encoded_sid}",
        ]
        if uid.isdigit():
            lines.append(f".instagram.com\tTRUE\t/\tTRUE\t1999999999\tds_user_id\t{uid}")
        cf = Path(tempfile.gettempdir()) / f"ig_ytdlp_{id(output_path)}.txt"
        cf.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return cf

    def _run_extract() -> dict[str, Any]:
        is_instagram = "instagram.com" in url.lower() or "instagr.am" in url.lower()
        cookie_file = _create_cookie_file() if is_instagram else None
        opts = dict(ydl_opts)
        if cookie_file:
            opts["cookiefile"] = str(cookie_file)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception:
            if cookie_file:
                # Retry without cookies in case sessionid expired on a public post
                opts.pop("cookiefile", None)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
            else:
                raise
        finally:
            if cookie_file:
                cookie_file.unlink(missing_ok=True)

        if info is None:
            raise RuntimeError(f"yt-dlp returned no info for {url}")
        if "entries" in info and info["entries"]:
            info = next((e for e in info["entries"] if e is not None), info)
        with yt_dlp.YoutubeDL(opts) as ydl:
            prepared = Path(ydl.prepare_filename(info))
        video_path = _find_downloaded_video(info, prepared, output_path)
        thumbnail_path = _find_thumbnail(video_path, output_path)

        caption = (
            info.get("description")
            or info.get("title")
            or ""
        ).strip()
        username = (
            info.get("uploader_id")
            or info.get("uploader")
            or info.get("channel")
            or ""
        ).strip()

        return {
            "video_path": str(video_path),
            "thumbnail_path": thumbnail_path,
            "ig_caption": caption,
            "ig_username": username,
            "title": (info.get("title") or "").strip(),
            "duration": info.get("duration"),
        }

    return await asyncio.to_thread(_run_extract)

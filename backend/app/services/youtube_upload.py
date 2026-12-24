import asyncio
import logging
from pathlib import Path
import re
import threading
from typing import Any, Callable, Optional, Union

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

logger = logging.getLogger(__name__)

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
RETENTION_SCOPES = ["https://www.googleapis.com/auth/youtube.readonly",
                    "https://www.googleapis.com/auth/yt-analytics.readonly"]


def analytics_path(tokens_dir: str) -> Path:
    return Path(tokens_dir) / "ig_analytics.json"


def resolve_credentials_path(tokens_dir: str, channel_slot: str = "ig") -> Path:
    """Return the OAuth credentials file path for the requested channel slot ('ig' or 'youtube_2d')."""
    slot = (channel_slot or "ig").strip().lower()
    if slot in ("youtube_2d", "2d", "youtube"):
        return Path(tokens_dir) / "youtube_credentials_2d.json"
    return Path(tokens_dir) / "youtube_credentials.json"

CATEGORY_NAME_TO_ID: dict[str, str] = {
    "film & animation": "1",
    "autos & vehicles": "2",
    "music": "10",
    "pets & animals": "15",
    "sports": "17",
    "travel & events": "19",
    "gaming": "20",
    "people & blogs": "22",
    "comedy": "23",
    "entertainment": "24",
    "news & politics": "25",
    "howto & style": "26",
    "education": "27",
    "science & technology": "28",
    "nonprofits & activism": "29",
}


def _resolve_category_id(category: Optional[str]) -> str:
    cleaned = (category or "").strip()
    if not cleaned:
        return "22"
    if cleaned.isdigit():
        return cleaned
    return CATEGORY_NAME_TO_ID.get(cleaned.lower(), "22")


def _normalize_tags_list(tags: Union[list[str], str, None], max_total_chars: int = 440) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_items = [t.strip().lstrip("#") for t in tags.split(",") if t.strip()]
    else:
        raw_items = [str(t).strip().lstrip("#") for t in tags if str(t).strip()]

    cleaned: list[str] = []
    seen: set[str] = set()
    total_chars = 0
    for item in raw_items:
        # YouTube forbids '<' and '>' in tags
        tag = re.sub(r"[<>]+", "", item).strip()[:45]
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        # Account for comma/quote overhead in YouTube's 500-char limit
        cost = len(tag) + (3 if " " in tag else 1)
        if total_chars + cost > max_total_chars:
            break
        seen.add(key)
        cleaned.append(tag)
        total_chars += cost
    return cleaned


def _load_and_refresh_credentials(credentials_path: str) -> Credentials:
    creds_file = Path(credentials_path)
    if not creds_file.is_file():
        raise FileNotFoundError(
            f"YouTube credentials not found at {creds_file}. "
            "Authenticate first via GET /api/youtube/auth."
        )

    creds = Credentials.from_authorized_user_file(str(creds_file), scopes=YOUTUBE_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        creds_file.parent.mkdir(parents=True, exist_ok=True)
        creds_file.write_text(creds.to_json(), encoding="utf-8")

    if not creds.valid:
        raise ValueError(
            "YouTube OAuth credentials are invalid or expired without a refresh token. "
            "Re-authenticate via GET /api/youtube/auth."
        )
    return creds


async def upload_to_youtube(
    video_path: str,
    title: str,
    description: str,
    tags: Union[list[str], str],
    privacy: str,
    category: str,
    credentials_path: str,
    progress_callback: Optional[Callable[[float], Any]] = None,
    thumbnail_path: Optional[str] = None,
    publish_at: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Upload a video to YouTube via Data API v3 with resumable chunked transfer."""
    video_file = Path(video_path)
    if not video_file.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    privacy_value = (privacy or "public").lower()
    if privacy_value not in {"public", "unlisted", "private"}:
        raise ValueError(f"Invalid privacy status: {privacy}")

    loop = asyncio.get_running_loop()

    def _emit_progress(percent: float) -> None:
        if progress_callback is None:
            return
        result = progress_callback(percent)
        if asyncio.iscoroutine(result):
            asyncio.run_coroutine_threadsafe(result, loop)

    def _perform_upload() -> dict[str, Any]:
        creds = _load_and_refresh_credentials(credentials_path)
        youtube = build("youtube", "v3", credentials=creds)

        status_body: dict[str, Any] = {
            "privacyStatus": "private" if publish_at else privacy_value,
        }
        if publish_at:
            status_body["publishAt"] = publish_at

        body = {
            "snippet": {
                "title": (title or "Untitled Video").strip()[:100],
                "description": description or "",
                "tags": _normalize_tags_list(tags),
                "categoryId": _resolve_category_id(category),
            },
            "status": status_body,
        }

        media = MediaFileUpload(
            str(video_file),
            chunksize=4 * 1024 * 1024,
            resumable=True,
        )
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response: Optional[dict[str, Any]] = None
        while response is None:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("YouTube upload cancelled by user")
            status, response = request.next_chunk()
            if status is not None:
                pct = min(99.0, round(float(status.progress()) * 100.0, 1))
                _emit_progress(pct)

        youtube_id = response["id"]
        channel_id = response.get("snippet", {}).get("channelId")

        if thumbnail_path and Path(thumbnail_path).is_file():
            try:
                youtube.thumbnails().set(
                    videoId=youtube_id,
                    media_body=MediaFileUpload(str(thumbnail_path)),
                ).execute()
            except Exception as exc:
                logger.warning("Custom thumbnail upload skipped for %s: %s", youtube_id, exc)

        _emit_progress(100.0)

        return {
            "youtube_id": youtube_id,
            "youtube_url": f"https://youtu.be/{youtube_id}",
            "channel_id": channel_id,
        }

    return await asyncio.to_thread(_perform_upload)


async def update_youtube_publish_at(
    video_id: str,
    publish_at_utc: str,
    credentials_path: str,
) -> dict[str, Any]:
    """Update publishAt on an already-uploaded private scheduled YouTube video (costs 50 API units)."""
    def _perform_update() -> dict[str, Any]:
        creds = _load_and_refresh_credentials(credentials_path)
        youtube = build("youtube", "v3", credentials=creds)
        resp = youtube.videos().update(
            part="status",
            body={
                "id": video_id,
                "status": {
                    "privacyStatus": "private",
                    "publishAt": publish_at_utc,
                },
            },
        ).execute()
        return {
            "youtube_id": resp.get("id", video_id),
            "publish_at": (resp.get("status") or {}).get("publishAt", publish_at_utc),
        }

    return await asyncio.to_thread(_perform_update)

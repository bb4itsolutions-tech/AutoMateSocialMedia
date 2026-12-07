import asyncio
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Response, status
import httpx
from pydantic import BaseModel, Field
import yt_dlp

from app.config import settings
from app.services.ig_account import fetch_account_videos
from app.services.local_library import extract_shortcode, find_manual_uploaded_job, list_library_items

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


class AccountVideosRequest(BaseModel):
    account: str = Field(..., min_length=1, description="Instagram @username or profile URL")
    limit: int = Field(default=24, ge=0, le=200, description="0 = all available (up to 200)")
    session_id: Optional[str] = None


@router.post("/videos")
async def list_account_videos(payload: AccountVideosRequest) -> dict:
    """List videos/Reels from an Instagram account using sessionid or fallback."""
    effective_sid = (payload.session_id or "").strip() or settings.INSTAGRAM_SESSION_ID
    try:
        res = await fetch_account_videos(
            payload.account,
            limit=payload.limit,
            session_id=effective_sid,
        )
        existing_items = list_library_items()
        by_code = {
            (i.get("shortcode") or extract_shortcode(i.get("instagram_url"))): i
            for i in existing_items
            if (i.get("shortcode") or extract_shortcode(i.get("instagram_url")))
        }
        for vid in res.get("videos", []):
            code = vid.get("id") or extract_shortcode(vid.get("url"))
            match = by_code.get(code) if code else None
            vid["already_downloaded"] = bool(match)
            vid["already_uploaded"] = bool(match and match.get("uploaded_to_youtube"))
        return res
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc


class YouTubeChannelVideosRequest(BaseModel):
    channel: str = Field(..., min_length=1, description="YouTube @handle, channel URL, or playlist URL")
    content_type: Literal["shorts", "videos", "all", "playlist"] = "shorts"
    limit: int = Field(default=24, ge=0, le=200)


@router.post("/youtube-videos")
async def list_youtube_channel_videos(payload: YouTubeChannelVideosRequest) -> dict:
    """List Shorts, Videos, or Playlist items from YouTube using yt-dlp flat extraction."""
    raw = payload.channel.strip()
    is_playlist = payload.content_type == "playlist" or "list=" in raw or "/playlist" in raw.lower()

    if is_playlist:
        import urllib.parse

        if raw.startswith(("http://", "https://")):
            parsed = urllib.parse.urlparse(raw)
            qs = urllib.parse.parse_qs(parsed.query)
            if "list" in qs and qs["list"]:
                target_url = f"https://www.youtube.com/playlist?list={qs['list'][0]}"
            else:
                target_url = raw.rstrip("/")
        else:
            target_url = f"https://www.youtube.com/playlist?list={raw}"
    else:
        if raw.startswith("@"):
            base_url = f"https://www.youtube.com/{raw}"
        elif raw.startswith(("http://", "https://")):
            base_url = raw.rstrip("/")
        else:
            base_url = f"https://www.youtube.com/@{raw.lstrip('@')}"

        if payload.content_type == "shorts" and not base_url.endswith(("/shorts", "/videos")):
            target_url = f"{base_url}/shorts"
        elif payload.content_type == "videos" and not base_url.endswith(("/shorts", "/videos")):
            target_url = f"{base_url}/videos"
        else:
            target_url = base_url

    max_items = 200 if payload.limit == 0 else payload.limit

    def _extract() -> dict[str, Any]:
        opts = {
            "extract_flat": True,
            "playlistend": max_items,
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target_url, download=False)
        if not info:
            raise RuntimeError("Could not read YouTube channel.")
        entries = info.get("entries") or []
        videos: list[dict[str, Any]] = []
        for e in entries:
            if not e:
                continue
            vid_id = e.get("id")
            if not vid_id:
                continue
            vid_url = e.get("url") or f"https://www.youtube.com/watch?v={vid_id}"
            if not vid_url.startswith("http"):
                vid_url = f"https://www.youtube.com/watch?v={vid_id}"
            thumbs = e.get("thumbnails") or []
            thumb = e.get("thumbnail") or (thumbs[-1].get("url") if thumbs else f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg")
            videos.append({
                "id": vid_id,
                "url": vid_url,
                "title": (e.get("title") or vid_id).strip(),
                "thumbnail": thumb,
                "duration": e.get("duration"),
                "view_count": e.get("view_count"),
            })
        return {
            "channel": info.get("channel") or info.get("uploader") or info.get("title") or raw,
            "count": len(videos),
            "videos": videos,
        }

    try:
        res = await asyncio.to_thread(_extract)
        existing_items = list_library_items()
        by_code = {
            (i.get("shortcode") or extract_shortcode(i.get("instagram_url"))): i
            for i in existing_items
            if (i.get("shortcode") or extract_shortcode(i.get("instagram_url")))
        }
        for vid in res["videos"]:
            code = vid["id"]
            match = by_code.get(code)
            manual_yt = find_manual_uploaded_job(vid["url"])
            vid["already_downloaded"] = bool(match)
            vid["already_uploaded"] = bool((match and match.get("uploaded_to_youtube")) or manual_yt)
        return res
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"YouTube channel scrape failed: {exc}") from exc


@router.get("/proxy-thumb")
async def proxy_thumbnail(url: str = Query(..., min_length=10)) -> Response:
    """Proxy Instagram CDN thumbnails so the browser doesn't block cross-origin images."""
    if not (url.startswith("https://") or url.startswith("http://")):
        raise HTTPException(status_code=400, detail="Invalid thumbnail URL")

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "image/jpeg")
            return Response(content=resp.content, media_type=content_type)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Thumbnail unavailable: {exc}") from exc

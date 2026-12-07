import asyncio
import logging
from pathlib import Path
import re
from typing import Any, Optional
from urllib.parse import quote, unquote

import httpx
from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)
_CODE_RE = re.compile(r"/(?:reel|p|tv)/([A-Za-z0-9_-]+)")


def _download_via_playwright_sync(url: str, output_dir: str, session_id: str) -> dict[str, Any]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    m = _CODE_RE.search(url)
    vid_id = m.group(1) if m else "ig_video"

    mp4_urls: list[str] = []
    caption_text = ""

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
            )
            raw_sid = (session_id or "").strip()
            if raw_sid:
                enc = quote(raw_sid, safe="") if (":" in raw_sid and "%3A" not in raw_sid) else raw_sid
                dec = unquote(enc)
                uid = dec.split(":", 1)[0] if ":" in dec else ""
                cookies = [{"name": "sessionid", "value": enc, "domain": ".instagram.com", "path": "/", "httpOnly": True, "secure": True}]
                if uid.isdigit():
                    cookies.append({"name": "ds_user_id", "value": uid, "domain": ".instagram.com", "path": "/", "secure": True})
                context.add_cookies(cookies)

            page = context.new_page()

            def _on_response(resp: Any) -> None:
                try:
                    u = resp.url
                    ct = (resp.headers.get("content-type") or "").lower()
                    if "video/mp4" in ct or (".mp4" in u and "cdninstagram" in u):
                        mp4_urls.append(u)
                except Exception:
                    pass

            page.on("response", _on_response)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(4500)

            dom_data = page.evaluate(
                """() => {
                    const v = document.querySelector('video');
                    const src = v ? (v.currentSrc || v.src || '') : '';
                    const meta = document.querySelector('meta[property="og:description"]');
                    return { src, desc: meta ? (meta.getAttribute('content') || '') : '' };
                }"""
            )
            if dom_data.get("src") and dom_data["src"].startswith("http"):
                mp4_urls.insert(0, dom_data["src"])
            caption_text = dom_data.get("desc") or ""
        finally:
            browser.close()

    if not mp4_urls:
        raise RuntimeError("Playwright could not locate an MP4 stream on this Instagram URL.")

    dest = out_dir / f"{vid_id}.mp4"
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        for candidate in mp4_urls:
            try:
                r = client.get(candidate)
                if r.status_code == 200 and len(r.content) > 50_000:
                    dest.write_bytes(r.content)
                    break
            except Exception:
                continue

    if not dest.is_file():
        raise RuntimeError("Failed to download intercepted MP4 stream.")

    return {
        "video_path": str(dest),
        "thumbnail_path": None,
        "ig_caption": caption_text,
        "ig_username": "",
        "title": caption_text[:80] or vid_id,
        "duration": None,
    }


async def playwright_download(
    url: str,
    output_dir: str,
    session_id: Optional[str] = None,
) -> dict[str, Any]:
    """Fallback Reel downloader using headless Chromium + sessionid cookie."""
    return await asyncio.to_thread(_download_via_playwright_sync, url, output_dir, session_id or "")

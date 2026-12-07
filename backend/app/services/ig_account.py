import asyncio
import logging
import re
from typing import Any, Optional
from urllib.parse import quote, unquote, urlparse

from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)

_USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{1,30}$")
_REEL_HREF_RE = re.compile(r"^/(?:[^/]+/)?(reel|p)/([A-Za-z0-9_-]+)/?")


def parse_instagram_username(account_input: str) -> str:
    """Extract a clean Instagram username from @handle, username, or profile URL."""
    raw = (account_input or "").strip()
    if not raw:
        raise ValueError("Instagram username or profile URL is required.")

    # Handle URLs with or without http(s):// (and common typo 'nstagram.com/...')
    lower = raw.lower()
    if lower.startswith(("http://", "https://")) or "instagram.com/" in lower or "nstagram.com/" in lower:
        normalized = raw if lower.startswith(("http://", "https://")) else f"https://{raw}"
        parsed = urlparse(normalized)
        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            raise ValueError("Could not find a username in that Instagram URL.")
        username = parts[0].lstrip("@")
    else:
        username = raw.lstrip("@").split("?")[0].split("/")[0].strip()

    if not _USERNAME_RE.match(username):
        raise ValueError(f"Invalid Instagram username: '{username}'")
    return username


def _normalize_session_id(session_id: Optional[str]) -> str:
    raw = (session_id or "").strip()
    if raw.lower().startswith("sessionid="):
        raw = raw.split("=", 1)[1].strip()
    if not raw:
        return ""
    # Instagram expects URL-encoded colon (%3A) in sessionid cookie
    if ":" in raw and "%3A" not in raw:
        return quote(raw, safe="")
    return raw


def _dismiss_dialogs(page: Any) -> None:
    """Close Instagram login/cookie modals that block page scrolling."""
    try:
        has_dialog = page.evaluate(
            """() => {
                const dlg = document.querySelector('div[role="dialog"]');
                if (!dlg) return false;
                const closeIcon = dlg.querySelector('button[aria-label="Close"], svg[aria-label="Close"]');
                const btn = closeIcon ? closeIcon.closest('button, div[role="button"]') : null;
                if (btn) {
                    btn.click();
                    return true;
                }
                return true;
            }"""
        )
        if has_dialog:
            page.wait_for_timeout(400)
            still_open = page.evaluate("() => !!document.querySelector('div[role=\"dialog\"]')")
            if still_open:
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)
    except Exception:
        pass


def _scrape_in_context(
    browser: Any,
    username: str,
    max_items: int,
    session_id: str,
) -> tuple[list[dict[str, Any]], bool]:
    """Run one Playwright scrape pass. Returns (items, redirected_to_login)."""
    results: dict[str, dict[str, Any]] = {}
    redirected_to_login = False

    context = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1280, "height": 900},
    )
    try:
        if session_id:
            decoded = unquote(session_id)
            ds_uid = decoded.split(":", 1)[0] if ":" in decoded else ""
            cookies = [
                {
                    "name": "sessionid",
                    "value": session_id,
                    "domain": ".instagram.com",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                }
            ]
            if ds_uid.isdigit():
                cookies.append(
                    {
                        "name": "ds_user_id",
                        "value": ds_uid,
                        "domain": ".instagram.com",
                        "path": "/",
                        "secure": True,
                    }
                )
            context.add_cookies(cookies)

        page = context.new_page()
        target_url = f"https://www.instagram.com/{username}/reels/"
        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3500)

        current_path = urlparse(page.url).path.rstrip("/")
        if "accounts/login" in page.url or current_path == "":
            redirected_to_login = True
            return [], redirected_to_login

        _dismiss_dialogs(page)

        def _collect_visible() -> int:
            anchors = page.evaluate(
                """() => {
                    const out = [];
                    for (const a of document.querySelectorAll('a[href*="/reel/"], a[href*="/p/"]')) {
                        const href = a.getAttribute('href') || '';
                        const img = a.querySelector('img');
                        out.push({
                            href,
                            thumb: img ? (img.getAttribute('src') || '') : '',
                            alt: img ? (img.getAttribute('alt') || '') : '',
                        });
                    }
                    return out;
                }"""
            )
            added = 0
            for item in anchors or []:
                href = item.get("href") or ""
                m = _REEL_HREF_RE.match(href)
                if not m:
                    continue
                kind, code = m.group(1), m.group(2)
                full_url = f"https://www.instagram.com/{kind}/{code}/"
                if full_url not in results:
                    results[full_url] = {
                        "id": code,
                        "url": full_url,
                        "title": (item.get("alt") or f"Instagram {kind} by @{username}")[:140],
                        "thumbnail": item.get("thumb") or None,
                        "duration": None,
                        "view_count": None,
                        "timestamp": None,
                    }
                    added += 1
                    if len(results) >= max_items:
                        break
            return added

        _collect_visible()
        if len(results) == 0:
            page.goto(f"https://www.instagram.com/{username}/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)
            _dismiss_dialogs(page)
            _collect_visible()

        stale_scrolls = 0
        max_scrolls = max(35, min(80, max_items))
        for _ in range(max_scrolls):
            if len(results) >= max_items:
                break
            _dismiss_dialogs(page)
            before = len(results)
            page.evaluate(
                """() => {
                    window.scrollBy(0, 2000);
                    const links = document.querySelectorAll('a[href*="/reel/"], a[href*="/p/"]');
                    if (links.length > 0) {
                        links[links.length - 1].scrollIntoView({ behavior: 'instant', block: 'end' });
                    }
                }"""
            )
            page.wait_for_timeout(1800)
            _collect_visible()
            if len(results) == before:
                stale_scrolls += 1
                if stale_scrolls >= 4:
                    break
            else:
                stale_scrolls = 0
    finally:
        context.close()

    return list(results.values())[:max_items], redirected_to_login


def _scrape_with_playwright_sync(
    username: str,
    limit: int,
    session_id: str,
) -> list[dict[str, Any]]:
    """Use headless Chromium via Playwright to scroll & scrape Reels/videos from an IG profile."""
    max_items = 200 if limit <= 0 else min(limit, 200)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            items, redirected = _scrape_in_context(browser, username, max_items, session_id)
            if session_id and (redirected or not items):
                logger.warning(
                    "Instagram sessionid redirected or returned 0 items for @%s; retrying unauthenticated.",
                    username,
                )
                items, redirected = _scrape_in_context(browser, username, max_items, "")

            if redirected and not items:
                raise RuntimeError(
                    f"Instagram redirected @{username} to login. Paste a fresh Instagram sessionid cookie."
                )
            return items
        finally:
            browser.close()


async def fetch_account_videos(
    account_input: str,
    limit: int = 24,
    session_id: Optional[str] = None,
) -> dict[str, Any]:
    """Scrape public/accessible Reels and video posts from an Instagram account via Playwright."""
    username = parse_instagram_username(account_input)
    clean_sid = _normalize_session_id(session_id)

    videos = await asyncio.to_thread(_scrape_with_playwright_sync, username, limit, clean_sid)
    if not videos:
        hint = (
            "Check that the account is public or paste a fresh Instagram sessionid cookie."
            if not clean_sid
            else "The account may be private, have no Reels, or your sessionid expired."
        )
        raise RuntimeError(f"No videos found for @{username}. {hint}")

    return {
        "username": username,
        "count": len(videos),
        "videos": videos,
    }

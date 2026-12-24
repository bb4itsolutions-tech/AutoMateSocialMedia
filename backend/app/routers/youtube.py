import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import JSONResponse, RedirectResponse
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from app.config import settings
from app.services.youtube_upload import YOUTUBE_SCOPES, RETENTION_SCOPES, analytics_path, resolve_credentials_path

router = APIRouter(prefix="/api/youtube", tags=["youtube"])

# Store short-lived OAuth states (including PKCE code_verifier & target channel slot).
_oauth_states: dict[str, dict[str, Any]] = {}


def _channels_meta_path() -> Path:
    return Path(settings.TOKENS_DIR) / "youtube_channels.json"


def _load_channels_meta() -> dict[str, dict[str, Any]]:
    p = _channels_meta_path()
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_channel_meta(slot: str, info: dict[str, Any]) -> None:
    meta = _load_channels_meta()
    meta[slot] = info
    p = _channels_meta_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def _normalize_slot(channel: Optional[str]) -> str:
    c = (channel or "ig").strip().lower()
    return "youtube_2d" if c in ("youtube_2d", "2d", "youtube") else "ig"


def _build_client_config(slot: str = "ig") -> dict[str, Any]:
    use_ch2 = (
        slot == "youtube_2d"
        and bool(settings.YOUTUBE_CLIENT_ID_2.strip())
        and bool(settings.YOUTUBE_CLIENT_SECRET_2.strip())
    )
    client_id = settings.YOUTUBE_CLIENT_ID_2.strip() if use_ch2 else settings.YOUTUBE_CLIENT_ID
    client_secret = settings.YOUTUBE_CLIENT_SECRET_2.strip() if use_ch2 else settings.YOUTUBE_CLIENT_SECRET

    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET must be configured in .env "
                "before starting YouTube OAuth."
            ),
        )
    return {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [settings.YOUTUBE_REDIRECT_URI],
        }
    }


def _cleanup_expired_states() -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    expired = [k for k, v in _oauth_states.items() if v["created_at"] < cutoff]
    for key in expired:
        _oauth_states.pop(key, None)


def _fetch_channel_info(creds: Credentials) -> dict[str, Any]:
    try:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        yt = build("youtube", "v3", credentials=creds)
        resp = yt.channels().list(part="snippet", mine=True).execute()
        items = resp.get("items") or []
        if items:
            ch = items[0]
            return {
                "channel_id": ch.get("id"),
                "channel_name": (ch.get("snippet") or {}).get("title"),
            }
    except Exception:
        pass
    return {}


@router.get("/auth")
def youtube_auth(
    mode: Optional[str] = Query(default=None),
    channel: Optional[str] = Query(default="ig"),
    analytics: bool = Query(default=False),
) -> Any:
    """Generate Google OAuth URL for a specific channel slot ('ig' or 'youtube_2d')."""
    _cleanup_expired_states()
    slot = _normalize_slot(channel)
    if analytics and (slot != "ig" or not _load_channels_meta().get("ig",{}).get("channel_id")):
        raise HTTPException(400, "Connect your Instagram Reels channel first.")
    client_config = _build_client_config(slot)

    flow = Flow.from_client_config(
        client_config=client_config,
        scopes=RETENTION_SCOPES if analytics else YOUTUBE_SCOPES,
        redirect_uri=settings.YOUTUBE_REDIRECT_URI,
    )
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="false" if analytics else "true",
        prompt="consent select_account",
    )

    _oauth_states[state] = {
        "analytics": analytics,
        "code_verifier": getattr(flow, "code_verifier", None),
        "channel_slot": slot,
        "created_at": datetime.now(timezone.utc),
    }

    if mode == "json":
        return {"auth_url": auth_url, "channel": slot}

    return RedirectResponse(url=auth_url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.get("/callback")
async def youtube_callback(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
) -> JSONResponse:
    """Handle Google OAuth callback and persist credentials to the selected channel slot."""
    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"YouTube OAuth failed: {error}",
        )
    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing authorization 'code' parameter",
        )

    _cleanup_expired_states()
    if not state or state not in _oauth_states:
        raise HTTPException(400, "Connection expired. Please reconnect from Settings.")
    state_entry = _oauth_states.pop(state)
    slot = state_entry["channel_slot"]
    analytics = state_entry.get("analytics",False)
    code_verifier = state_entry.get("code_verifier")

    client_config = _build_client_config(slot)
    flow = Flow.from_client_config(
        client_config=client_config,
        scopes=RETENTION_SCOPES if analytics else YOUTUBE_SCOPES,
        state=state,
        redirect_uri=settings.YOUTUBE_REDIRECT_URI,
    )
    if code_verifier:
        flow.code_verifier = code_verifier

    try:
        await asyncio.to_thread(flow.fetch_token, code=code)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to exchange authorization code for tokens: {exc}",
        ) from exc

    if analytics:
        ch_info = await asyncio.to_thread(_fetch_channel_info, flow.credentials)
        expected = _load_channels_meta().get("ig",{}).get("channel_id")
        if not expected or ch_info.get("channel_id") != expected:
            raise HTTPException(400,"Select the connected Instagram Reels channel for analytics.")
        granted = flow.credentials.granted_scopes or flow.credentials.scopes or []
        if not set(RETENTION_SCOPES).issubset(granted):
            raise HTTPException(400,"YouTube Analytics permission was not granted.")
        analytics_path(settings.TOKENS_DIR).write_text(flow.credentials.to_json(),encoding="utf8")
        return JSONResponse({"status":"connected","message":"Retention learning connected. Return to the app."})
    creds_file = resolve_credentials_path(settings.TOKENS_DIR, slot)
    creds_file.parent.mkdir(parents=True, exist_ok=True)
    creds_file.write_text(flow.credentials.to_json(), encoding="utf-8")

    ch_info = await asyncio.to_thread(_fetch_channel_info, flow.credentials)
    if ch_info:
        if slot == "ig" and ch_info.get("channel_id") != _load_channels_meta().get("ig",{}).get("channel_id"):
            analytics_path(settings.TOKENS_DIR).unlink(missing_ok=True)
        _save_channel_meta(slot, ch_info)

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "authenticated",
            "channel": slot,
            "channel_name": ch_info.get("channel_name"),
            "channel_id": ch_info.get("channel_id"),
            "message": f"YouTube OAuth credentials saved for '{slot}' channel.",
            "credentials_path": str(creds_file),
        },
    )


def _slot_status(slot: str, meta_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    creds_file = resolve_credentials_path(settings.TOKENS_DIR, slot)
    meta = meta_map.get(slot, {})
    if not creds_file.is_file():
        return {"connected": False, "channel_name": None, "channel_id": None}
    try:
        creds = Credentials.from_authorized_user_file(str(creds_file), scopes=YOUTUBE_SCOPES)
        connected = bool(creds.valid or creds.refresh_token)
        if connected and not meta.get("channel_name"):
            fetched = _fetch_channel_info(creds)
            if fetched:
                _save_channel_meta(slot, fetched)
                meta = fetched
        return {
            "connected": connected,
            "analytics": slot == "ig" and analytics_path(settings.TOKENS_DIR).is_file(),
            "channel_name": meta.get("channel_name"),
            "channel_id": meta.get("channel_id"),
            "expired": bool(creds.expired),
        }
    except Exception:
        return {"connected": False, "channel_name": None, "channel_id": None}


@router.get("/status")
def youtube_status() -> dict[str, Any]:
    """Return connection status for both 'ig' and 'youtube_2d' YouTube channel slots."""
    meta_map = _load_channels_meta()
    ig_st = _slot_status("ig", meta_map)
    yt2d_st = _slot_status("youtube_2d", meta_map)
    return {
        "connected": ig_st["connected"],
        "channels": {
            "ig": ig_st,
            "youtube_2d": yt2d_st,
        },
    }


@router.delete("/disconnect")
def youtube_disconnect(channel: Optional[str] = Query(default="ig")) -> dict[str, Any]:
    """Disconnect a specific YouTube channel slot ('ig' or 'youtube_2d')."""
    slot = _normalize_slot(channel)
    creds_file = resolve_credentials_path(settings.TOKENS_DIR, slot)
    if creds_file.is_file():
        creds_file.unlink()
    if slot == "ig":
        analytics_path(settings.TOKENS_DIR).unlink(missing_ok=True)
    meta = _load_channels_meta()
    meta.pop(slot, None)
    _channels_meta_path().write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"disconnected": slot}

from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import BACKEND_DIR, settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


class AppSettingsPayload(BaseModel):
    brightdata_api_token: Optional[str] = None
    fastdl_mcp_endpoint: Optional[str] = None
    apify_api_token: Optional[str] = None
    instagram_session_id: Optional[str] = None
    gemini_enabled: Optional[bool] = None
    gemini_reel_review: Optional[bool] = None
    gemini_api_key: Optional[str] = None
    gemini_api_key_1_enabled: Optional[bool] = None
    gemini_api_key_2: Optional[str] = None
    gemini_api_key_2_enabled: Optional[bool] = None
    gemini_api_key_3: Optional[str] = None
    gemini_api_key_3_enabled: Optional[bool] = None
    gemini_api_keys: Optional[str] = None
    metadata_ai_provider: Optional[str] = None
    groq_api_key: Optional[str] = None
    openrouter_api_key: Optional[str] = None
    xai_api_key: Optional[str] = None
    ollama_base_url: Optional[str] = None
    ollama_model: Optional[str] = None
    youtube_client_id: Optional[str] = None
    youtube_client_secret: Optional[str] = None
    youtube_client_id_2: Optional[str] = None
    youtube_client_secret_2: Optional[str] = None
    youtube_connected: Optional[bool] = None
    youtube_channel_name: Optional[str] = None
    youtube_channel_id: Optional[str] = None
    default_privacy: Optional[str] = None
    default_category: Optional[str] = None
    auto_confirm: Optional[bool] = None


def _credentials_path() -> Path:
    return Path(settings.TOKENS_DIR) / "youtube_credentials.json"


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _build_settings_response() -> dict:
    from app.services.ig_techniques.scene_review import review_slot
    return {
        "brightdata_api_token": _mask_secret(settings.BRIGHTDATA_API_TOKEN),
        "fastdl_mcp_endpoint": settings.FASTDL_MCP_ENDPOINT,
        "apify_api_token": _mask_secret(settings.APIFY_API_TOKEN),
        "instagram_session_id": _mask_secret(settings.INSTAGRAM_SESSION_ID),
        "gemini_enabled": bool(settings.GEMINI_ENABLED),
        "gemini_reel_review": settings.GEMINI_REEL_REVIEW,
        "gemini_review_slot": review_slot(),
        "gemini_api_key": _mask_secret(settings.GEMINI_API_KEY),
        "gemini_api_key_1_enabled": bool(settings.GEMINI_API_KEY_1_ENABLED),
        "gemini_api_key_2": _mask_secret(settings.GEMINI_API_KEY_2),
        "gemini_api_key_2_enabled": bool(settings.GEMINI_API_KEY_2_ENABLED),
        "gemini_api_key_3": _mask_secret(settings.GEMINI_API_KEY_3),
        "gemini_api_key_3_enabled": bool(settings.GEMINI_API_KEY_3_ENABLED),
        "gemini_api_keys": ", ".join(_mask_secret(k.strip()) for k in (settings.GEMINI_API_KEYS or "").split(",") if k.strip()),
        "metadata_ai_provider": settings.METADATA_AI_PROVIDER or "auto",
        "groq_api_key": _mask_secret(settings.GROQ_API_KEY),
        "openrouter_api_key": _mask_secret(settings.OPENROUTER_API_KEY),
        "xai_api_key": _mask_secret(settings.XAI_API_KEY),
        "ollama_base_url": settings.OLLAMA_BASE_URL,
        "ollama_model": settings.OLLAMA_MODEL,
        "youtube_client_id": settings.YOUTUBE_CLIENT_ID,
        "youtube_client_secret": _mask_secret(settings.YOUTUBE_CLIENT_SECRET),
        "youtube_client_id_2": settings.YOUTUBE_CLIENT_ID_2,
        "youtube_client_secret_2": _mask_secret(settings.YOUTUBE_CLIENT_SECRET_2),
        "youtube_connected": _credentials_path().exists(),
        "youtube_channel_name": None,
        "youtube_channel_id": None,
        "default_privacy": "public",
        "default_category": "Entertainment",
        "auto_confirm": False,
    }


def _update_env_file(updates: dict[str, str]) -> None:
    env_path = BACKEND_DIR / ".env"
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key, _ = line.split("=", 1)
        key = key.strip()
        if key in remaining:
            new_lines.append(f"{key}={remaining.pop(key)}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


@router.get("")
def get_app_settings() -> dict:
    """Return current application settings (with secrets masked)."""
    return _build_settings_response()


@router.put("")
def update_app_settings(payload: AppSettingsPayload) -> dict:
    """Update API keys / settings in memory and persist to backend/.env."""
    env_updates: dict[str, str] = {}

    field_map = {
        "brightdata_api_token": "BRIGHTDATA_API_TOKEN",
        "fastdl_mcp_endpoint": "FASTDL_MCP_ENDPOINT",
        "apify_api_token": "APIFY_API_TOKEN",
        "instagram_session_id": "INSTAGRAM_SESSION_ID",
        "gemini_enabled": "GEMINI_ENABLED",
        "gemini_reel_review": "GEMINI_REEL_REVIEW",
        "gemini_api_key": "GEMINI_API_KEY",
        "gemini_api_key_1_enabled": "GEMINI_API_KEY_1_ENABLED",
        "gemini_api_key_2": "GEMINI_API_KEY_2",
        "gemini_api_key_2_enabled": "GEMINI_API_KEY_2_ENABLED",
        "gemini_api_key_3": "GEMINI_API_KEY_3",
        "gemini_api_key_3_enabled": "GEMINI_API_KEY_3_ENABLED",
        "gemini_api_keys": "GEMINI_API_KEYS",
        "metadata_ai_provider": "METADATA_AI_PROVIDER",
        "groq_api_key": "GROQ_API_KEY",
        "openrouter_api_key": "OPENROUTER_API_KEY",
        "xai_api_key": "XAI_API_KEY",
        "ollama_base_url": "OLLAMA_BASE_URL",
        "ollama_model": "OLLAMA_MODEL",
        "youtube_client_id": "YOUTUBE_CLIENT_ID",
        "youtube_client_secret": "YOUTUBE_CLIENT_SECRET",
        "youtube_client_id_2": "YOUTUBE_CLIENT_ID_2",
        "youtube_client_secret_2": "YOUTUBE_CLIENT_SECRET_2",
    }

    for field_name, env_key in field_map.items():
        val = getattr(payload, field_name)
        if isinstance(val, bool):
            setattr(settings, env_key, val)
            env_updates[env_key] = "true" if val else "false"
        elif val is not None and "..." not in val and set(val) != {"*"}:
            setattr(settings, env_key, val)
            env_updates[env_key] = val

    # Guarantee at least one Gemini API slot stays enabled
    if not (
        settings.GEMINI_API_KEY_1_ENABLED
        or settings.GEMINI_API_KEY_2_ENABLED
        or settings.GEMINI_API_KEY_3_ENABLED
    ):
        settings.GEMINI_API_KEY_1_ENABLED = True
        env_updates["GEMINI_API_KEY_1_ENABLED"] = "true"

    if payload.youtube_connected is False:
        cred_path = _credentials_path()
        if cred_path.exists():
            cred_path.unlink()

    if env_updates:
        _update_env_file(env_updates)

    return _build_settings_response()


@router.get("/gemini-quota")
def get_gemini_quota(clear_cooldowns: bool = False):
    """Return live daily per-key Gemini TTS & script usage plus last active key/model."""
    from app.services.gemini_pool import get_gemini_quota_status

    return get_gemini_quota_status(clear_cooldowns=clear_cooldowns)

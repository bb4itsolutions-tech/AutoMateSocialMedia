from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

_DEFAULTS: dict[str, str] = {
    "FASTDL_MCP_ENDPOINT": "https://api-wh.fastdl.app/instagram/mcp",
    "YOUTUBE_REDIRECT_URI": "http://localhost:8000/api/youtube/callback",
    "DATABASE_URL": "sqlite:///./data/insta2tube.db",
    "VIDEOS_DIR": "./data/videos",
    "TOKENS_DIR": "./tokens",
    "FRONTEND_URL": "http://localhost:3000",
}


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env file."""

    # Download Providers
    BRIGHTDATA_API_TOKEN: str = ""
    FASTDL_MCP_ENDPOINT: str = _DEFAULTS["FASTDL_MCP_ENDPOINT"]
    APIFY_API_TOKEN: str = ""
    INSTAGRAM_SESSION_ID: str = ""

    # AI Metadata Generation
    GEMINI_ENABLED: bool = True
    GEMINI_REEL_REVIEW: bool = False
    GEMINI_REVIEW_KEY_SHA256: str = ""
    GEMINI_API_KEY: str = ""
    GEMINI_API_KEY_1_ENABLED: bool = True
    GEMINI_API_KEY_2: str = ""
    GEMINI_API_KEY_2_ENABLED: bool = True
    GEMINI_API_KEY_3: str = ""
    GEMINI_API_KEY_3_ENABLED: bool = True
    GEMINI_API_KEYS: str = ""
    METADATA_AI_PROVIDER: str = "auto"  # auto | groq | openrouter | grok | ollama | gemini
    GROQ_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    XAI_API_KEY: str = ""
    OLLAMA_BASE_URL: str = "http://localhost:11434/v1"
    OLLAMA_MODEL: str = "qwen2.5:7b"

    # YouTube Upload
    YOUTUBE_CLIENT_ID: str = ""
    YOUTUBE_CLIENT_SECRET: str = ""
    YOUTUBE_CLIENT_ID_2: str = ""
    YOUTUBE_CLIENT_SECRET_2: str = ""
    YOUTUBE_REDIRECT_URI: str = _DEFAULTS["YOUTUBE_REDIRECT_URI"]

    # App
    DATABASE_URL: str = _DEFAULTS["DATABASE_URL"]
    VIDEOS_DIR: str = _DEFAULTS["VIDEOS_DIR"]
    TOKENS_DIR: str = _DEFAULTS["TOKENS_DIR"]
    FRONTEND_URL: str = _DEFAULTS["FRONTEND_URL"]
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    model_config = SettingsConfigDict(
        env_file=(str(BACKEND_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator(
        "FASTDL_MCP_ENDPOINT",
        "YOUTUBE_REDIRECT_URI",
        "DATABASE_URL",
        "VIDEOS_DIR",
        "TOKENS_DIR",
        "FRONTEND_URL",
        mode="before",
    )
    @classmethod
    def _fallback_empty_to_default(cls, value: Any, info: Any) -> Any:
        if value is None or (isinstance(value, str) and value.strip() == ""):
            return _DEFAULTS[info.field_name]
        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()

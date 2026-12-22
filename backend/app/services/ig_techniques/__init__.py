"""Modular Instagram-only video editing techniques (video-adaptive + anti-repetition)."""

from app.services.ig_techniques.analyzer import (
    EDITORIAL_PALETTES,
    analyze_ig_video,
)
from app.services.ig_techniques.depth_lyrics_tunnel import (
    DepthLyricsTunnelRenderer,
    build_depth_lyrics_renderer,
    build_depth_word_cues,
    extract_whisper_lyric_cues,
)
from app.services.ig_techniques.registry import (
    TECHNIQUE_REGISTRY,
    TechniqueSpec,
    get_recent_ig_techniques,
    list_ig_techniques,
    record_ig_technique,
    select_ig_technique,
)
from app.services.ig_techniques.scrapbook_freeze import (
    ScrapbookFreezeRenderer,
    build_scrapbook_freeze_renderer,
)

__all__ = [
    "EDITORIAL_PALETTES",
    "TECHNIQUE_REGISTRY",
    "TechniqueSpec",
    "DepthLyricsTunnelRenderer",
    "ScrapbookFreezeRenderer",
    "analyze_ig_video",
    "build_depth_lyrics_renderer",
    "build_depth_word_cues",
    "build_scrapbook_freeze_renderer",
    "extract_whisper_lyric_cues",
    "get_recent_ig_techniques",
    "list_ig_techniques",
    "record_ig_technique",
    "select_ig_technique",
]

"""Gemini-free video-driven editing engine (faces + matte + auto director + perspective renderer)."""

from __future__ import annotations

from typing import Any, Optional

from . import learn, plugins
from .auto import direct
from .engine import render_plan


def run_edit_engine(
    src: str,
    out: str,
    *,
    title: Optional[str] = None,
    use_speech: Optional[bool] = None,
    remember: bool = True,
    mirror_horizontal: bool = False,
    hook_text: str = "",
    render_hook_banner: bool = False,
    subscribe_cta: bool = False,
    subscribe_text: str = "Subscribe for more",
) -> dict[str, Any]:
    """Analyze `src` locally (no Gemini), build a shot-by-shot plan, and render to `out`."""
    plan = direct(src, title=title, use_speech=use_speech, remember=remember)
    render_plan(
        src,
        plan,
        out,
        mirror_horizontal=mirror_horizontal,
        hook_text=hook_text,
        render_hook_banner=render_hook_banner,
        subscribe_cta=subscribe_cta,
        subscribe_text=subscribe_text,
    )
    return {
        "output_path": out,
        "plan": plan,
        "report": plan["report"],
    }


__all__ = ["direct", "learn", "plugins", "render_plan", "run_edit_engine"]
